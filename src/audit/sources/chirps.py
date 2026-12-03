"""Non-fatal CHIRPS monthly rainfall extraction."""

from __future__ import annotations

import csv
import gzip
import io
import math
import os
import shutil
import tempfile
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import numpy as np

from ..cache import PlotPaths, write_atomic
from ..schemas import GridSpec


class ChirpsError(RuntimeError):
    """Non-fatal CHIRPS acquisition error."""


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
    """Return study-window months plus the same calendar months in climatology.

    The result is sorted and unique. Climatology months are repeated for every
    year in ``chirps_climatology_start_year..chirps_climatology_end_year``.
    """
    start, end = window
    study = _month_range(start, end)
    month_numbers = sorted({month for _, month in study})
    needed = set(study)
    for year in range(
        int(cfg.chirps_climatology_start_year),
        int(cfg.chirps_climatology_end_year) + 1,
    ):
        for month in month_numbers:
            needed.add((int(year), int(month)))
    return sorted(needed)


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


def _download_month(
    year: int,
    month: int,
    cfg: Any,
    external_dir: Path,
) -> Path:
    external_dir.mkdir(parents=True, exist_ok=True)
    filename = "chirps-v2.0.%04d.%02d.tif.gz" % (int(year), int(month))
    target = external_dir / filename
    if target.is_file() and target.stat().st_size > 0:
        return target
    url = str(cfg.chirps_url_template).format(year=int(year), month=int(month))
    temporary = target.with_name(target.name + ".part")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "GeoSpectra-Audit/1.0"})
        with urllib.request.urlopen(request, timeout=float(cfg.http_timeout_s)) as response:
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


def _pixel_window(transform: Any, width: int, height: int, bbox: Sequence[float]) -> tuple[int, int, int, int]:
    """Pure affine window calculation (avoids GDAL rowcol in small envs)."""
    west, south, east, north = (float(v) for v in bbox)
    inverse = ~transform
    cols = [
        inverse.a * west + inverse.b * north + inverse.c,
        inverse.a * east + inverse.b * south + inverse.c,
    ]
    rows = [
        inverse.d * west + inverse.e * north + inverse.f,
        inverse.d * east + inverse.e * south + inverse.f,
    ]
    col0 = max(0, min(width, int(math.floor(min(cols)))))
    col1 = max(0, min(width, int(math.ceil(max(cols)))))
    row0 = max(0, min(height, int(math.floor(min(rows)))))
    row1 = max(0, min(height, int(math.ceil(max(rows)))))
    if col1 <= col0 or row1 <= row0:
        col = min(max(int(math.floor((cols[0] + cols[1]) / 2.0)), 0), width - 1)
        row = min(max(int(math.floor((rows[0] + rows[1]) / 2.0)), 0), height - 1)
        return row, col, 1, 1
    return row0, col0, row1 - row0, col1 - col0


def _read_precip(source_path: Path, bbox: Sequence[float]) -> tuple[float, int]:
    """Read the mean valid CHIRPS value intersecting a lon/lat bbox."""
    import math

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
            row, col, height, width = _pixel_window(
                source.transform, source.width, source.height, bbox
            )
            window = Window(col, row, width, height)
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


def fetch_chirps_monthly(
    window: Sequence[date],
    cfg: Any,
    bbox: Sequence[float],
    out_csv: str | Path,
    external_dir: str | Path,
    *,
    months: Iterable[tuple[int, int]] | None = None,
    downloader: Callable[[int, int, Any, Path], Path] | None = None,
) -> dict[str, Any]:
    """Fetch/cache monthly CHIRPS and write the rainfall CSV.

    One bad month is recorded and skipped; it never aborts the other months.
    """
    selected = list(months) if months is not None else chirps_months_needed(window, cfg)
    external = Path(external_dir)
    local_dir = Path(cfg.chirps_local_dir) if cfg.chirps_local_dir else None
    download = downloader or _download_month
    to_download = 0
    if local_dir is None:
        for year, month in selected:
            target = external / ("chirps-v2.0.%04d.%02d.tif.gz" % (year, month))
            if not (target.is_file() and target.stat().st_size > 0):
                to_download += 1
    print(
        "CHIRPS: %d month(s) requested, %d file(s) will be downloaded."
        % (len(selected), to_download)
    )

    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for year, month in selected:
        try:
            source_label = ""
            if local_dir is not None:
                local = _find_local(local_dir, year, month)
                if local is None:
                    raise ChirpsError(
                        "CHIRPS file not found in chirps_local_dir for %04d-%02d."
                        % (year, month)
                    )
                source_path = local
                source_label = "local:%s" % local.name
            else:
                source_path = download(year, month, cfg, external)
                source_label = "download:%s" % source_path.name
            precip, n_pixels = _read_precip(source_path, bbox)
            rows.append(
                {
                    "year": int(year),
                    "month": int(month),
                    "precip_mm": round(float(precip), 4),
                    "n_pixels": int(n_pixels),
                    "source": source_label,
                }
            )
        except Exception as exc:
            errors.append(
                {
                    "year": int(year),
                    "month": int(month),
                    "error": "%s: %s" % (type(exc).__name__, exc),
                }
            )

    rows.sort(key=lambda row: (row["year"], row["month"]))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(
        buffer,
        fieldnames=["year", "month", "precip_mm", "n_pixels", "source"],
        lineterminator="\n",
    )
    writer.writeheader()
    writer.writerows(rows)
    write_atomic(out_csv, buffer.getvalue().encode("utf-8"))
    return {"rows": rows, "errors": errors, "to_download": to_download}


def run_chirps(
    cfg: Any,
    grid: GridSpec,
    window: Sequence[Any],
    paths: PlotPaths,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Non-fatal CHIRPS source adapter."""
    try:
        if not bool(cfg.chirps_enabled):
            return {
                "status": "skipped",
                "error": None,
                "n_items": 0,
                "dir": None,
                "details": {"reason": "chirps_enabled is false"},
            }
        if paths.chirps_csv.is_file() and not overwrite:
            return {
                "status": "ok",
                "error": None,
                "n_items": 0,
                "dir": str(paths.rainfall_dir),
                "details": {"reused": True, "csv": str(paths.chirps_csv)},
            }
        start, end = window
        bbox = [
            float(v) for v in (
                grid.bounds[0], grid.bounds[1], grid.bounds[2], grid.bounds[3]
            )
        ]
        from rasterio.warp import transform_bounds

        bbox = list(
            transform_bounds(
                grid.crs,
                "EPSG:4326",
                bbox[0],
                bbox[1],
                bbox[2],
                bbox[3],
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
        status = "failed" if (result["errors"] or not result["rows"]) else "ok"
        error = None
        if result["errors"]:
            error = "%d month(s) failed; first: %s" % (
                len(result["errors"]),
                result["errors"][0]["error"],
            )
        elif not result["rows"]:
            error = "No CHIRPS month was read successfully."
        return {
            "status": status,
            "error": error,
            "n_items": len(result["rows"]),
            "dir": str(paths.rainfall_dir),
            "details": {
                "csv": str(paths.chirps_csv),
                "errors": result["errors"],
                "files_to_download": result["to_download"],
                "local_dir": cfg.chirps_local_dir,
            },
        }
    except Exception as exc:
        return {
            "status": "failed",
            "error": "%s: %s" % (type(exc).__name__, exc),
            "n_items": 0,
            "dir": None,
            "details": {},
        }
