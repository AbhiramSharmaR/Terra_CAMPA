"""Phase 2 time series, seasonal composites and annual summaries."""

from __future__ import annotations

import csv
import io
import math
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from .baseline import scene_date, scenes_in_season
from .cache import PlotPaths, read_json, write_atomic, write_raster_atomic
from .indices import S2_BANDS, bsi, ndbi, ndvi, read_s1_scene, read_s2_scene, s1_to_db
from .regions import load_grid
from .schemas import ANNUAL_SUMMARY_COLUMNS, S1_SERIES_COLUMNS, SERIES_COLUMNS
from .seasons import audit_seasons, baseline_seasons

S2_COLUMNS = SERIES_COLUMNS
CSV_DIGITS = 6
COMPOSITE_BLOCK_ROWS = 64


class TimeseriesError(RuntimeError):
    """User-facing time-series construction error."""


def _fmt(value: Any, digits: int = CSV_DIGITS) -> str:
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number):
        return ""
    return ("%." + str(int(digits)) + "f") % number


def _write_csv(path: str | Path, fieldnames: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(fieldnames), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({name: row.get(name, "") for name in fieldnames})
    write_atomic(path, buffer.getvalue().encode("utf-8"))


def _region_values(
    ndvi_values: np.ndarray,
    bsi_values: np.ndarray,
    ndbi_values: np.ndarray,
    region_mask: np.ndarray,
    min_valid: int,
) -> dict[str, Any]:
    n_region = int(np.count_nonzero(region_mask))
    valid = region_mask & np.isfinite(ndvi_values)
    n_valid = int(np.count_nonzero(valid))
    result: dict[str, Any] = {
        "n_valid_pixels": n_valid,
        "n_region_pixels": n_region,
        "valid_fraction": (float(n_valid) / float(n_region)) if n_region else 0.0,
        "ndvi_mean": None,
        "ndvi_p10": None,
        "ndvi_p50": None,
        "ndvi_p90": None,
        "bsi_mean": None,
        "ndbi_mean": None,
    }
    if n_valid < int(min_valid) or n_valid == 0:
        return result
    ndvi_valid = ndvi_values[valid]
    p10, p50, p90 = np.percentile(ndvi_valid, [10.0, 50.0, 90.0])
    result.update(
        {
            "ndvi_mean": float(np.mean(ndvi_valid)),
            "ndvi_p10": float(p10),
            "ndvi_p50": float(p50),
            "ndvi_p90": float(p90),
            "bsi_mean": float(np.nanmean(bsi_values[valid])),
            "ndbi_mean": float(np.nanmean(ndbi_values[valid])),
        }
    )
    return result


def _scene_indices(path: Path, region_masks: Mapping[str, np.ndarray], cfg: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    scene = read_s2_scene(path)
    valid = scene["valid"]
    ndvi_values = ndvi(scene["B08"], scene["B04"])
    bsi_values = bsi(scene["B11"], scene["B04"], scene["B08"], scene["B02"])
    ndbi_values = ndbi(scene["B11"], scene["B08"])
    ndvi_values[~valid] = np.nan
    bsi_values[~valid] = np.nan
    ndbi_values[~valid] = np.nan
    return ndvi_values, bsi_values, ndbi_values


def _row_with_stats(
    columns: Sequence[str],
    base: Mapping[str, Any],
    stats: Mapping[str, Any],
) -> dict[str, Any]:
    row = dict(base)
    for key in (
        "ndvi_mean",
        "ndvi_p10",
        "ndvi_p50",
        "ndvi_p90",
        "bsi_mean",
        "ndbi_mean",
        "valid_fraction",
        "n_valid_pixels",
        "n_region_pixels",
    ):
        if key in columns:
            row[key] = stats.get(key)
    return row


def build_s2_series(
    paths: PlotPaths,
    cfg: Any,
    *,
    plot_mask: np.ndarray,
    control_mask: np.ndarray,
    plot_id: str | None = None,
) -> list[dict[str, Any]]:
    """Build per-scene plot/control Sentinel-2 series rows (no file writing)."""
    if not paths.s2_index.is_file():
        raise TimeseriesError("s2/index.json is missing from %s" % paths.s2_dir)
    index = read_json(paths.s2_index)
    scenes = list(index.get("scenes") or [])
    regions = {"plot": plot_mask, "control": control_mask}
    plot_id = plot_id or paths.plot_id
    rows: list[dict[str, Any]] = []
    for scene in scenes:
        if scene.get("skipped") or not scene.get("file"):
            continue
        path = paths.s2_dir / str(scene["file"])
        ndvi_values, bsi_values, ndbi_values = _scene_indices(path, regions, cfg)
        for region_name in ("plot", "control"):
            stats = _region_values(
                ndvi_values,
                bsi_values,
                ndbi_values,
                regions[region_name],
                int(cfg.series_min_valid_pixels),
            )
            row = {
                "plot_id": plot_id,
                "scene_id": scene.get("scene_id"),
                "datetime_utc": scene.get("datetime_utc"),
                "date": scene_date(scene.get("datetime_utc")),
                "platform": scene.get("platform"),
                "mgrs_tile": scene.get("mgrs_tile"),
                "region": region_name,
            }
            row = _row_with_stats(S2_COLUMNS, row, stats)
            rows.append(row)
    rows.sort(key=lambda row: (str(row["datetime_utc"]), str(row["scene_id"]), str(row["region"])))
    return rows


def format_s2_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    formatted = []
    for row in rows:
        item = dict(row)
        for key in (
            "ndvi_mean",
            "ndvi_p10",
            "ndvi_p50",
            "ndvi_p90",
            "bsi_mean",
            "ndbi_mean",
            "valid_fraction",
        ):
            item[key] = _fmt(row.get(key))
        item["n_valid_pixels"] = str(int(row.get("n_valid_pixels") or 0))
        item["n_region_pixels"] = str(int(row.get("n_region_pixels") or 0))
        formatted.append(item)
    return formatted


def write_s2_series(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> None:
    _write_csv(path, S2_COLUMNS, format_s2_rows(rows))


def _s1_region_stats(
    vh_linear: np.ndarray,
    vv_linear: np.ndarray,
    region_mask: np.ndarray,
    min_valid: int,
) -> dict[str, Any]:
    n_region = int(np.count_nonzero(region_mask))
    valid = region_mask & np.isfinite(vh_linear) & np.isfinite(vv_linear)
    valid &= (vh_linear > -9000.0) & (vv_linear > -9000.0)
    n_valid = int(np.count_nonzero(valid))
    result: dict[str, Any] = {
        "n_valid_pixels": n_valid,
        "n_region_pixels": n_region,
        "valid_fraction": (float(n_valid) / float(n_region)) if n_region else 0.0,
        "vh_mean_db": None,
        "vh_p50_db": None,
        "vv_mean_db": None,
        "vv_p50_db": None,
        "vhvv_mean_db": None,
    }
    if n_valid < int(min_valid) or n_valid == 0:
        return result
    vh_mean = float(np.mean(vh_linear[valid]))
    vv_mean = float(np.mean(vv_linear[valid]))
    vh_p50 = float(np.median(vh_linear[valid]))
    vv_p50 = float(np.median(vv_linear[valid]))
    vh_mean_db = float(s1_to_db(np.asarray(vh_mean)))
    vv_mean_db = float(s1_to_db(np.asarray(vv_mean)))
    result.update(
        {
            "vh_mean_db": vh_mean_db,
            "vh_p50_db": float(s1_to_db(np.asarray(vh_p50))),
            "vv_mean_db": vv_mean_db,
            "vv_p50_db": float(s1_to_db(np.asarray(vv_p50))),
            "vhvv_mean_db": (
                vh_mean_db - vv_mean_db
                if math.isfinite(vh_mean_db) and math.isfinite(vv_mean_db)
                else None
            ),
        }
    )
    return result


def build_s1_series(
    paths: PlotPaths,
    cfg: Any,
    *,
    plot_mask: np.ndarray,
    control_mask: np.ndarray,
    plot_id: str | None = None,
) -> list[dict[str, Any]]:
    if not paths.s1_index.is_file():
        raise TimeseriesError("s1/index.json is missing from %s" % paths.s1_dir)
    index = read_json(paths.s1_index)
    scenes = list(index.get("scenes") or [])
    plot_id = plot_id or paths.plot_id
    rows: list[dict[str, Any]] = []
    for scene in scenes:
        if not scene.get("file"):
            continue
        path = paths.s1_dir / str(scene["file"])
        scene_data = read_s1_scene(path)
        vh_linear = np.asarray(scene_data["vh"], dtype=np.float64)
        vv_linear = np.asarray(scene_data["vv"], dtype=np.float64)
        for region_name, region_mask in (("plot", plot_mask), ("control", control_mask)):
            stats = _s1_region_stats(
                vh_linear, vv_linear, region_mask, int(cfg.series_min_valid_pixels)
            )
            row = {
                "plot_id": plot_id,
                "scene_id": scene.get("scene_id"),
                "datetime_utc": scene.get("datetime_utc"),
                "date": scene_date(scene.get("datetime_utc")),
                "platform": scene.get("platform"),
                "orbit_state": scene.get("sat:orbit_state"),
                "relative_orbit": scene.get("sat:relative_orbit"),
                "region": region_name,
            }
            for key, value in stats.items():
                row[key] = value
            rows.append(row)
    rows.sort(key=lambda row: (str(row["datetime_utc"]), str(row["scene_id"]), str(row["region"])))
    return rows


def write_s1_series(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> None:
    formatted = []
    for row in rows:
        item = dict(row)
        for key in (
            "vh_mean_db",
            "vh_p50_db",
            "vv_mean_db",
            "vv_p50_db",
            "vhvv_mean_db",
            "valid_fraction",
        ):
            item[key] = _fmt(row.get(key))
        item["n_valid_pixels"] = str(int(row.get("n_valid_pixels") or 0))
        item["n_region_pixels"] = str(int(row.get("n_region_pixels") or 0))
        formatted.append(item)
    _write_csv(path, S1_SERIES_COLUMNS, formatted)


def median_composite_indices(
    band_stack: np.ndarray,
    valid_stack: np.ndarray,
    *,
    block_rows: int = COMPOSITE_BLOCK_ROWS,
) -> dict[str, np.ndarray]:
    """Compute median-reflectance composites and indices in row blocks.

    ``band_stack`` has shape ``(n_scenes, 6, height, width)`` in S2_BANDS order
    and ``valid_stack`` has shape ``(n_scenes, height, width)``.
    """
    band_stack = np.asarray(band_stack)
    valid_stack = np.asarray(valid_stack, dtype=bool)
    n_scenes, n_bands, height, width = band_stack.shape
    ndvi_out = np.full((height, width), np.nan, dtype=np.float32)
    bsi_out = np.full((height, width), np.nan, dtype=np.float32)
    ndbi_out = np.full((height, width), np.nan, dtype=np.float32)
    nobs_out = np.zeros((height, width), dtype=np.float32)
    block_rows = max(1, min(int(block_rows), height))
    import warnings

    for row0 in range(0, height, block_rows):
        row1 = min(height, row0 + block_rows)
        block = band_stack[:, :, row0:row1, :].astype(np.float64, copy=True)
        valid_block = valid_stack[:, row0:row1, :]
        if n_scenes:
            block = np.where(valid_block[:, None, :, :], block, np.nan)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", category=RuntimeWarning)
                median = np.nanmedian(block, axis=0)
            nobs = np.sum(valid_block, axis=0)
        else:
            median = np.full((n_bands, row1 - row0, width), np.nan)
            nobs = np.zeros((row1 - row0, width), dtype=np.int32)
        ndvi_values = ndvi(median[3], median[2])
        bsi_values = bsi(median[4], median[2], median[3], median[0])
        ndbi_values = ndbi(median[4], median[3])
        empty = nobs == 0
        ndvi_values[empty] = np.nan
        bsi_values[empty] = np.nan
        ndbi_values[empty] = np.nan
        ndvi_out[row0:row1] = ndvi_values
        bsi_out[row0:row1] = bsi_values
        ndbi_out[row0:row1] = ndbi_values
        nobs_out[row0:row1] = nobs
    return {"ndvi": ndvi_out, "bsi": bsi_out, "ndbi": ndbi_out, "n_obs": nobs_out}


def composite_from_scene_paths(
    scene_paths: Sequence[Path],
    grid: Any,
    *,
    block_rows: int = COMPOSITE_BLOCK_ROWS,
) -> dict[str, np.ndarray]:
    from rasterio.windows import Window

    height, width = grid.height, grid.width
    ndvi_out = np.full((height, width), np.nan, dtype=np.float32)
    bsi_out = np.full((height, width), np.nan, dtype=np.float32)
    ndbi_out = np.full((height, width), np.nan, dtype=np.float32)
    nobs_out = np.zeros((height, width), dtype=np.float32)
    step = max(1, min(int(block_rows), height))
    for row0 in range(0, height, step):
        block_height = min(step, height - row0)
        window = Window(0, row0, width, block_height)
        band_stack = np.empty(
            (len(scene_paths), len(S2_BANDS), block_height, width), dtype=np.float32
        )
        valid_stack = np.empty(
            (len(scene_paths), block_height, width), dtype=bool
        )
        for scene_index, path in enumerate(scene_paths):
            scene = read_s2_scene(path, window=window)
            for band_index, band in enumerate(S2_BANDS):
                band_stack[scene_index, band_index] = scene[band]
            valid_stack[scene_index] = scene["valid"]
        composite = median_composite_indices(
            band_stack, valid_stack, block_rows=block_height
        )
        ndvi_out[row0 : row0 + block_height] = composite["ndvi"]
        bsi_out[row0 : row0 + block_height] = composite["bsi"]
        ndbi_out[row0 : row0 + block_height] = composite["ndbi"]
        nobs_out[row0 : row0 + block_height] = composite["n_obs"]
    return {"ndvi": ndvi_out, "bsi": bsi_out, "ndbi": ndbi_out, "n_obs": nobs_out}


def combined_seasons(plot_input: Any, cfg: Any) -> list[dict[str, Any]]:
    """Return baseline then audit seasons, each tagged with ``is_baseline``."""
    baseline = []
    for season in baseline_seasons(
        plot_input.plantation_start_date, int(cfg.baseline_years), cfg.seasonal_window
    ):
        item = dict(season)
        item.update(
            {
                "is_baseline": True,
                "complete": True,
                "phase_mode": None,
                "years_since_planting": None,
            }
        )
        baseline.append(item)
    audit = []
    for season in audit_seasons(
        plot_input.plantation_start_date,
        plot_input.audit_end_date,
        cfg.seasonal_window,
        float(cfg.canopy_closure_year),
    ):
        item = dict(season)
        item["is_baseline"] = False
        audit.append(item)
    return baseline + audit


def build_composites(
    paths: PlotPaths,
    cfg: Any,
    plot_input: Any,
    *,
    out_dir: str | Path,
    block_rows: int = COMPOSITE_BLOCK_ROWS,
) -> list[dict[str, Any]]:
    grid = load_grid(paths)
    index = read_json(paths.s2_index) if paths.s2_index.is_file() else {"scenes": []}
    scenes = list(index.get("scenes") or [])
    composite_dir = Path(out_dir) / "composites"
    results: list[dict[str, Any]] = []
    seen_years: set[int] = set()
    for season in combined_seasons(plot_input, cfg):
        year = int(season["year"])
        selected = scenes_in_season(scenes, season["start"], season["end"])
        item = dict(season)
        item["n_scenes"] = len(selected)
        item["file"] = None
        item["reason"] = None
        if not selected:
            item["reason"] = "no_scenes"
            results.append(item)
            continue
        if year in seen_years:
            item["reason"] = "duplicate_season_year"
            results.append(item)
            continue
        seen_years.add(year)
        scene_paths = [paths.s2_dir / str(scene["file"]) for scene in selected if scene.get("file")]
        composite = composite_from_scene_paths(
            scene_paths, grid, block_rows=block_rows
        )
        target = composite_dir / ("season_%d.tif" % year)
        write_raster_atomic(
            target,
            np.stack(
                [
                    composite["ndvi"],
                    composite["bsi"],
                    composite["ndbi"],
                    composite["n_obs"],
                ],
                axis=0,
            ),
            grid,
            dtype="float32",
            nodata=float("nan"),
            descriptions=("ndvi", "bsi", "ndbi", "n_obs"),
            predictor=3,
        )
        item["file"] = str(target)
        results.append(item)
    return results


def read_rainfall(paths: PlotPaths) -> dict[tuple[int, int], float]:
    if not paths.chirps_csv.is_file():
        return {}
    table: dict[tuple[int, int], float] = {}
    with paths.chirps_csv.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                year = int(row["year"])
                month = int(row["month"])
                value = float(row["precip_mm"])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(value):
                table[(year, month)] = value
    return table


def _months_between(start: str, end: str) -> list[tuple[int, int]]:
    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    months = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        months.append((year, month))
        month += 1
        if month > 12:
            month = 1
            year += 1
    return months


def _sum_months(table: Mapping[tuple[int, int], float], months: Sequence[tuple[int, int]]) -> float | None:
    total = 0.0
    for key in months:
        if key not in table:
            return None
        total += float(table[key])
    return total


def _climatology_mean(
    table: Mapping[tuple[int, int], float],
    month_numbers: Sequence[int],
    start_year: int,
    end_year: int,
) -> float | None:
    annual_sums = []
    for year in range(int(start_year), int(end_year) + 1):
        months = [(year, int(month)) for month in month_numbers]
        value = _sum_months(table, months)
        if value is None:
            return None
        annual_sums.append(value)
    if not annual_sums:
        return None
    return float(np.mean(annual_sums))


def rainfall_for_season(
    table: Mapping[tuple[int, int], float],
    cfg: Any,
    season: Mapping[str, Any],
) -> dict[str, Any]:
    window_months = _months_between(season["start"], season["end"])
    month_numbers = sorted({month for _, month in window_months})
    window_mm = _sum_months(table, window_months)
    climatology = _climatology_mean(
        table,
        month_numbers,
        int(cfg.chirps_climatology_start_year),
        int(cfg.chirps_climatology_end_year),
    )
    window_anom = None
    if window_mm is not None and climatology is not None and climatology >= 1.0:
        window_anom = 100.0 * (window_mm - climatology) / climatology

    previous_year = int(str(season["start"])[:4]) - 1
    monsoon_months = [int(month) for month in cfg.monsoon_months]
    previous_months = [(previous_year, month) for month in monsoon_months]
    previous_mm = _sum_months(table, previous_months)
    previous_climatology = _climatology_mean(
        table,
        monsoon_months,
        int(cfg.chirps_climatology_start_year),
        int(cfg.chirps_climatology_end_year),
    )
    previous_anom = None
    if (
        previous_mm is not None
        and previous_climatology is not None
        and previous_climatology >= 1.0
    ):
        previous_anom = 100.0 * (previous_mm - previous_climatology) / previous_climatology
    return {
        "window_mm": window_mm,
        "window_anom_pct": window_anom,
        "prev_monsoon_mm": previous_mm,
        "prev_monsoon_anom_pct": previous_anom,
    }


def _read_composite(path: Path) -> dict[str, np.ndarray]:
    import rasterio

    with rasterio.open(path) as source:
        ndvi_values = source.read(1)
        bsi_values = source.read(2)
        ndbi_values = source.read(3)
        n_obs = source.read(4)
    return {
        "ndvi": ndvi_values,
        "bsi": bsi_values,
        "ndbi": ndbi_values,
        "n_obs": n_obs,
    }


def _composite_stats(
    composite: Mapping[str, np.ndarray],
    region_mask: np.ndarray,
) -> dict[str, Any]:
    n_region = int(np.count_nonzero(region_mask))
    ndvi_values = np.asarray(composite["ndvi"], dtype=np.float64)
    valid = region_mask & np.isfinite(ndvi_values) & (composite["n_obs"] > 0)
    n_valid = int(np.count_nonzero(valid))
    result: dict[str, Any] = {
        "ndvi_mean": None,
        "ndvi_p10": None,
        "ndvi_p50": None,
        "ndvi_p90": None,
        "bsi_mean": None,
        "ndbi_mean": None,
        "median_nobs": None,
        "n_valid_pixels": n_valid,
        "n_region_pixels": n_region,
    }
    if n_valid == 0:
        return result
    values = ndvi_values[valid]
    p10, p50, p90 = np.percentile(values, [10.0, 50.0, 90.0])
    result.update(
        {
            "ndvi_mean": float(np.mean(values)),
            "ndvi_p10": float(p10),
            "ndvi_p50": float(p50),
            "ndvi_p90": float(p90),
            "bsi_mean": float(np.nanmean(np.asarray(composite["bsi"])[valid])),
            "ndbi_mean": float(np.nanmean(np.asarray(composite["ndbi"])[valid])),
            "median_nobs": float(np.median(np.asarray(composite["n_obs"])[valid])),
        }
    )
    return result


def build_annual_summary(
    paths: PlotPaths,
    cfg: Any,
    seasons: Sequence[Mapping[str, Any]],
    *,
    plot_mask: np.ndarray,
    control_mask: np.ndarray,
    out_dir: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (audit-result season dicts, formatted CSV rows)."""
    rainfall = read_rainfall(paths)
    audit_seasons_list: list[dict[str, Any]] = []
    csv_rows: list[dict[str, Any]] = []
    composite_dir = Path(out_dir) / "composites"
    for season in seasons:
        rain = rainfall_for_season(rainfall, cfg, season)
        composite = None
        file_name = season.get("file")
        if file_name:
            path = Path(file_name)
            if path.is_file():
                composite = _read_composite(path)
        region_stats: dict[str, dict[str, Any]] = {}
        for region_name, region_mask in (("plot", plot_mask), ("control", control_mask)):
            stats = (
                _composite_stats(composite, region_mask)
                if composite is not None
                else {
                    "ndvi_mean": None,
                    "ndvi_p10": None,
                    "ndvi_p50": None,
                    "ndvi_p90": None,
                    "bsi_mean": None,
                    "ndbi_mean": None,
                    "median_nobs": None,
                    "n_valid_pixels": 0,
                    "n_region_pixels": int(np.count_nonzero(region_mask)),
                }
            )
            region_stats[region_name] = stats
            csv_rows.append(
                {
                    "plot_id": paths.plot_id,
                    "season_year": int(season["year"]),
                    "season_start": season["start"],
                    "season_end": season["end"],
                    "is_baseline": "true" if season.get("is_baseline") else "false",
                    "complete": "true" if season.get("complete") else "false",
                    "phase_mode": season.get("phase_mode") or "",
                    "years_since_planting": season.get("years_since_planting"),
                    "region": region_name,
                    "ndvi_mean": stats["ndvi_mean"],
                    "ndvi_p10": stats["ndvi_p10"],
                    "ndvi_p50": stats["ndvi_p50"],
                    "ndvi_p90": stats["ndvi_p90"],
                    "bsi_mean": stats["bsi_mean"],
                    "ndbi_mean": stats["ndbi_mean"],
                    "n_scenes_used": int(season.get("n_scenes") or 0),
                    "median_nobs": stats["median_nobs"],
                    "n_valid_pixels": stats["n_valid_pixels"],
                    "n_region_pixels": stats["n_region_pixels"],
                    "rain_window_mm": rain["window_mm"],
                    "rain_window_anom_pct": rain["window_anom_pct"],
                    "rain_prev_monsoon_mm": rain["prev_monsoon_mm"],
                    "rain_prev_monsoon_anom_pct": rain["prev_monsoon_anom_pct"],
                }
            )
        audit_seasons_list.append(
            {
                "year": int(season["year"]),
                "is_baseline": bool(season.get("is_baseline")),
                "complete": bool(season.get("complete")),
                "phase_mode": season.get("phase_mode"),
                "years_since_planting": season.get("years_since_planting"),
                "plot": {
                    key: region_stats["plot"][key]
                    for key in (
                        "ndvi_mean",
                        "ndvi_p10",
                        "ndvi_p50",
                        "ndvi_p90",
                        "bsi_mean",
                        "ndbi_mean",
                    )
                },
                "control": {
                    key: region_stats["control"][key]
                    for key in (
                        "ndvi_mean",
                        "ndvi_p10",
                        "ndvi_p50",
                        "ndvi_p90",
                        "bsi_mean",
                        "ndbi_mean",
                    )
                },
                "rain": rain,
            }
        )
    csv_rows.sort(key=lambda row: (str(row["season_start"]), str(row["region"])))
    return audit_seasons_list, csv_rows


def write_annual_summary(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> None:
    formatted = []
    for row in rows:
        item = dict(row)
        for key in (
            "years_since_planting",
            "ndvi_mean",
            "ndvi_p10",
            "ndvi_p50",
            "ndvi_p90",
            "bsi_mean",
            "ndbi_mean",
            "median_nobs",
            "rain_window_mm",
            "rain_window_anom_pct",
            "rain_prev_monsoon_mm",
            "rain_prev_monsoon_anom_pct",
        ):
            item[key] = _fmt(row.get(key))
        for key in ("n_scenes_used", "n_valid_pixels", "n_region_pixels", "season_year"):
            item[key] = str(int(row.get(key) or 0))
        formatted.append(item)
    _write_csv(path, ANNUAL_SUMMARY_COLUMNS, formatted)
