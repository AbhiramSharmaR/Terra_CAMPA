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
import gzip
import io
import json
import math
import os
import re
import shutil
import tempfile
import time
import urllib.error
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


def _write_meta_sidecar(csv_path: Path, beyond: list[tuple[int, int]]) -> None:
    """Write a sidecar .meta.json alongside the CSV to record beyond-coverage months."""
    meta_path = csv_path.with_suffix(".csv.meta.json")
    meta = {"beyond": [{"year": ym[0], "month": ym[1]} for ym in beyond]}
    write_atomic(meta_path, json.dumps(meta, indent=2).encode("utf-8"))


def _read_meta_sidecar(csv_path: Path) -> list[tuple[int, int]] | None:
    """Read the sidecar .meta.json and return beyond-coverage months as list of (year, month).
    
    Returns None if the sidecar is missing or unreadable.
    """
    meta_path = csv_path.with_suffix(".csv.meta.json")
    try:
        if not meta_path.is_file():
            return None
        with meta_path.open("r", encoding="utf-8") as f:
            meta = json.load(f)
        beyond = meta.get("beyond", [])
        return [(int(item["year"]), int(item["month"])) for item in beyond]
    except Exception:
        return None


# ===========================================================================
# ERDDAP method
# ===========================================================================

def _http_get_real(url: str, timeout_s: float) -> bytes:
    """Fetch *url* with retries on network errors and HTTP 5xx.

    Raises ``ChirpsError`` immediately on HTTP 4xx (never retries).
    """
    last_exc: Exception | None = None
    for attempt in range(_MAX_RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if 400 <= exc.code < 500:
                raise ChirpsError(
                    "HTTP %d from ERDDAP — will not retry: %s" % (exc.code, url)
                ) from exc
            # 5xx: retry with backoff
            last_exc = exc
        except OSError as exc:
            last_exc = exc
        if attempt < _MAX_RETRIES - 1:
            time.sleep(_RETRY_BASE_S * (2 ** attempt))
    raise ChirpsError(
        "ERDDAP request failed after %d attempts: %s — %s"
        % (_MAX_RETRIES, url, last_exc)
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
) -> str | None:
    """Return the ``time_coverage_end`` for the ERDDAP dataset, cached per URL."""
    if erddap_url in _COVERAGE_END_CACHE:
        return _COVERAGE_END_CACHE[erddap_url]
    das_url = erddap_url.rstrip("/") + ".das"
    getter = http_get if http_get is not None else _http_get_real
    try:
        raw = getter(das_url, timeout_s)
        result = _parse_das_coverage_end(raw.decode("utf-8", errors="replace"))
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
) -> Path:
    lat_tag = "%.6f" % lat
    lon_tag = "%.6f" % lon
    return erddap_cache_dir / ("%s_%s" % (lat_tag, lon_tag)) / (
        "%04d-%02d.json" % (year, month)
    )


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


def _time_to_ym(time_str: str) -> tuple[int, int] | None:
    """Parse ``2022-01-01T00:00:00Z`` → ``(2022, 1)``."""
    try:
        dt = datetime.fromisoformat(time_str.replace("Z", "+00:00"))
        return (dt.year, dt.month)
    except ValueError:
        return None


def _fetch_erddap(
    months: list[tuple[int, int]],
    cfg: Any,
    bbox: Sequence[float],
    out_csv: str | Path,
    erddap_cache_dir: Path,
    *,
    http_get: Callable[[str, float], bytes] | None = None,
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
    coverage_end = _fetch_coverage_end(erddap_url, timeout_s, http_get)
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
                cp = _cell_cache_path(erddap_cache_dir, cell_lat, cell_lon, ym[0], ym[1])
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
                        raw = getter(url, timeout_s)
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
                                    erddap_cache_dir, cell_lat, cell_lon, ym[0], ym[1]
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
                                erddap_cache_dir, cell_lat, cell_lon, ym[0], ym[1]
                            )
                            _save_cell_cache(cp, {"precip_mm": p})

        # Aggregate across cells for each within-coverage month.
        for ym in within:
            cell_values: list[float] = []
            for cell_lat, cell_lon in plot_cells:
                cp = _cell_cache_path(erddap_cache_dir, cell_lat, cell_lon, ym[0], ym[1])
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

    _write_csv(out_csv, rows)
    _write_meta_sidecar(Path(out_csv), beyond)

    retrieved_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    details: dict[str, Any] = {
        "method": "erddap",
        "erddap_url": erddap_url,
        "variable": variable,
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
    }
    return {
        "rows": rows,
        "errors": errors,
        "to_download": 0,
        "details": details,
        "beyond": beyond,
    }


# ===========================================================================
# Local method (unchanged behaviour from Phase 1)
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
        return _fetch_erddap(
            selected,
            cfg,
            bbox,
            out_csv,
            erddap_cache_dir,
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

        # Reuse existing CSV only if it's complete: has >=1 row and contains
        # all required months minus those known to be beyond coverage.
        if paths.chirps_csv.is_file() and not overwrite:
            csv_months = _read_csv_months(paths.chirps_csv)
            sidecar_beyond = _read_meta_sidecar(paths.chirps_csv)
            
            if csv_months is not None and sidecar_beyond is not None:
                expected_months = required_months - set(sidecar_beyond)
                if csv_months >= expected_months and len(csv_months) > 0:
                    # CSV is complete — reuse it.
                    rows_in_csv = sorted(csv_months)
                    n_rows = len(rows_in_csv)
                    first_month = "%04d-%02d" % rows_in_csv[0] if n_rows > 0 else None
                    last_month = "%04d-%02d" % rows_in_csv[-1] if n_rows > 0 else None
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
                        },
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

        # Build coverage-gap warning (non-empty when months fall after
        # time_coverage_end; only the erddap method populates "beyond").
        warnings_out: list[str] = []
        if beyond:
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
