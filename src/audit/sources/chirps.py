"""Non-fatal CHIRPS monthly rainfall extraction.

Methods
-------
erddap (default)
    Fetches from NOAA ERDDAP griddap ``chirps20GlobalMonthlyP05`` via one HTTP
    request per contiguous time range.  Coverage end is auto-detected from the
    dataset's ``.das`` metadata; months beyond coverage are recorded but never
    treated as failures.

local
    Reads pre-downloaded ``.tif`` / ``.tif.gz`` files from ``chirps_local_dir``.
    Behaviour is unchanged from Phase 1.

chc_tif
    Downloads global monthly ``.tif.gz`` files from data.chc.ucsb.edu.
    NOTE: That host returns 404 / 403 for automated access.  Aborts after 3
    consecutive HTTP 4xx errors with a clear diagnostic message.

All methods share the same CSV contract and the same non-fatal failure policy:
exceptions never propagate out of ``run_chirps``.

The public entry-point ``fetch_chirps_monthly`` is kept as the single mockable
dispatch function so existing tests that mock it continue to work unchanged.
"""

from __future__ import annotations

import csv
import errno
import gzip
import http.client
import io
import json
import math
import os
import re
import shutil
import socket
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import numpy as np

from ..cache import PlotPaths, write_atomic
from ..schemas import GridSpec

# ---------------------------------------------------------------------------
# Source label used in the CSV "source" column.
# ---------------------------------------------------------------------------
_ERDDAP_SOURCE_LABEL = "CHIRPS-2.0 monthly via NOAA ERDDAP chirps20GlobalMonthlyP05"

# ---------------------------------------------------------------------------
# Error classification constants.
# ---------------------------------------------------------------------------
_ERR_HOST_UNREACHABLE = "host_unreachable"
_ERR_DATASET_UNAVAILABLE = "dataset_unavailable"
_ERR_NO_RESULTS = "no_results"
_ERR_NO_VALID_VALUES = "no_valid_values"
_ERR_HTTP_5XX = "http_5xx"
_ERR_HTTP_4XX_OTHER = "http_4xx_other"

# ---------------------------------------------------------------------------
# In-process cache: coverage_end per ERDDAP base URL (avoids repeat .das
# fetches within a single Python process / test run).
# ---------------------------------------------------------------------------
_COVERAGE_END_CACHE: dict[str, str | None] = {}

# ---------------------------------------------------------------------------
# CHIRPS grid is 0.05 degrees; cell centres sit at x.025 and x.075.
# ---------------------------------------------------------------------------
_CHIRPS_RES = 0.05
_CHIRPS_HALF = _CHIRPS_RES / 2.0  # 0.025

# ---------------------------------------------------------------------------
# HTTP retry policy for ERDDAP.
# ---------------------------------------------------------------------------
_MAX_RETRIES = 3
_RETRY_BASE_S = 1.0  # seconds; doubles each retry
_USER_AGENT = "GeoSpectra/0.1 (research prototype)"


class ChirpsError(RuntimeError):
    """Non-fatal CHIRPS acquisition error."""


class _FetchHTTPError(Exception):
    """Raised by :func:`_fetch_url` for HTTP 4xx/5xx responses.

    Carries the status code, response body and headers so the caller can
    classify and (for 5xx) retry without losing information.
    """

    def __init__(self, status: int, body: bytes, headers: Any) -> None:
        self.status = status
        self.body = body
        self.headers = headers
        super().__init__("HTTP %d" % status)


def _classify_error(exc: Exception, response_body: bytes | None = None) -> str:
    """Classify a CHIRPS fetch error into one of the defined error classes.

    Returns one of: host_unreachable, dataset_unavailable, no_results,
    no_valid_values, http_5xx, http_4xx_other.
    """
    if isinstance(exc, _FetchHTTPError):
        if 500 <= exc.status < 600:
            return _ERR_HTTP_5XX
        return _ERR_HTTP_4XX_OTHER
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 404:
            # Distinguish dataset_unavailable (body mentions unknown datasetID)
            # from generic not-found.
            body = response_body or b""
            if not body:
                try:
                    body = exc.read()
                except Exception:
                    body = b""
            body_text = body.decode("utf-8", errors="replace").lower()
            if "unknown datasetid" in body_text:
                return _ERR_DATASET_UNAVAILABLE
            return _ERR_NO_RESULTS
        if 500 <= exc.code < 600:
            return _ERR_HTTP_5XX
        return _ERR_HTTP_4XX_OTHER
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return _ERR_HOST_UNREACHABLE
    if isinstance(exc, OSError):
        msg = str(exc).lower()
        if any(kw in msg for kw in (
            "connection refused", "name or service not known",
            "nodename nor servname", "timeout", "timed out",
            "ssl", "certificate", "connection reset",
        )):
            return _ERR_HOST_UNREACHABLE
        return _ERR_HOST_UNREACHABLE  # all OSError treated as network-level
    return _ERR_NO_RESULTS


# ===========================================================================
# Shared utilities
# ===========================================================================

def _month_range(start: date, end: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append((year, month))
        month += 1
        if month > 12:
            month = 1
            year += 1
    return months


def chirps_months_needed(window: Sequence[date], cfg: Any) -> list[tuple[int, int]]:
    """Return study-window months, the 12 prior months and climatology months.

    The result is sorted and unique.  The 12 months immediately before the
    acquisition window start make the previous calendar-year monsoon available
    for the Phase 2 ``rain_prev_monsoon_mm`` fields.  Climatology months are
    repeated for every year in
    ``chirps_climatology_start_year..chirps_climatology_end_year``.
    """
    start, end = window
    study = _month_range(start, end)
    month_numbers = sorted({month for _, month in study})
    needed = set(study)

    # The 12 calendar months immediately before the window start.
    prior_year, prior_month = int(start.year), int(start.month)
    for _ in range(12):
        prior_month -= 1
        if prior_month < 1:
            prior_month = 12
            prior_year -= 1
        needed.add((prior_year, prior_month))

    for year in range(
        int(cfg.chirps_climatology_start_year),
        int(cfg.chirps_climatology_end_year) + 1,
    ):
        for month in month_numbers:
            needed.add((int(year), int(month)))
    return sorted(needed)


def _write_csv(out_csv: str | Path, rows: list[dict[str, Any]]) -> None:
    """Write sorted rows to the rainfall CSV atomically.
    
    Only writes if rows is non-empty; otherwise does nothing.
    """
    if not rows:
        return
    rows_sorted = sorted(rows, key=lambda r: (r["year"], r["month"]))
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(
        buf,
        fieldnames=["year", "month", "precip_mm", "n_pixels", "source"],
        lineterminator="\n",
    )
    writer.writeheader()
    writer.writerows(rows_sorted)
    write_atomic(out_csv, buf.getvalue().encode("utf-8"))


def _read_csv_months(csv_path: Path) -> set[tuple[int, int]] | None:
    """Parse a CHIRPS CSV and return the set of (year, month) tuples.
    
    Returns None if the file is unreadable, malformed, or has no data rows.
    Returns an empty set if the CSV is valid but has zero data rows (header-only).
    """
    try:
        if not csv_path.is_file():
            return None
        with csv_path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            months = set()
            for row in reader:
                y = int(row["year"])
                m = int(row["month"])
                months.add((y, m))
            return months
    except Exception:
        return None


def _read_csv_rows(csv_path: Path) -> list[dict[str, Any]]:
    """Read a CHIRPS CSV into row dicts; return [] if unreadable."""
    rows: list[dict[str, Any]] = []
    try:
        if not csv_path.is_file():
            return []
        with csv_path.open("r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    rows.append({
                        "year": int(row["year"]),
                        "month": int(row["month"]),
                        "precip_mm": float(row["precip_mm"]),
                        "n_pixels": int(row.get("n_pixels") or 1),
                        "source": str(row.get("source") or ""),
                    })
                except (KeyError, TypeError, ValueError):
                    continue
    except Exception:
        return []
    return rows


def _write_meta_sidecar(
    csv_path: Path,
    beyond: list[tuple[int, int]],
    dataset_id: str | None = None,
    *,
    host: str | None = None,
    kind: str | None = None,
) -> None:
    """Write a sidecar .meta.json alongside the CSV.

    Records beyond-coverage months plus the provenance of the producing
    dataset (host, dataset id and kind) so that a later run can refuse to mix
    datasets inside one CSV.
    """
    meta_path = csv_path.with_suffix(".csv.meta.json")
    meta: dict[str, Any] = {
        "beyond": [{"year": ym[0], "month": ym[1]} for ym in beyond],
    }
    if dataset_id is not None:
        meta["dataset_id"] = dataset_id
    if host is not None:
        meta["host"] = host
    if kind is not None:
        meta["kind"] = kind
    write_atomic(meta_path, json.dumps(meta, indent=2).encode("utf-8"))


def _read_meta_sidecar_full(csv_path: Path) -> dict[str, Any] | None:
    """Read the full sidecar dict, or None if missing/unreadable."""
    meta_path = csv_path.with_suffix(".csv.meta.json")
    try:
        if not meta_path.is_file():
            return None
        with meta_path.open("r", encoding="utf-8") as f:
            meta = json.load(f)
        if not isinstance(meta, dict):
            return None
        return meta
    except Exception:
        return None


def _read_meta_sidecar(csv_path: Path) -> tuple[list[tuple[int, int]] | None, str | None]:
    """Read the sidecar .meta.json.

    Returns (beyond_months, dataset_id).
    Returns (None, None) if the sidecar is missing or unreadable.
    Old sidecars without dataset_id return dataset_id=None, treated as
    'chirps20GlobalMonthlyP05' by callers.
    """
    meta = _read_meta_sidecar_full(csv_path)
    if meta is None:
        return None, None
    try:
        beyond_raw = meta.get("beyond", [])
        beyond = [(int(item["year"]), int(item["month"])) for item in beyond_raw]
        dataset_id = meta.get("dataset_id")  # None for old sidecars
        return beyond, dataset_id
    except Exception:
        return None, None


# ===========================================================================
# ERDDAP method
# ===========================================================================


def _is_retryable_network_error(exc: Exception) -> bool:
    """True for network/DNS errors that justify an IPv4 fallback retry.

    Covers unreachable hosts, connection refusal, timeouts and DNS failures
    — the failure modes observed when an IPv6 address is returned but the
    network cannot reach it.
    """
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionRefusedError)):
        return True
    if isinstance(exc, socket.gaierror):
        return True
    if isinstance(exc, OSError):
        exc_errno = getattr(exc, "errno", None)
        if exc_errno in (
            errno.ENETUNREACH,
            errno.EHOSTUNREACH,
            errno.ECONNREFUSED,
            errno.ETIMEDOUT,
            errno.ECONNRESET,
        ):
            return True
        message = str(exc).lower()
        return any(
            phrase in message
            for phrase in (
                "network is unreachable", "network unreachable",
                "no route to host", "host is unreachable", "host unreachable",
                "connection refused", "timed out", "timeout",
                "connection reset",
            )
        )
    return False


class _FamilyHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection that forces a single address family.

    Overrides :meth:`connect` so address resolution uses *family* only
    (``AF_INET`` for IPv4, ``AF_UNSPEC`` for the system default).  TLS
    certificate and hostname verification are preserved through the inherited
    SSL context and ``server_hostname``.
    """

    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        family: int = socket.AF_UNSPEC,
        getaddrinfo: Callable[..., Any] = socket.getaddrinfo,
        **kwargs: Any,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout, **kwargs)
        self._family = family
        self._getaddrinfo = getaddrinfo

    def connect(self) -> None:
        infos = self._getaddrinfo(
            self.host, self.port, family=self._family, type=socket.SOCK_STREAM
        )
        last_exc: Exception | None = None
        sock: socket.socket | None = None
        for res in infos:
            af, socktype, proto, _canonname, sa = res
            try:
                sock = socket.socket(af, socktype, proto)
                if self.timeout is not None:
                    sock.settimeout(self.timeout)
                sock.connect(sa)
            except OSError as exc:
                last_exc = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                sock = None
                continue
            break
        if sock is None:
            raise last_exc or OSError(
                "no address resolved for %s:%d" % (self.host, self.port)
            )
        if self._context is not None:
            sock = self._context.wrap_socket(sock, server_hostname=self.host)
        self.sock = sock


def _fetch_url(
    url: str,
    timeout_s: float,
    family: int = socket.AF_UNSPEC,
    getaddrinfo: Callable[..., Any] = socket.getaddrinfo,
) -> bytes:
    """Fetch *url* over HTTPS, forcing *family* for address resolution.

    Returns the response body bytes on success (2xx).  Raises
    :class:`_FetchHTTPError` on 4xx/5xx and :class:`OSError` on network,
    DNS or TLS failure.  TLS certificate and hostname verification are
    preserved via :func:`ssl.create_default_context` and ``server_hostname``.
    """
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise ValueError("only https URLs are supported: %s" % url)
    host = parsed.hostname
    if host is None:
        raise ValueError("no host in URL: %s" % url)
    port = parsed.port or 443
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    ssl_context = ssl.create_default_context()

    conn = _FamilyHTTPSConnection(
        host,
        port=port,
        timeout=timeout_s,
        family=family,
        getaddrinfo=getaddrinfo,
        context=ssl_context,
    )
    try:
        conn.connect()
        # ``send`` would otherwise call ``connect`` again (re-resolving with
        # the default family); suppress it now that the socket is connected.
        if hasattr(conn, "auto_open"):
            conn.auto_open = False  # type: ignore[attr-defined]
        conn.request(
            "GET",
            path,
            headers={"User-Agent": _USER_AGENT, "Connection": "close"},
        )
        resp = conn.getresponse()
        body = resp.read()
        status = resp.status
    finally:
        conn.close()

    if 400 <= status < 500:
        raise _FetchHTTPError(status, body, resp.headers)
    if 500 <= status < 600:
        raise _FetchHTTPError(status, body, resp.headers)
    return body


def _call_getter(
    getter: Callable[[str, float], bytes],
    url: str,
    timeout_s: float,
    attempts_sink: list | None = None,
) -> bytes:
    """Call *getter*, threading ``attempts_sink`` into the real fetch.

    Injected fakes (``http_get``) keep their ``(url, timeout_s)`` signature
    and never receive ``attempts_sink``; only the real :func:`_http_get_real`
    records fallback metadata into *attempts_sink*.
    """
    if getter is _http_get_real:
        return _http_get_real(url, timeout_s, attempts_sink=attempts_sink)
    return getter(url, timeout_s)


def _http_get_real(
    url: str,
    timeout_s: float,
    attempts_sink: list | None = None,
    getaddrinfo: Callable[..., Any] = socket.getaddrinfo,
) -> bytes:
    """Fetch *url* with retries on network errors and HTTP 5xx.

    The first attempt uses the system's preferred address family (IPv6 then
    IPv4).  If that fails with a retryable network error (unreachable host,
    connection refusal, or timeout) and IPv4 has not been tried yet, a single
    IPv4-forced retry is attempted.  This works around networks where IPv6
    DNS/connectivity is broken but IPv4 works.

    Raises ``ChirpsError`` immediately on HTTP 4xx (never retries).
    TLS certificate and hostname verification are preserved.
    """
    host = urllib.parse.urlsplit(url).hostname
    last_exc: Exception | None = None
    tried_ipv4 = False
    for attempt in range(_MAX_RETRIES):
        family = socket.AF_INET if tried_ipv4 else socket.AF_UNSPEC
        try:
            body = _fetch_url(
                url,
                timeout_s,
                family=family,
                getaddrinfo=getaddrinfo,
            )
            if tried_ipv4 and attempts_sink is not None:
                attempts_sink.append(
                    {
                        "ipv4_fallback": True,
                        "host": host,
                        "url": url,
                    }
                )
            return body
        except _FetchHTTPError as exc:
            if 400 <= exc.status < 500:
                error_class = _classify_error(exc, exc.body)
                raise ChirpsError(
                    "HTTP %d from ERDDAP [%s] — will not retry: %s"
                    % (exc.status, error_class, url)
                ) from exc
            # 5xx: retry with backoff (same address family)
            last_exc = exc
        except OSError as exc:
            if not tried_ipv4 and _is_retryable_network_error(exc):
                # IPv6 (or system-preferred) path failed; retry once over IPv4.
                tried_ipv4 = True
                last_exc = exc
            else:
                last_exc = exc
        if attempt < _MAX_RETRIES - 1:
            time.sleep(_RETRY_BASE_S * (2 ** attempt))
    error_class = _classify_error(last_exc) if last_exc is not None else _ERR_NO_RESULTS
    raise ChirpsError(
        "ERDDAP request failed after %d attempts [%s]: %s — %s"
        % (_MAX_RETRIES, error_class, url, last_exc)
    ) from last_exc


def _parse_das_coverage_end(das_text: str) -> str | None:
    """Extract ``time_coverage_end`` from a ``.das`` response body."""
    match = re.search(
        r'time_coverage_end\s+"([^"]+)"',
        das_text,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def _fetch_coverage_end(
    erddap_url: str,
    timeout_s: float,
    http_get: Callable[[str, float], bytes] | None,
    attempts_sink: list | None = None,
) -> str | None:
    """Return the ``time_coverage_end`` for the ERDDAP dataset, cached per URL.

    Returns None if the .das request fails (including dataset_unavailable).
    """
    if erddap_url in _COVERAGE_END_CACHE:
        return _COVERAGE_END_CACHE[erddap_url]
    das_url = erddap_url.rstrip("/") + ".das"
    getter = http_get if http_get is not None else _http_get_real
    try:
        raw = _call_getter(getter, das_url, timeout_s, attempts_sink=attempts_sink)
        result = _parse_das_coverage_end(raw.decode("utf-8", errors="replace"))
    except ChirpsError as exc:
        # dataset_unavailable or host_unreachable from .das — record as None
        result = None
    except Exception:
        result = None
    _COVERAGE_END_CACHE[erddap_url] = result
    return result


def _coverage_end_as_ym(coverage_end: str | None) -> tuple[int, int] | None:
    """Parse coverage_end ISO string to (year, month)."""
    if not coverage_end:
        return None
    try:
        dt = datetime.fromisoformat(coverage_end.replace("Z", "+00:00"))
        return (dt.year, dt.month)
    except ValueError:
        return None


def _snap_centre(coord: float) -> float:
    """Snap a coordinate to the nearest 0.05-degree CHIRPS cell centre."""
    return math.floor(coord / _CHIRPS_RES) * _CHIRPS_RES + _CHIRPS_HALF


def _cells_for_bbox(
    west: float, south: float, east: float, north: float
) -> list[tuple[float, float]]:
    """Return (lat, lon) CHIRPS cell centres that fall inside the bbox."""
    lon_start = _snap_centre(west)
    lat_start = _snap_centre(south)
    cells = []
    lat = lat_start
    while lat <= north + 1e-9:
        lon = lon_start
        while lon <= east + 1e-9:
            if (west - 1e-9 <= lon <= east + 1e-9
                    and south - 1e-9 <= lat <= north + 1e-9):
                cells.append((round(lat, 6), round(lon, 6)))
            lon = round(lon + _CHIRPS_RES, 6)
        lat = round(lat + _CHIRPS_RES, 6)
    return cells


def _nearest_cell(centre_lon: float, centre_lat: float) -> tuple[float, float]:
    """Return the CHIRPS cell centre nearest to (centre_lon, centre_lat)."""
    return (_snap_centre(centre_lat), _snap_centre(centre_lon))


# ---------------------------------------------------------------------------
# Per-cell on-disk cache for ERDDAP results
# ---------------------------------------------------------------------------

def _cell_cache_path(
    erddap_cache_dir: Path,
    lat: float,
    lon: float,
    year: int,
    month: int,
    dataset_id: str | None = None,
) -> Path:
    """Return the cell cache path, optionally namespaced by dataset_id."""
    lat_tag = "%.6f" % lat
    lon_tag = "%.6f" % lon
    cell_dir = erddap_cache_dir / ("%s_%s" % (lat_tag, lon_tag))
    if dataset_id:
        # Sanitize the dataset_id for use as a path component.
        safe_id = dataset_id.replace("/", "_").replace("\\", "_")
        return cell_dir / safe_id / ("%04d-%02d.json" % (year, month))
    return cell_dir / ("%04d-%02d.json" % (year, month))


def _load_cell_cache(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_cell_cache(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _build_erddap_csv_url(
    erddap_url: str,
    variable: str,
    start_ym: tuple[int, int],
    end_ym: tuple[int, int],
    lat: float,
    lon: float,
) -> str:
    """Build a griddap CSV query URL for a single cell across a time range."""
    start_str = "%04d-%02d-01" % start_ym
    end_str = "%04d-%02d-01" % end_ym
    base = erddap_url.rstrip("/")
    # Dimension order: time, latitude, longitude
    return (
        "%s.csv?%s[(%s):1:(%s)][(%s):1:(%s)][(%s):1:(%s)]"
        % (base, variable, start_str, end_str, lat, lat, lon, lon)
    )


def _build_erddap_url_for_dataset(host: str, dataset_id: str) -> str:
    """Build the full ERDDAP griddap URL for a dataset on a host."""
    return "%s/griddap/%s" % (host.rstrip("/"), dataset_id)


def _parse_erddap_csv(raw: bytes) -> list[dict[str, Any]]:
    """Parse ERDDAP griddap CSV, skipping the units row.

    Treats -9999 and empty/NaN values as missing.
    Returns list of dicts with keys: time, lat, lon, precip (float or None).
    """
    text = raw.decode("utf-8", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if len(rows) < 2:
        return []
    # Row 0: header (time, latitude, longitude, <variable>)
    # Row 1: units row — skip
    result = []
    for row in rows[2:]:
        if not row or all(cell.strip() == "" for cell in row):
            continue
        if len(row) < 4:
            continue
        time_str = row[0].strip()
        try:
            lat_val = float(row[1])
            lon_val = float(row[2])
            raw_p = row[3].strip()
            if raw_p == "" or raw_p.lower() == "nan":
                precip: float | None = None
            else:
                p = float(raw_p)
                precip = None if (p <= -9998.0 or not math.isfinite(p)) else p
        except (ValueError, IndexError):
            continue
        result.append(
            {"time": time_str, "lat": lat_val, "lon": lon_val, "precip": precip}
        )
    return result


# Alias for backward compatibility and test imports.
_parse_erddap_csv_monthly = _parse_erddap_csv


def _time_to_ym(time_str: str) -> tuple[int, int] | None:
    """Parse ``2022-01-01T00:00:00Z`` → ``(2022, 1)``."""
    dt = _parse_time(time_str)
    if dt is None:
        return None
    return (dt.year, dt.month)


def _parse_time(time_str: str) -> datetime | None:
    """Parse an ERDDAP time cell once, returning a timezone-aware datetime."""
    try:
        return datetime.fromisoformat(str(time_str).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _fetch_erddap(
    months: list[tuple[int, int]],
    cfg: Any,
    bbox: Sequence[float],
    out_csv: str | Path | None,
    erddap_cache_dir: Path,
    *,
    http_get: Callable[[str, float], bytes] | None = None,
    dataset_id: str | None = None,
) -> dict[str, Any]:
    """Fetch CHIRPS via NOAA ERDDAP griddap.

    Parameters
    ----------
    months:
        All (year, month) pairs needed (climatology + study window).
    cfg:
        AuditConfig with chirps_erddap_url, chirps_erddap_variable, http_timeout_s.
    bbox:
        [west, south, east, north] in WGS84.
    out_csv:
        Target CSV path; written atomically.
    erddap_cache_dir:
        Shared cell cache root (``data/audit/_external/chirps_erddap/``).
    http_get:
        Injectable callable ``(url, timeout_s) -> bytes`` for offline testing.

    Returns
    -------
    dict with keys: rows, errors, to_download, details, beyond.
    """
    erddap_url = str(cfg.chirps_erddap_url)
    variable = str(cfg.chirps_erddap_variable)
    timeout_s = float(cfg.http_timeout_s)
    getter = http_get if http_get is not None else _http_get_real
    attempts: list[dict[str, Any]] = []

    west, south, east, north = (float(v) for v in bbox)

    # Select cells whose centres fall inside the PLOT bbox.
    plot_cells = _cells_for_bbox(west, south, east, north)
    centre_lon = (west + east) / 2.0
    centre_lat = (south + north) / 2.0
    if not plot_cells:
        nc = _nearest_cell(centre_lon, centre_lat)
        plot_cells = [nc]
        used_nearest = True
    else:
        used_nearest = False

    # Determine coverage end.
    coverage_end = _fetch_coverage_end(
        erddap_url, timeout_s, http_get, attempts_sink=attempts
    )
    coverage_ym = _coverage_end_as_ym(coverage_end)

    # Split months into within-coverage and beyond-coverage.
    within: list[tuple[int, int]] = []
    beyond: list[tuple[int, int]] = []
    for ym in months:
        if coverage_ym is not None and ym > coverage_ym:
            beyond.append(ym)
        else:
            within.append(ym)

    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    retrieved_count = 0

    if within:
        for cell_lat, cell_lon in plot_cells:
            # Identify months not yet in the cell cache.
            to_fetch: list[tuple[int, int]] = []
            for ym in within:
                cp = _cell_cache_path(
                    erddap_cache_dir, cell_lat, cell_lon, ym[0], ym[1], dataset_id
                )
                if _load_cell_cache(cp) is None:
                    to_fetch.append(ym)

            if to_fetch:
                # Merge to_fetch into contiguous ranges and issue one request each.
                ranges: list[tuple[tuple[int, int], tuple[int, int]]] = []
                r_start = to_fetch[0]
                r_end = to_fetch[0]
                for i in range(1, len(to_fetch)):
                    prev_date = date(to_fetch[i - 1][0], to_fetch[i - 1][1], 1)
                    curr_date = date(to_fetch[i][0], to_fetch[i][1], 1)
                    if (curr_date - prev_date).days <= 32:
                        r_end = to_fetch[i]
                    else:
                        ranges.append((r_start, r_end))
                        r_start = to_fetch[i]
                        r_end = to_fetch[i]
                ranges.append((r_start, r_end))

                for rng_start, rng_end in ranges:
                    url = _build_erddap_csv_url(
                        erddap_url, variable, rng_start, rng_end, cell_lat, cell_lon
                    )
                    try:
                        raw = _call_getter(
                            getter, url, timeout_s, attempts_sink=attempts
                        )
                    except ChirpsError as exc:
                        err_str = str(exc)
                        # Fail-fast on 4xx: record all months in this range.
                        for ym in to_fetch:
                            if rng_start <= ym <= rng_end:
                                errors.append({
                                    "year": ym[0],
                                    "month": ym[1],
                                    "error": "ChirpsError: %s" % err_str,
                                })
                                # Write None to cache so we don't re-request.
                                cp = _cell_cache_path(
                                    erddap_cache_dir, cell_lat, cell_lon,
                                    ym[0], ym[1], dataset_id,
                                )
                                _save_cell_cache(cp, {"precip_mm": None, "error": err_str})
                        continue

                    parsed = _parse_erddap_csv(raw)
                    fetched_obs: dict[tuple[int, int], float | None] = {}
                    for obs in parsed:
                        ym_obs = _time_to_ym(obs["time"])
                        if ym_obs is not None:
                            fetched_obs[ym_obs] = obs["precip"]

                    for ym in to_fetch:
                        if rng_start <= ym <= rng_end:
                            p = fetched_obs.get(ym)
                            cp = _cell_cache_path(
                                erddap_cache_dir, cell_lat, cell_lon,
                                ym[0], ym[1], dataset_id,
                            )
                            _save_cell_cache(cp, {"precip_mm": p})

        # Aggregate across cells for each within-coverage month.
        for ym in within:
            cell_values: list[float] = []
            for cell_lat, cell_lon in plot_cells:
                cp = _cell_cache_path(
                    erddap_cache_dir, cell_lat, cell_lon, ym[0], ym[1], dataset_id
                )
                cached = _load_cell_cache(cp)
                if cached is not None and cached.get("precip_mm") is not None:
                    cell_values.append(float(cached["precip_mm"]))

            # Only add to errors if not already recorded from request failure.
            already_errored = any(
                e["year"] == ym[0] and e["month"] == ym[1] for e in errors
            )
            if not cell_values:
                if not already_errored:
                    errors.append({
                        "year": ym[0],
                        "month": ym[1],
                        "error": "ChirpsError: No valid ERDDAP values for %04d-%02d" % ym,
                    })
            else:
                precip_mm = round(float(np.mean(cell_values)), 4)
                n_pixels = len(cell_values)
                rows.append({
                    "year": int(ym[0]),
                    "month": int(ym[1]),
                    "precip_mm": precip_mm,
                    "n_pixels": n_pixels,
                    "source": _ERDDAP_SOURCE_LABEL,
                })
                retrieved_count += 1

    if out_csv is not None:
        _write_csv(out_csv, rows)
        _write_meta_sidecar(Path(out_csv), beyond, dataset_id=dataset_id)

    retrieved_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    details: dict[str, Any] = {
        "method": "erddap",
        "erddap_url": erddap_url,
        "variable": variable,
        "dataset_id": dataset_id,
        "coverage_end": coverage_end,
        "months_requested": len(within),
        "months_retrieved": retrieved_count,
        "months_beyond_coverage": [
            {"year": ym[0], "month": ym[1]} for ym in beyond
        ],
        "cells_used": [{"lat": c[0], "lon": c[1]} for c in plot_cells],
        "nearest_cell_fallback": used_nearest,
        "retrieved_utc": retrieved_utc,
        "missing_months": [{"year": e["year"], "month": e["month"]} for e in errors],
        "attempts": attempts,
    }
    return {
        "rows": rows,
        "errors": errors,
        "to_download": 0,
        "details": details,
        "beyond": beyond,
    }


def _build_erddap_csv_url_daily(
    erddap_url: str,
    variable: str,
    year: int,
    lat: float,
    lon: float,
) -> str:
    """Build a griddap CSV URL for a full calendar year of daily data."""
    start_str = "%04d-01-01" % year
    end_str = "%04d-12-31" % year
    base = erddap_url.rstrip("/")
    return (
        "%s.csv?%s[(%s):1:(%s)][(%s):1:(%s)][(%s):1:(%s)]"
        % (base, variable, start_str, end_str, lat, lat, lon, lon)
    )


def _days_in_month(year: int, month: int) -> int:
    import calendar
    return calendar.monthrange(year, month)[1]


def _build_erddap_csv_url_daily_month(
    erddap_url: str,
    variable: str,
    ym: tuple[int, int],
    lat: float,
    lon: float,
) -> str:
    """Build a daily griddap CSV URL for one complete calendar month."""
    year, month = ym
    start_str = "%04d-%02d-01" % (year, month)
    end_str = "%04d-%02d-%02d" % (year, month, _days_in_month(year, month))
    base = erddap_url.rstrip("/")
    return (
        "%s.csv?%s[(%s):1:(%s)][(%s):1:(%s)][(%s):1:(%s)]"
        % (base, variable, start_str, end_str, lat, lat, lon, lon)
    )


def _aggregate_daily_to_monthly_detailed(
    daily_rows: list[dict[str, Any]],
    year: int,
) -> tuple[dict[tuple[int, int], float | None], dict[tuple[int, int], list[int]]]:
    """Aggregate daily rows and report the missing days for each month.

    The day count comes from ``calendar.monthrange(year, month)``; this is the
    canonical day-count table used for both acceptance and diagnostics.  The
    returned ``missing`` mapping contains only incomplete months and lists the
    day-of-month values that were absent or missing-valued.
    """
    day_values: dict[tuple[int, int], float] = {}
    for row in daily_rows:
        dt = _parse_time(row.get("time", ""))
        if dt is None or dt.year != int(year):
            continue
        precip = row.get("precip")
        if precip is not None and math.isfinite(float(precip)):
            day_values[(dt.month, dt.day)] = float(precip)

    result: dict[tuple[int, int], float | None] = {}
    missing: dict[tuple[int, int], list[int]] = {}
    for month in range(1, 13):
        days = _days_in_month(year, month)
        monthly_total = 0.0
        missing_days: list[int] = []
        for day in range(1, days + 1):
            value = day_values.get((month, day))
            if value is None:
                missing_days.append(day)
            else:
                monthly_total += value
        ym = (year, month)
        if missing_days:
            result[ym] = None
            missing[ym] = missing_days
        else:
            result[ym] = round(monthly_total, 4)
    return result, missing


def _aggregate_daily_to_monthly(
    daily_rows: list[dict[str, Any]],
    year: int,
) -> dict[tuple[int, int], float | None]:
    """Sum daily mm/day values to calendar-month totals for a given year.

    A month is accepted only when every day of that month is present and
    has a finite non-missing value.  Incomplete months map to None.
    """
    result, _missing = _aggregate_daily_to_monthly_detailed(daily_rows, year)
    return result


def _fetch_erddap_daily(
    months: list[tuple[int, int]],
    erddap_url: str,
    variable: str,
    timeout_s: float,
    bbox: Sequence[float],
    erddap_cache_dir: Path,
    dataset_id: str,
    *,
    http_get: Callable[[str, float], bytes] | None = None,
) -> dict[str, Any]:
    """Fetch daily CHIRPS from ERDDAP and aggregate to monthly totals.

    One request per cell per year.  If a year request fails, retries month-by-month.
    Returns a result dict compatible with _fetch_erddap output format.
    """
    getter = http_get if http_get is not None else _http_get_real
    attempts: list[dict[str, Any]] = []
    west, south, east, north = (float(v) for v in bbox)
    plot_cells = _cells_for_bbox(west, south, east, north)
    centre_lon = (west + east) / 2.0
    centre_lat = (south + north) / 2.0
    if not plot_cells:
        nc = _nearest_cell(centre_lon, centre_lat)
        plot_cells = [nc]
        used_nearest = True
    else:
        used_nearest = False

    years_needed = sorted({ym[0] for ym in months})

    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    source_label = "%s daily summed to monthly" % dataset_id

    for cell_lat, cell_lon in plot_cells:
        for year in years_needed:
            months_in_year = [
                (year, month) for month in range(1, 13) if (year, month) in months
            ]
            url_year = _build_erddap_csv_url_daily(
                erddap_url, variable, year, cell_lat, cell_lon
            )
            monthly: dict[tuple[int, int], float | None] = {}
            try:
                raw = _call_getter(
                    getter, url_year, timeout_s, attempts_sink=attempts
                )
                daily_rows = _parse_erddap_csv(raw)
                # Check for no-valid-values
                if not any(r.get("precip") is not None for r in daily_rows):
                    raise ChirpsError(
                        "daily fetch: no valid values for year %d [%s]"
                        % (year, _ERR_NO_VALID_VALUES)
                    )
                monthly, _missing_by_month = _aggregate_daily_to_monthly_detailed(
                    daily_rows, year
                )
            except ChirpsError:
                # The full-year response failed.  Every requested month is
                # retried below with a complete calendar-month request.
                monthly = {}

            for ym in months_in_year:
                cp = _cell_cache_path(
                    erddap_cache_dir, cell_lat, cell_lon,
                    ym[0], ym[1], dataset_id,
                )
                total = monthly.get(ym)
                if total is not None:
                    _save_cell_cache(
                        cp, {"precip_mm": total, "source": source_label}
                    )
                    continue
                # Incomplete or failed full-year response: request the whole
                # calendar month explicitly.  This is the recovery path that
                # prevents a truncated year request from poisoning every month.
                try:
                    url_m = _build_erddap_csv_url_daily_month(
                        erddap_url, variable, ym, cell_lat, cell_lon
                    )
                    raw_m = _call_getter(
                        getter, url_m, timeout_s, attempts_sink=attempts
                    )
                    daily_m = _parse_erddap_csv(raw_m)
                    monthly_m, missing_m = _aggregate_daily_to_monthly_detailed(
                        daily_m, ym[0]
                    )
                    total_m = monthly_m.get(ym)
                    if total_m is None:
                        _save_cell_cache(cp, {
                            "precip_mm": None,
                            "source": source_label,
                            "incomplete_days": True,
                            "missing_days": missing_m.get(ym, []),
                        })
                    else:
                        _save_cell_cache(
                            cp, {"precip_mm": total_m, "source": source_label}
                        )
                except Exception as exc2:
                    errors.append({
                        "year": ym[0], "month": ym[1],
                        "error": "daily: %s" % exc2,
                    })
                    _save_cell_cache(
                        cp, {"precip_mm": None, "error": str(exc2)}
                    )

    # Aggregate across cells
    retrieved_count = 0
    for ym in months:
        cell_values = []
        for cell_lat, cell_lon in plot_cells:
            cp = _cell_cache_path(erddap_cache_dir, cell_lat, cell_lon, ym[0], ym[1], dataset_id)
            cached = _load_cell_cache(cp)
            if cached is not None and cached.get("precip_mm") is not None:
                cell_values.append(float(cached["precip_mm"]))
        already_errored = any(e["year"] == ym[0] and e["month"] == ym[1] for e in errors)
        if cell_values:
            precip_mm = round(float(np.mean(cell_values)), 4)
            rows.append({
                "year": int(ym[0]), "month": int(ym[1]),
                "precip_mm": precip_mm,
                "n_pixels": len(cell_values),
                "source": source_label,
            })
            retrieved_count += 1
        elif not already_errored:
            errors.append({
                "year": ym[0], "month": ym[1],
                "error": "daily: no valid values for %04d-%02d" % ym,
            })

    return {
        "rows": rows,
        "errors": errors,
        "to_download": 0,
        "details": {
            "method": "erddap_daily",
            "erddap_url": erddap_url,
            "variable": variable,
            "dataset_id": dataset_id,
            "months_requested": len(months),
            "months_retrieved": retrieved_count,
            "nearest_cell_fallback": used_nearest,
            "attempts": attempts,
        },
        "beyond": [],
    }


def _fetch_erddap_candidate(
    months: list[tuple[int, int]],
    host: str,
    dataset: dict,
    cfg: Any,
    bbox: Sequence[float],
    erddap_cache_dir: Path,
    audit_end_ym: tuple[int, int] | None,
    *,
    http_get: Callable[[str, float], bytes] | None = None,
) -> dict[str, Any]:
    """Fetch one (host, dataset) candidate; return standardised result dict.

    Returned dict keys: rows, errors, details (includes host/dataset/kind),
    beyond, outcome_class, n_valid_months, last_valid_month.
    """
    dataset_id = dataset["id"]
    kind = dataset["kind"]
    variable = dataset.get("variable", "precip")
    timeout_s = float(cfg.http_timeout_s)

    erddap_url = _build_erddap_url_for_dataset(host, dataset_id)

    # Check .das for coverage end (also validates dataset reachability)
    getter = http_get if http_get is not None else _http_get_real
    das_url = erddap_url.rstrip("/") + ".das"
    coverage_end: str | None = None
    try:
        das_raw = getter(das_url, timeout_s)
        coverage_end = _parse_das_coverage_end(das_raw.decode("utf-8", errors="replace"))
        # Let _fetch_erddap reuse this .das result rather than fetching again.
        _COVERAGE_END_CACHE[erddap_url] = coverage_end
    except ChirpsError as exc:
        _COVERAGE_END_CACHE[erddap_url] = None
        err_msg = str(exc)
        body_b = b""
        try:
            # Try to extract body from the error message for classification
            import urllib.error
        except Exception:
            pass
        error_class = _ERR_HOST_UNREACHABLE if "attempt" in err_msg.lower() else _ERR_NO_RESULTS
        if "unknown datasetid" in err_msg.lower():
            error_class = _ERR_DATASET_UNAVAILABLE
        elif "HTTP 4" in err_msg:
            error_class = _ERR_DATASET_UNAVAILABLE if "404" in err_msg else _ERR_HTTP_4XX_OTHER
        elif "HTTP 5" in err_msg:
            error_class = _ERR_HTTP_5XX
        elif "attempt" in err_msg.lower():
            error_class = _ERR_HOST_UNREACHABLE
        return {
            "rows": [], "errors": [], "beyond": [],
            "details": {"host": host, "dataset": dataset_id, "kind": kind,
                        "das_coverage_end": None, "erddap_url": erddap_url},
            "outcome_class": error_class,
            "n_valid_months": 0,
            "last_valid_month": None,
        }
    except Exception as exc:
        _COVERAGE_END_CACHE[erddap_url] = None
        return {
            "rows": [], "errors": [], "beyond": [],
            "details": {"host": host, "dataset": dataset_id, "kind": kind,
                        "das_coverage_end": None, "erddap_url": erddap_url},
            "outcome_class": _ERR_HOST_UNREACHABLE,
            "n_valid_months": 0,
            "last_valid_month": None,
        }

    if kind == "monthly":
        # Use _fetch_erddap with this specific host/dataset URL
        # Temporarily set cfg attributes via a proxy object
        class _CfgProxy:
            def __getattr__(self, name):
                return getattr(cfg, name)
        proxy = _CfgProxy()
        proxy.chirps_erddap_url = erddap_url
        proxy.chirps_erddap_variable = variable
        result = _fetch_erddap(
            months, proxy, bbox, None,
            erddap_cache_dir,
            http_get=http_get,
            dataset_id=dataset_id,
        )
        result_rows = result["rows"]
        result_errors = result["errors"]
        result_beyond = result["beyond"]
    else:
        # Daily dataset
        result = _fetch_erddap_daily(
            months, erddap_url, variable, timeout_s, bbox,
            erddap_cache_dir, dataset_id,
            http_get=http_get,
        )
        result_rows = result["rows"]
        result_errors = result["errors"]
        result_beyond = []

    # Count valid months (months up to audit_end_ym that have a valid value)
    valid_months_set = {(r["year"], r["month"]) for r in result_rows}
    if audit_end_ym is not None:
        valid_needed = {ym for ym in valid_months_set if ym <= audit_end_ym}
    else:
        valid_needed = valid_months_set
    n_valid = len(valid_needed)
    last_valid: tuple[int, int] | None = max(valid_months_set) if valid_months_set else None
    last_valid_str = "%04d-%02d" % last_valid if last_valid else None

    # Is this candidate COMPLETE?
    # Complete = every needed month up to audit_end_ym has a valid value
    months_up_to_end = {ym for ym in months if audit_end_ym is None or ym <= audit_end_ym}
    is_complete = months_up_to_end.issubset(valid_months_set) and bool(months_up_to_end)

    outcome = "complete" if is_complete else ("partial" if n_valid > 0 else "empty")

    return {
        "rows": result_rows,
        "errors": result_errors,
        "beyond": result_beyond,
        "details": {
            "host": host,
            "dataset": dataset_id,
            "kind": kind,
            "das_coverage_end": coverage_end,
            "erddap_url": erddap_url,
            "months_requested": len(months),
            "months_retrieved": len(result_rows),
        },
        "outcome_class": outcome,
        "n_valid_months": n_valid,
        "last_valid_month": last_valid_str,
        "is_complete": is_complete,
    }


def _configured_dataset_ids(cfg: Any) -> set[str]:
    """Return the dataset ids currently configured (defaults to monthly P05)."""
    datasets = getattr(cfg, "chirps_erddap_datasets", None)
    if isinstance(datasets, (list, tuple)) and datasets:
        ids = {
            str(ds.get("id"))
            for ds in datasets
            if isinstance(ds, dict) and ds.get("id")
        }
        if ids:
            return ids
    return {"chirps20GlobalMonthlyP05"}


def _iter_candidates(cfg: Any) -> list[tuple[str, dict]]:
    """Return (host, dataset) candidates, host-major, monthly before daily."""
    hosts = getattr(cfg, "chirps_erddap_hosts", None)
    datasets = getattr(cfg, "chirps_erddap_datasets", None)
    if not isinstance(hosts, (list, tuple)) or not hosts:
        return []
    if not isinstance(datasets, (list, tuple)) or not datasets:
        return []
    candidates: list[tuple[str, dict]] = []
    for host in hosts:
        ordered = sorted(
            (dict(ds) for ds in datasets if isinstance(ds, dict)),
            key=lambda d: 0 if d.get("kind") == "monthly" else 1,
        )
        for dataset in ordered:
            candidates.append((str(host), dataset))
    return candidates


def _fetch_erddap_multi(
    months: list[tuple[int, int]],
    cfg: Any,
    bbox: Sequence[float],
    out_csv: str | Path,
    erddap_cache_dir: Path,
    audit_end_ym: tuple[int, int] | None = None,
    *,
    http_get: Callable[[str, float], bytes] | None = None,
) -> dict[str, Any]:
    """Multi-host/multi-dataset ERDDAP fetch with candidate selection.

    Candidates are evaluated lazily (host-major, monthly before daily within a
    host).  Evaluation stops at the first COMPLETE candidate.  If none is
    complete, the candidate with the most valid needed months wins (ties keep
    the earlier candidate).

    The selected candidate alone supplies the CSV: datasets are never mixed.
    A failed or worse refetch never replaces an existing valid CSV/sidecar.
    """
    candidates = _iter_candidates(cfg)
    if not candidates:
        # Legacy single-host configuration / MagicMock config: keep old path.
        return _fetch_erddap(
            months, cfg, bbox, out_csv, erddap_cache_dir, http_get=http_get
        )

    attempts: list[dict] = []
    best_result: dict | None = None
    best_n: int = -1

    for host, dataset in candidates:
        cand = _fetch_erddap_candidate(
            months, host, dataset, cfg, bbox, erddap_cache_dir, audit_end_ym,
            http_get=http_get,
        )
        attempts.append({
            "host": host,
            "dataset": dataset["id"],
            "kind": dataset.get("kind", "monthly"),
            "outcome_class": cand["outcome_class"],
            "n_valid_months": cand["n_valid_months"],
            "last_valid_month": cand["last_valid_month"],
        })
        if cand.get("is_complete"):
            best_result = cand
            break
        if cand["n_valid_months"] > best_n:
            best_n = cand["n_valid_months"]
            best_result = cand

    if best_result is None:
        return {
            "rows": [], "errors": [], "to_download": 0, "beyond": [],
            "details": {
                "attempts": attempts,
                "selected": None,
                "das_coverage_end": None,
                "months_requested": len(months),
                "months_retrieved": 0,
                "months_unavailable_tail": len(months),
                "incomplete_months": [],
                "reused": False,
            },
        }

    rows = list(best_result["rows"])
    errors = list(best_result["errors"])
    beyond = best_result.get("beyond", [])
    selected_host = best_result["details"].get("host", "")
    selected_dataset = best_result["details"].get("dataset", "")
    selected_kind = best_result["details"].get("kind", "monthly")

    # Tail and interior holes, computed from the selected candidate only.
    valid_set = {(r["year"], r["month"]) for r in rows}
    if valid_set:
        last_valid_ym = max(valid_set)
        tail_months = [ym for ym in months if ym > last_valid_ym]
        months_unavailable_tail = len(tail_months)
        incomplete = [ym for ym in months if ym <= last_valid_ym and ym not in valid_set]
        # Months after the last valid month are unavailable upstream, not
        # failures.  Drop their fetch errors and record them as "beyond".
        errors = [
            e for e in errors
            if (int(e["year"]), int(e["month"])) <= last_valid_ym
        ]
        beyond = tail_months
    else:
        months_unavailable_tail = len(months)
        incomplete = []

    # Never replace a valid existing CSV/sidecar with a worse result.
    old_meta = _read_meta_sidecar_full(Path(out_csv))
    old_rows = _read_csv_rows(Path(out_csv))
    old_dataset = None
    if old_meta is not None and old_rows:
        old_dataset = old_meta.get("dataset_id") or "chirps20GlobalMonthlyP05"
    old_months = {(r["year"], r["month"]) for r in old_rows}
    new_months = {(r["year"], r["month"]) for r in rows}
    kept_existing = False
    if old_rows and (not rows or not old_months.issubset(new_months)):
        same_dataset = old_dataset is None or old_dataset == selected_dataset
        if same_dataset or not rows:
            # A failed refetch, or a genuinely worse result from the same
            # dataset: keep the old files untouched and reuse their rows.
            rows = old_rows
            errors = []
            beyond = []
            kept_existing = True
            selected_dataset = old_dataset or selected_dataset
            if old_meta:
                selected_host = old_meta.get("host") or selected_host
                selected_kind = old_meta.get("kind") or selected_kind
            valid_set = {(r["year"], r["month"]) for r in rows}
            if valid_set:
                last_valid_ym = max(valid_set)
                months_unavailable_tail = len(
                    [ym for ym in months if ym > last_valid_ym]
                )
                incomplete = [
                    ym for ym in months if ym <= last_valid_ym and ym not in valid_set
                ]
            else:
                months_unavailable_tail = len(months)
                incomplete = []

    if not kept_existing:
        _write_csv(out_csv, rows)
        _write_meta_sidecar(
            Path(out_csv), beyond, dataset_id=selected_dataset,
            host=selected_host, kind=selected_kind,
        )

    details = {
        "attempts": attempts,
        "selected": {
            "host": selected_host,
            "dataset": selected_dataset,
            "kind": selected_kind,
        },
        "das_coverage_end": best_result["details"].get("das_coverage_end"),
        "months_requested": len(months),
        "months_retrieved": len(rows),
        "months_unavailable_tail": months_unavailable_tail,
        "incomplete_months": [
            {"year": ym[0], "month": ym[1]} for ym in incomplete
        ],
        "reused": bool(kept_existing),
        "last_valid_month": (
            "%04d-%02d" % max(valid_set) if valid_set else None
        ),
    }

    return {
        "rows": rows,
        "errors": errors + [
            {"year": ym[0], "month": ym[1], "error": "internal_hole"}
            for ym in incomplete
        ],
        "to_download": 0,
        "details": details,
        "beyond": beyond,
    }


# ===========================================================================
# ===========================================================================
# ===========================================================================

def _local_candidates(local_dir: Path, year: int, month: int) -> list[Path]:
    base = "chirps-v2.0.%04d.%02d" % (int(year), int(month))
    return [
        local_dir / (base + ".tif"),
        local_dir / (base + ".tif.gz"),
    ]


def _find_local(local_dir: Path, year: int, month: int) -> Path | None:
    for candidate in _local_candidates(local_dir, year, month):
        if candidate.is_file():
            return candidate
    matches = sorted(
        path
        for path in local_dir.glob("*.tif*")
        if ("%04d" % year) in path.name and (".%02d." % month) in path.name
    )
    return matches[0] if matches else None


def _decompress_gz(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    try:
        with gzip.open(source, "rb") as reader, temporary.open("wb") as writer:
            shutil.copyfileobj(reader, writer)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()


def _pixel_window(
    transform: Any, width: int, height: int, bbox: Sequence[float]
) -> tuple[int, int, int, int]:
    """Pure affine window calculation (avoids GDAL rowcol in small envs)."""
    west, south, east, north = (float(v) for v in bbox)
    inverse = ~transform
    cols = [
        inverse.a * west + inverse.b * north + inverse.c,
        inverse.a * east + inverse.b * south + inverse.c,
    ]
    rows_vals = [
        inverse.d * west + inverse.e * north + inverse.f,
        inverse.d * east + inverse.e * south + inverse.f,
    ]
    col0 = max(0, min(width, int(math.floor(min(cols)))))
    col1 = max(0, min(width, int(math.ceil(max(cols)))))
    row0 = max(0, min(height, int(math.floor(min(rows_vals)))))
    row1 = max(0, min(height, int(math.ceil(max(rows_vals)))))
    if col1 <= col0 or row1 <= row0:
        col = min(max(int(math.floor((cols[0] + cols[1]) / 2.0)), 0), width - 1)
        row = min(
            max(int(math.floor((rows_vals[0] + rows_vals[1]) / 2.0)), 0), height - 1
        )
        return row, col, 1, 1
    return row0, col0, row1 - row0, col1 - col0


def _read_precip(source_path: Path, bbox: Sequence[float]) -> tuple[float, int]:
    """Read the mean valid CHIRPS value intersecting a lon/lat bbox."""
    import rasterio
    from rasterio.windows import Window

    temporary: Path | None = None
    raster_path = source_path
    if source_path.suffix.lower() == ".gz":
        fd, name = tempfile.mkstemp(suffix=".tif", prefix="chirps_")
        os.close(fd)
        temporary = Path(name)
        _decompress_gz(source_path, temporary)
        raster_path = temporary
    try:
        with rasterio.open(raster_path) as source:
            row, col, h, w = _pixel_window(
                source.transform, source.width, source.height, bbox
            )
            window = Window(col, row, w, h)
            data = source.read(1, window=window).astype("float64")
            nodata = source.nodata
            valid = np.isfinite(data)
            if nodata is not None:
                valid &= data != float(nodata)
            valid &= data > -9998.0
            if not np.any(valid):
                raise ChirpsError("CHIRPS window contains only nodata.")
            return float(np.mean(data[valid])), int(np.count_nonzero(valid))
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _fetch_local(
    months: list[tuple[int, int]],
    cfg: Any,
    bbox: Sequence[float],
    out_csv: str | Path,
) -> dict[str, Any]:
    """Fetch CHIRPS from local .tif / .tif.gz files (unchanged Phase 1 logic)."""
    local_dir = Path(cfg.chirps_local_dir)
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for year, month in months:
        try:
            local = _find_local(local_dir, year, month)
            if local is None:
                raise ChirpsError(
                    "CHIRPS file not found in chirps_local_dir for %04d-%02d."
                    % (year, month)
                )
            precip, n_pixels = _read_precip(local, bbox)
            rows.append({
                "year": int(year),
                "month": int(month),
                "precip_mm": round(float(precip), 4),
                "n_pixels": int(n_pixels),
                "source": "local:%s" % local.name,
            })
        except Exception as exc:
            errors.append({
                "year": int(year),
                "month": int(month),
                "error": "%s: %s" % (type(exc).__name__, exc),
            })
    _write_csv(out_csv, rows)
    _write_meta_sidecar(Path(out_csv), [])
    details: dict[str, Any] = {
        "method": "local",
        "local_dir": str(local_dir),
        "missing_months": [{"year": e["year"], "month": e["month"]} for e in errors],
    }
    return {
        "rows": rows,
        "errors": errors,
        "to_download": 0,
        "details": details,
        "beyond": [],
    }


# ===========================================================================
# CHC-TIF method (old path, now with fail-fast on consecutive 4xx)
# ===========================================================================

def _download_month_chc(
    year: int,
    month: int,
    cfg: Any,
    external_dir: Path,
    *,
    downloader: Callable[[int, int, Any, Path], Path] | None = None,
) -> Path:
    """Download one month's global CHIRPS tif.gz from CHC."""
    external_dir.mkdir(parents=True, exist_ok=True)
    filename = "chirps-v2.0.%04d.%02d.tif.gz" % (int(year), int(month))
    target = external_dir / filename
    if target.is_file() and target.stat().st_size > 0:
        return target
    if downloader is not None:
        return downloader(year, month, cfg, external_dir)
    url = str(cfg.chirps_url_template).format(year=int(year), month=int(month))
    temporary = target.with_name(target.name + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GeoSpectra-Audit/1.0"})
        with urllib.request.urlopen(req, timeout=float(cfg.http_timeout_s)) as response:
            with temporary.open("wb") as handle:
                shutil.copyfileobj(response, handle)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
    return target


def _fetch_chc_tif(
    months: list[tuple[int, int]],
    cfg: Any,
    bbox: Sequence[float],
    out_csv: str | Path,
    external_dir: Path,
    *,
    downloader: Callable[[int, int, Any, Path], Path] | None = None,
) -> dict[str, Any]:
    """Download CHIRPS global tif.gz files from CHC with fail-fast on 4xx."""
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    consecutive_4xx = 0
    abort_msg: str | None = None

    to_download = sum(
        1
        for year, month in months
        if not (
            (external_dir / ("chirps-v2.0.%04d.%02d.tif.gz" % (year, month))).is_file()
            and (
                external_dir / ("chirps-v2.0.%04d.%02d.tif.gz" % (year, month))
            ).stat().st_size > 0
        )
    )

    for year, month in months:
        if abort_msg is not None:
            errors.append({
                "year": int(year),
                "month": int(month),
                "error": "Skipped: %s" % abort_msg,
            })
            continue
        try:
            source_path = _download_month_chc(
                year, month, cfg, external_dir, downloader=downloader
            )
            consecutive_4xx = 0
            precip, n_pixels = _read_precip(source_path, bbox)
            rows.append({
                "year": int(year),
                "month": int(month),
                "precip_mm": round(float(precip), 4),
                "n_pixels": int(n_pixels),
                "source": "download:%s" % source_path.name,
            })
        except urllib.error.HTTPError as exc:
            if 400 <= exc.code < 500:
                consecutive_4xx += 1
                errors.append({
                    "year": int(year),
                    "month": int(month),
                    "error": "HTTPError: HTTP Error %d: %s" % (exc.code, exc.reason),
                })
                if consecutive_4xx >= 3:
                    abort_msg = (
                        "CHC host returned %d consecutive HTTP %d responses; "
                        "the host may be blocking automated access. "
                        "Aborting remaining months." % (consecutive_4xx, exc.code)
                    )
            else:
                consecutive_4xx = 0
                errors.append({
                    "year": int(year),
                    "month": int(month),
                    "error": "HTTPError: HTTP Error %d: %s" % (exc.code, exc.reason),
                })
        except Exception as exc:
            consecutive_4xx = 0
            errors.append({
                "year": int(year),
                "month": int(month),
                "error": "%s: %s" % (type(exc).__name__, exc),
            })

    _write_csv(out_csv, rows)
    _write_meta_sidecar(Path(out_csv), [])
    details: dict[str, Any] = {
        "method": "chc_tif",
        "csv": str(out_csv),
        "errors": errors,
        "files_to_download": to_download,
        "local_dir": cfg.chirps_local_dir,
        "abort_reason": abort_msg,
        "missing_months": [{"year": e["year"], "month": e["month"]} for e in errors],
    }
    return {
        "rows": rows,
        "errors": errors,
        "to_download": to_download,
        "details": details,
        "beyond": [],
    }


# ===========================================================================
# Unified public entry-point  — this is the single mockable dispatch function.
# ``run_chirps`` calls it so that test mocks on ``fetch_chirps_monthly``
# intercept all fetch activity regardless of method.
# ===========================================================================

def fetch_chirps_monthly(
    window: Sequence[date],
    cfg: Any,
    bbox: Sequence[float],
    out_csv: str | Path,
    external_dir: str | Path,
    *,
    months: Iterable[tuple[int, int]] | None = None,
    downloader: Callable[[int, int, Any, Path], Path] | None = None,
    http_get: Callable[[str, float], bytes] | None = None,
) -> dict[str, Any]:
    """Fetch monthly CHIRPS rainfall and write the rainfall CSV.

    Dispatches based on ``cfg.chirps_method``:

    * ``"erddap"`` (default) — NOAA ERDDAP griddap; ``http_get`` is an
      injectable callable for offline testing.
    * ``"local"`` — reads from ``cfg.chirps_local_dir``; ``downloader`` is
      never called.
    * ``"chc_tif"`` — downloads from CHC; ``downloader`` overrides the HTTP
      layer for offline testing.

    When a ``downloader`` is injected and ``chirps_method == "erddap"``, the
    call is re-routed to ``chc_tif`` for backward compatibility with tests
    that pre-date the ERDDAP path.

    Returns a dict with keys: ``rows``, ``errors``, ``to_download``.
    Additional keys (``details``, ``beyond``) are present for internal use.
    """
    selected = list(months) if months is not None else chirps_months_needed(window, cfg)
    method = getattr(cfg, "chirps_method", "erddap")

    # When a custom downloader is injected, re-route to chc_tif for
    # backward compatibility with pre-erddap tests.
    if downloader is not None and method == "erddap":
        method = "chc_tif"

    if method == "erddap":
        erddap_cache_dir = Path(external_dir).parent / "chirps_erddap"
        end = window[-1] if len(window) else None
        audit_end_ym = (int(end.year), int(end.month)) if end is not None else None
        return _fetch_erddap_multi(
            selected,
            cfg,
            bbox,
            out_csv,
            erddap_cache_dir,
            audit_end_ym=audit_end_ym,
            http_get=http_get,
        )
    elif method == "local" or cfg.chirps_local_dir:
        return _fetch_local(selected, cfg, bbox, out_csv)
    else:
        return _fetch_chc_tif(
            selected, cfg, bbox, out_csv, Path(external_dir), downloader=downloader
        )


# ===========================================================================
# Top-level source adapter
# ===========================================================================

def run_chirps(
    cfg: Any,
    grid: GridSpec,
    window: Sequence[Any],
    paths: PlotPaths,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Non-fatal CHIRPS source adapter.

    Calls ``fetch_chirps_monthly`` (which is mockable by tests) and translates
    its result into the standard source-adapter dict.  Never raises; all
    failures are returned as ``status: "failed"``.
    """
    try:
        if not bool(cfg.chirps_enabled):
            return {
                "status": "skipped",
                "error": None,
                "n_items": 0,
                "dir": None,
                "details": {"reason": "chirps_enabled is false"},
            }

        start, end = window
        required_months = set(chirps_months_needed(window, cfg))

        # Reuse existing CSV only if it's complete and was produced by a
        # dataset that is still configured.  Datasets are never mixed.
        configured_ids = _configured_dataset_ids(cfg)
        if paths.chirps_csv.is_file() and not overwrite:
            csv_months = _read_csv_months(paths.chirps_csv)
            sidecar_beyond, sidecar_dataset_id = _read_meta_sidecar(paths.chirps_csv)
            # Old sidecars without dataset_id are treated as monthly chirps20GlobalMonthlyP05.
            if sidecar_dataset_id is None and sidecar_beyond is not None:
                sidecar_dataset_id = "chirps20GlobalMonthlyP05"
            dataset_still_configured = (
                sidecar_dataset_id is not None
                and sidecar_dataset_id in configured_ids
            )

            if (csv_months is not None and sidecar_beyond is not None
                    and dataset_still_configured):
                expected_months = required_months - set(sidecar_beyond)
                if csv_months >= expected_months and len(csv_months) > 0:
                    # CSV is complete — reuse it.
                    rows_in_csv = sorted(csv_months)
                    n_rows = len(rows_in_csv)
                    first_month = "%04d-%02d" % rows_in_csv[0] if n_rows > 0 else None
                    last_month = "%04d-%02d" % rows_in_csv[-1] if n_rows > 0 else None
                    reuse_warnings: list[str] = []
                    if n_rows > 0 and sidecar_dataset_id:
                        tail = [
                            ym for ym in required_months
                            if ym > rows_in_csv[-1]
                        ]
                        if tail:
                            reuse_warnings.append(
                                "CHIRPS rainfall unavailable after %s from %s; "
                                "rainfall columns for later seasons are blank."
                                % (last_month, sidecar_dataset_id)
                            )
                    return {
                        "status": "ok",
                        "error": None,
                        "n_items": n_rows,
                        "dir": str(paths.rainfall_dir),
                        "details": {
                            "reused": True,
                            "csv": str(paths.chirps_csv),
                            "n_rows": n_rows,
                            "first_month": first_month,
                            "last_month": last_month,
                            "dataset_id": sidecar_dataset_id,
                        },
                        "_warnings": reuse_warnings,
                    }
            # CSV or sidecar missing/incomplete — refetch below.

        raw_bbox = [
            float(v)
            for v in (
                grid.bounds[0],
                grid.bounds[1],
                grid.bounds[2],
                grid.bounds[3],
            )
        ]
        from rasterio.warp import transform_bounds

        bbox = list(
            transform_bounds(
                grid.crs,
                "EPSG:4326",
                raw_bbox[0],
                raw_bbox[1],
                raw_bbox[2],
                raw_bbox[3],
                densify_pts=21,
            )
        )

        result = fetch_chirps_monthly(
            (start, end),
            cfg,
            bbox,
            paths.chirps_csv,
            paths.external_chirps_dir,
        )

        rows = result.get("rows", [])
        errors = result.get("errors", [])
        beyond = result.get("beyond", [])
        details = dict(result.get("details") or {})
        details["csv"] = str(paths.chirps_csv)

        # Build coverage-gap warning (non-empty when months fall after the last
        # valid month).  This reaches manifest["warnings"] through the adapter's
        # "_warnings" channel collected by acquisition.py.
        warnings_out: list[str] = []
        sorted_rows_for_warning = sorted(
            rows, key=lambda r: (r["year"], r["month"])
        )
        last_valid_month = None
        if sorted_rows_for_warning:
            last_valid_month = "%04d-%02d" % (
                sorted_rows_for_warning[-1]["year"],
                sorted_rows_for_warning[-1]["month"],
            )
        else:
            last_valid_month = details.get("last_valid_month")
        selected_info = details.get("selected") or {}
        selected_dataset = (
            selected_info.get("dataset") if isinstance(selected_info, dict) else None
        )
        tail_count = details.get("months_unavailable_tail")
        if tail_count is None:
            tail_count = len(beyond)
        if tail_count and last_valid_month and selected_dataset:
            warnings_out.append(
                "CHIRPS rainfall unavailable after %s from %s; "
                "rainfall columns for later seasons are blank."
                % (last_valid_month, selected_dataset)
            )
        elif beyond:
            cov_end = details.get("coverage_end") or "unknown"
            warnings_out.append(
                "CHIRPS rainfall unavailable after %s; "
                "rainfall adjustment cannot cover those seasons." % cov_end
            )

        # Determine status.  Months beyond coverage are NOT counted as failures.
        if errors:
            status = "failed"
            error: str | None = "%d month(s) failed; first: %s" % (
                len(errors),
                errors[0]["error"],
            )
        elif not rows and not beyond:
            status = "failed"
            error = "No CHIRPS month was read successfully."
        else:
            # ok: some rows retrieved, OR all requested months are beyond coverage
            status = "ok"
            error = None

        # Build extra details for the caller (also present on the reuse path).
        n_rows = len(rows)
        sorted_rows = sorted(rows, key=lambda r: (r["year"], r["month"]))
        first_month = (
            "%04d-%02d" % (sorted_rows[0]["year"], sorted_rows[0]["month"])
            if sorted_rows else None
        )
        last_month = (
            "%04d-%02d" % (sorted_rows[-1]["year"], sorted_rows[-1]["month"])
            if sorted_rows else None
        )
        details["n_rows"] = n_rows
        details["first_month"] = first_month
        details["last_month"] = last_month
        details["reused"] = False

        return {
            "status": status,
            "error": error,
            "n_items": len(rows),
            "dir": str(paths.rainfall_dir),
            "details": details,
            "_warnings": warnings_out,
        }

    except Exception as exc:
        return {
            "status": "failed",
            "error": "%s: %s" % (type(exc).__name__, exc),
            "n_items": 0,
            "dir": None,
            "details": {},
        }
