"""Phase 4 pixel-level change detection and encroachment polygons.

The detector is intentionally simple, transparent and descriptive:

* a per-pixel baseline is the median NDVI/BSI/NDBI over the baseline seasons,
  requiring ``change_min_baseline_obs`` valid observations;
* each post-planting composite is expressed as a deviation from that baseline;
* the deviation is control-adjusted by subtracting the median selected-control
  deviation and dividing by ``max(1.4826 * MAD, change_sigma_floor)``;
* three mutually exclusive classes are assigned, in order: built-up-like,
  bare-or-cleared, vegetation-loss-other;
* a class must persist for ``change_min_consecutive`` seasons; a recovery run
  of ``change_recovery_consecutive`` clear seasons ends persistence;
* small 8-connected patches are removed with ``change_min_patch_px``;
* the cleaned map is polygonised, reported only inside the plot mask, and
  annotated with Hansen loss and optional Sentinel-1 VV support.

Every threshold is an uncalibrated starting value.  The output is evidence for
field triage, not a legal verdict.
"""

from __future__ import annotations

import math
from collections import deque
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .cache import PlotPaths, read_json, write_json_atomic, write_raster_atomic
from .control import CONTROL_CODES
from .indices import read_s1_scene, s1_to_db
from .placement import translation_placements
from .regions import load_grid, reproject_geometry_to_wgs84
from .seasons import audit_seasons, baseline_seasons
from .stats import robust_summary
from .timeseries import _read_composite

CHANGE_CLASSES = (
    "none",
    "built_up_like",
    "bare_or_cleared",
    "vegetation_loss_other",
)
CHANGE_CLASS_CODES = {
    name: index for index, name in enumerate(CHANGE_CLASSES)
}
CHANGE_NOT_EVALUATED = 255
CHANGE_SUMMARY_FILE = "changes/changes_summary.json"
CHANGE_GEOJSON_FILE = "changes/changes.geojson"
CHANGE_PSEUDO_SEED_OFFSET = 40004
CALIBRATION_MIN_USED = 10


class ChangeError(RuntimeError):
    """User-facing Phase 4 change-detection error."""


def _pixel_area_ha(cfg: Any) -> float:
    return (float(getattr(cfg, "resolution_m", 10.0)) ** 2) / 10000.0


def _date_code(iso_date: str) -> int:
    parsed = date.fromisoformat(str(iso_date)[:10])
    return int(parsed.strftime("%Y%m%d"))


def _finite_mean(values: np.ndarray) -> float | None:
    array = np.asarray(values, dtype=np.float64)
    array = array[np.isfinite(array)]
    if array.size == 0:
        return None
    return float(np.mean(array))


def _robust_location_scale(values: np.ndarray, floor: float) -> tuple[float, float]:
    array = np.asarray(values, dtype=np.float64)
    array = array[np.isfinite(array)]
    if array.size == 0:
        return (0.0, float(floor))
    center = float(np.median(array))
    mad = float(np.median(np.abs(array - center)))
    scale = max(1.4826 * mad, float(floor))
    return (center, scale)


def compute_change_baseline(
    paths: Any,
    cfg: Any,
    plot: Any,
    *,
    block_rows: int = 64,
) -> dict[str, np.ndarray]:
    """Recompute baseline NDVI/BSI/NDBI with ``change_min_baseline_obs``.

    Phase 2's cached baseline raster has no NDBI band and uses a different
    minimum-observation rule, so Phase 4 deliberately recomputes it from the
    same cached scenes.  Processing remains row-blocked.
    """
    from types import SimpleNamespace

    from .baseline import compute_baseline_features, scenes_in_season
    from .regions import load_grid as _load_grid

    grid = _load_grid(paths)
    seasons = baseline_seasons(
        plot.plantation_start_date,
        int(cfg.baseline_years),
        cfg.seasonal_window,
    )
    index = read_json(paths.s2_index) if paths.s2_index.is_file() else {"scenes": []}
    scenes = list(index.get("scenes") or [])
    selected = []
    seen: set[str] = set()
    for season in seasons:
        for scene in scenes_in_season(scenes, season["start"], season["end"]):
            scene_id = str(scene.get("scene_id", ""))
            if scene_id in seen or not scene.get("file"):
                continue
            seen.add(scene_id)
            selected.append(scene)
    scene_paths = [paths.s2_dir / str(scene["file"]) for scene in selected]
    proxy = SimpleNamespace(baseline_min_obs=int(cfg.change_min_baseline_obs))
    features = compute_baseline_features(
        scene_paths, grid, proxy, block_rows=block_rows
    )
    return {
        "ndvi": np.asarray(features["ndvi"], dtype=np.float64),
        "bsi": np.asarray(features["bsi"], dtype=np.float64),
        "ndbi": np.asarray(features["ndbi"], dtype=np.float64),
        "n_obs": np.asarray(features["n_obs"], dtype=np.int64),
        "n_scenes": np.asarray(len(scene_paths), dtype=np.int64),
    }


def read_change_composites(
    analysis_dir: str | Path,
    plot: Any,
    cfg: Any,
) -> list[dict[str, Any]]:
    """Read every complete post-planting composite, in season order."""
    folder = Path(analysis_dir)
    output: list[dict[str, Any]] = []
    for season in audit_seasons(
        plot.plantation_start_date,
        plot.audit_end_date,
        cfg.seasonal_window,
        float(cfg.canopy_closure_year),
    ):
        if not season.get("complete"):
            continue
        year = int(season["year"])
        path = folder / "composites" / ("season_%d.tif" % year)
        if not path.is_file():
            continue
        data = _read_composite(path)
        output.append(
            {
                "year": year,
                "date": str(season["start"]),
                "start": str(season["start"]),
                "end": str(season["end"]),
                "ndvi": np.asarray(data["ndvi"], dtype=np.float64),
                "bsi": np.asarray(data["bsi"], dtype=np.float64),
                "ndbi": np.asarray(data["ndbi"], dtype=np.float64),
                "n_obs": np.asarray(data["n_obs"], dtype=np.float64),
            }
        )
    return output


def detect_change_seasons(
    baseline_ndvi: np.ndarray,
    baseline_bsi: np.ndarray,
    baseline_ndbi: np.ndarray,
    baseline_n_obs: np.ndarray,
    composites: Sequence[Mapping[str, Any]],
    codes: np.ndarray,
    cfg: Any,
) -> dict[str, Any]:
    """Classify every season for the plot/selected/candidate pool.

    Returns per-season class maps (0 none, 1 built-up-like, 2 bare-or-cleared,
    3 vegetation-loss-other, 255 not evaluated) plus the control-adjusted
    deviation arrays used by calibration.
    """
    codes = np.asarray(codes)
    shape = codes.shape
    ndvi0 = np.asarray(baseline_ndvi, dtype=np.float64)
    bsi0 = np.asarray(baseline_bsi, dtype=np.float64)
    ndbi0 = np.asarray(baseline_ndbi, dtype=np.float64)
    nobs0 = np.asarray(baseline_n_obs)
    baseline_valid = (
        np.isfinite(ndvi0)
        & np.isfinite(bsi0)
        & np.isfinite(ndbi0)
        & (nobs0 >= int(cfg.change_min_baseline_obs))
    )
    pool_mask = (
        (codes == CONTROL_CODES["plot"])
        | (codes == CONTROL_CODES["selected"])
        | (codes == CONTROL_CODES["candidate"])
    ) & baseline_valid
    control_mask = (codes == CONTROL_CODES["selected"]) & baseline_valid

    class_maps: list[np.ndarray] = []
    deviations: list[dict[str, np.ndarray]] = []
    season_rows: list[dict[str, Any]] = []
    for composite in composites:
        ndvi = np.asarray(composite["ndvi"], dtype=np.float64)
        bsi = np.asarray(composite["bsi"], dtype=np.float64)
        ndbi = np.asarray(composite["ndbi"], dtype=np.float64)
        n_obs = np.asarray(composite["n_obs"], dtype=np.float64)
        valid = pool_mask & np.isfinite(ndvi) & np.isfinite(bsi) & np.isfinite(ndbi) & (n_obs >= 1)
        control_valid = control_mask & valid

        dev_ndvi = np.where(valid, ndvi - ndvi0, np.nan)
        dev_bsi = np.where(valid, bsi - bsi0, np.nan)
        dev_ndbi = np.where(valid, ndbi - ndbi0, np.nan)
        center_ndvi, scale_ndvi = _robust_location_scale(
            dev_ndvi[control_valid], float(cfg.change_sigma_floor)
        )
        center_bsi, _ = _robust_location_scale(
            dev_bsi[control_valid], float(cfg.change_sigma_floor)
        )
        center_ndbi, _ = _robust_location_scale(
            dev_ndbi[control_valid], float(cfg.change_sigma_floor)
        )
        adj_ndvi = dev_ndvi - center_ndvi
        adj_bsi = dev_bsi - center_bsi
        adj_ndbi = dev_ndbi - center_ndbi
        z_ndvi = adj_ndvi / max(scale_ndvi, 1e-12)

        loss_gate = valid & (z_ndvi <= -float(cfg.change_z_min))
        built = (
            loss_gate
            & (adj_ndvi <= -float(cfg.change_builtup_ndvi_drop))
            & (adj_ndbi >= float(cfg.change_ndbi_rise))
        )
        bare = (
            loss_gate
            & ~built
            & (adj_ndvi <= -float(cfg.change_ndvi_drop))
            & (adj_bsi >= float(cfg.change_bsi_rise))
        )
        other = (
            loss_gate
            & ~built
            & ~bare
            & (adj_ndvi <= -float(cfg.change_ndvi_drop))
        )
        class_map = np.full(shape, CHANGE_NOT_EVALUATED, dtype=np.uint8)
        class_map[valid] = 0
        class_map[built] = CHANGE_CLASS_CODES["built_up_like"]
        class_map[bare] = CHANGE_CLASS_CODES["bare_or_cleared"]
        class_map[other] = CHANGE_CLASS_CODES["vegetation_loss_other"]
        class_maps.append(class_map)
        deviations.append(
            {
                "ndvi": adj_ndvi,
                "bsi": adj_bsi,
                "ndbi": adj_ndbi,
                "z_ndvi": z_ndvi,
            }
        )
        season_rows.append(
            {
                "year": int(composite["year"]),
                "date": str(composite.get("date") or composite.get("start")),
                "n_evaluated_pixels": int(np.count_nonzero(valid)),
                "n_changed_pixels": int(np.count_nonzero(class_map > 0)),
                "changed_fraction": (
                    float(np.count_nonzero(class_map > 0))
                    / float(np.count_nonzero(valid))
                    if np.any(valid)
                    else 0.0
                ),
                "control_center_ndvi": float(center_ndvi),
                "control_scale_ndvi": float(scale_ndvi),
            }
        )
    return {
        "class_maps": class_maps,
        "deviations": deviations,
        "seasons": season_rows,
        "pool_mask": pool_mask,
        "baseline_valid": baseline_valid,
    }


def _persistence_arrays(
    season_classes: Sequence[np.ndarray],
    date_codes: Sequence[int],
    cfg: Any,
) -> dict[str, Any]:
    """Apply consecutive-persistence and recovery rules to stacked seasons."""
    if not season_classes:
        raise ChangeError("At least one change season is required.")
    shape = np.asarray(season_classes[0]).shape
    minimum = int(cfg.change_min_consecutive)
    recovery = int(cfg.change_recovery_consecutive)
    final_class = np.zeros(shape, dtype=np.uint8)
    first_date = np.zeros(shape, dtype=np.uint32)
    persists = np.zeros(shape, dtype=np.uint8)
    seasons_detected = np.zeros(shape, dtype=np.uint16)
    assigned = np.zeros(shape, dtype=bool)
    active = np.zeros(shape, dtype=bool)
    run_detected = np.zeros(shape, dtype=np.int16)
    run_clear = np.zeros(shape, dtype=np.int16)
    for index, class_map in enumerate(season_classes):
        values = np.asarray(class_map)
        detected = values > 0
        run_detected = np.where(detected, run_detected + 1, 0).astype(np.int16)
        run_clear = np.where(detected, 0, run_clear + 1).astype(np.int16)
        seasons_detected = np.where(
            detected, seasons_detected + 1, seasons_detected
        ).astype(np.uint16)
        newly_qualified = detected & (run_detected == minimum)
        final_class = np.where(newly_qualified, values, final_class).astype(np.uint8)
        first_date = np.where(
            newly_qualified & ~assigned,
            np.uint32(int(date_codes[index])),
            first_date,
        ).astype(np.uint32)
        assigned = assigned | newly_qualified
        active = active | newly_qualified
        recovered = active & (run_clear == recovery)
        active = active & ~recovered
    persists = active.astype(np.uint8)
    return {
        "class": final_class,
        "first_date": first_date,
        "persists": persists,
        "seasons_detected": seasons_detected,
    }


def detect_changes(
    baseline_ndvi: np.ndarray,
    baseline_bsi: np.ndarray,
    baseline_ndbi: np.ndarray,
    baseline_n_obs: np.ndarray,
    composites: Sequence[Mapping[str, Any]],
    codes: np.ndarray,
    cfg: Any,
    *,
    plot_mask: np.ndarray | None = None,
) -> dict[str, Any]:
    """Run per-season classification and summarise persistent change."""
    seasonal = detect_change_seasons(
        baseline_ndvi,
        baseline_bsi,
        baseline_ndbi,
        baseline_n_obs,
        composites,
        codes,
        cfg,
    )
    class_maps = seasonal["class_maps"]
    if not class_maps:
        empty = np.full(np.asarray(codes).shape, CHANGE_NOT_EVALUATED, dtype=np.uint8)
        return {
            **seasonal,
            "class": empty,
            "first_date": np.zeros_like(empty, dtype=np.uint32),
            "persists": np.full_like(empty, CHANGE_NOT_EVALUATED, dtype=np.uint8),
            "seasons_detected": np.zeros_like(empty, dtype=np.uint16),
            "report_mask": np.zeros_like(empty, dtype=bool),
        }
    date_codes = [
        _date_code(str(composite.get("date") or composite.get("start")))
        for composite in composites
    ]
    persistence = _persistence_arrays(class_maps, date_codes, cfg)
    mask = (
        np.asarray(plot_mask, dtype=bool)
        if plot_mask is not None
        else (np.asarray(codes) == CONTROL_CODES["plot"])
    )
    evaluated = mask & seasonal["baseline_valid"]
    final_class = np.full(mask.shape, CHANGE_NOT_EVALUATED, dtype=np.uint8)
    final_class[evaluated] = persistence["class"][evaluated]
    first_date = np.zeros(mask.shape, dtype=np.uint32)
    first_date[evaluated] = persistence["first_date"][evaluated]
    persists = np.full(mask.shape, CHANGE_NOT_EVALUATED, dtype=np.uint8)
    persists[evaluated] = persistence["persists"][evaluated]
    seasons_detected = np.zeros(mask.shape, dtype=np.uint16)
    seasons_detected[evaluated] = persistence["seasons_detected"][evaluated]
    return {
        **seasonal,
        "class": final_class,
        "first_date": first_date,
        "persists": persists,
        "seasons_detected": seasons_detected,
        "report_mask": evaluated,
    }


def label_components(mask: np.ndarray, connectivity: int = 8) -> tuple[np.ndarray, int]:
    """Label binary connected components without SciPy.

    ``connectivity`` may be 4 or 8.  Labels start at 1; background is 0.
    """
    if connectivity not in (4, 8):
        raise ValueError("connectivity must be 4 or 8.")
    array = np.asarray(mask, dtype=bool)
    labels = np.zeros(array.shape, dtype=np.int32)
    height, width = array.shape
    if connectivity == 8:
        neighbours = (
            (-1, -1),
            (-1, 0),
            (-1, 1),
            (0, -1),
            (0, 1),
            (1, -1),
            (1, 0),
            (1, 1),
        )
    else:
        neighbours = ((-1, 0), (0, -1), (0, 1), (1, 0))
    current = 0
    for start_row, start_col in np.argwhere(array):
        if labels[start_row, start_col] != 0:
            continue
        current += 1
        queue = deque([(int(start_row), int(start_col))])
        labels[start_row, start_col] = current
        while queue:
            row, col = queue.popleft()
            for row_offset, col_offset in neighbours:
                next_row = row + row_offset
                next_col = col + col_offset
                if (
                    0 <= next_row < height
                    and 0 <= next_col < width
                    and array[next_row, next_col]
                    and labels[next_row, next_col] == 0
                ):
                    labels[next_row, next_col] = current
                    queue.append((next_row, next_col))
    return labels, current


def clean_patches(class_map: np.ndarray, min_patch_px: int) -> np.ndarray:
    """Remove 8-connected same-class patches smaller than ``min_patch_px``."""
    values = np.asarray(class_map, dtype=np.uint8)
    output = np.zeros(values.shape, dtype=np.uint8)
    minimum = max(1, int(min_patch_px))
    for code in range(1, len(CHANGE_CLASSES)):
        mask = values == code
        if not np.any(mask):
            continue
        labels, count = label_components(mask, connectivity=8)
        if count == 0:
            continue
        sizes = np.bincount(labels.ravel(), minlength=count + 1)
        keep = np.zeros(count + 1, dtype=bool)
        keep[1:] = sizes[1:] >= minimum
        output[mask & keep[labels]] = code
    return output


def _geometry_mask(geometry: Any, grid: Any, mask: np.ndarray) -> np.ndarray:
    from rasterio.features import rasterize

    raster = rasterize(
        [(geometry, 1)],
        out_shape=mask.shape,
        transform=grid.affine,
        fill=0,
        all_touched=False,
        dtype="uint8",
    )
    return (raster > 0) & mask


def _polygonise(
    class_map: np.ndarray,
    first_date: np.ndarray,
    persists: np.ndarray,
    seasons_detected: np.ndarray,
    grid: Any,
    mask: np.ndarray,
    cfg: Any,
    plot_id: str,
    *,
    hansen: Mapping[str, np.ndarray] | None = None,
    planting_year: int | None = None,
    s1_drop: Mapping[int, np.ndarray] | None = None,
) -> list[dict[str, Any]]:
    from rasterio.features import shapes
    from shapely.geometry import mapping, shape

    features: list[dict[str, Any]] = []
    source = np.where(mask, class_map, 0).astype(np.uint8)
    pixel_area = _pixel_area_ha(cfg)
    treecover = (hansen or {}).get("treecover")
    lossyear = (hansen or {}).get("lossyear")
    for geometry, value in shapes(
        source, mask=source > 0, transform=grid.affine, connectivity=8
    ):
        code = int(value)
        if code <= 0 or code >= len(CHANGE_CLASSES):
            continue
        polygon = shape(geometry)
        if polygon.is_empty:
            continue
        inside = _geometry_mask(polygon, grid, mask)
        n_pixels = int(np.count_nonzero(inside))
        if n_pixels == 0:
            continue
        dates = first_date[inside]
        dates = dates[dates > 0]
        first = int(dates.min()) if dates.size else 0
        persists_value = bool(np.any(persists[inside] == 1))
        detected_values = seasons_detected[inside]
        detected = int(detected_values.max()) if detected_values.size else 0
        hansen_loss_pixels = None
        hansen_planting_pixels = None
        hansen_area = None
        hansen_treecover = None
        if lossyear is not None and planting_year is not None:
            loss = lossyear[inside].astype(np.int64)
            valid_loss = loss[(loss != 255) & np.isfinite(loss)]
            after = valid_loss[valid_loss > int(planting_year) - 2000]
            planting = valid_loss[valid_loss == int(planting_year) - 2000]
            hansen_loss_pixels = int(after.size)
            hansen_planting_pixels = int(planting.size)
            hansen_area = float(after.size) * pixel_area
        if treecover is not None:
            cover = treecover[inside].astype(np.float64)
            cover = cover[(cover != 255) & np.isfinite(cover)]
            hansen_treecover = float(np.mean(cover)) if cover.size else None
        s1_drop_db = None
        s1_support = None
        if s1_drop:
            drops = []
            first_year = int(first // 10000) if first else None
            for year, drop_map in s1_drop.items():
                if first_year is not None and int(year) < first_year:
                    continue
                values = drop_map[inside]
                values = values[np.isfinite(values)]
                if values.size:
                    drops.append(float(np.mean(values)))
            if drops:
                s1_drop_db = float(max(drops))
                s1_support = bool(s1_drop_db >= float(cfg.s1_support_vv_db))
        properties = {
            "plot_id": plot_id,
            "change_class": CHANGE_CLASSES[code],
            "change_class_code": int(code),
            "first_change_date": (
                "%04d-%02d-%02d"
                % (first // 10000, (first // 100) % 100, first % 100)
                if first
                else None
            ),
            "persists": persists_value,
            "area_ha": float(n_pixels) * pixel_area,
            "n_pixels": n_pixels,
            "seasons_detected": detected,
            "s1_vv_drop_db": s1_drop_db,
            "s1_support": s1_support,
            "hansen_loss_pixels_after_planting": hansen_loss_pixels,
            "hansen_planting_year_pixels": hansen_planting_pixels,
            "hansen_loss_area_ha": hansen_area,
            "hansen_mean_treecover2000": hansen_treecover,
        }
        wgs84 = reproject_geometry_to_wgs84(polygon, grid.crs)
        features.append(
            {
                "type": "Feature",
                "properties": properties,
                "geometry": mapping(wgs84),
            }
        )
    features.sort(
        key=lambda feature: (
            feature["properties"]["change_class_code"],
            feature["properties"]["first_change_date"] or "",
            feature["properties"]["area_ha"],
        )
    )
    return features


def read_hansen_arrays(paths: Any, shape: tuple[int, int]) -> dict[str, np.ndarray] | None:
    import rasterio

    path = getattr(paths, "hansen_raster", None)
    if path is None or not Path(path).is_file():
        return None
    try:
        with rasterio.open(path) as source:
            if source.width != shape[1] or source.height != shape[0]:
                return None
            return {
                "treecover": source.read(1),
                "lossyear": source.read(2),
            }
    except Exception:
        return None


def read_s1_vv_drop(
    paths: Any,
    cfg: Any,
    plot: Any,
) -> tuple[dict[int, np.ndarray], dict[str, Any]]:
    """Return per-season ``baseline VV dB - season VV dB`` maps when available."""
    index_path = getattr(paths, "s1_index", None)
    if index_path is None or not Path(index_path).is_file():
        return {}, {"available": False, "reason": "s1/index.json is missing"}
    try:
        index = read_json(index_path)
    except Exception as exc:
        return {}, {"available": False, "reason": "s1/index.json does not parse: %s" % exc}
    scenes = list(index.get("scenes") or [])
    if not scenes:
        return {}, {"available": False, "reason": "no Sentinel-1 scenes"}
    windows = [
        (int(season["year"]), str(season["start"]), str(season["end"]), True)
        for season in baseline_seasons(
            plot.plantation_start_date,
            int(cfg.baseline_years),
            cfg.seasonal_window,
        )
    ]
    windows.extend(
        (int(season["year"]), str(season["start"]), str(season["end"]), False)
        for season in audit_seasons(
            plot.plantation_start_date,
            plot.audit_end_date,
            cfg.seasonal_window,
            float(cfg.canopy_closure_year),
        )
    )
    grouped: dict[int, list[np.ndarray]] = {}
    baseline_years: set[int] = set()
    for scene in scenes:
        if not scene.get("file"):
            continue
        day = str(scene.get("datetime_utc", ""))[:10]
        year = None
        is_baseline = False
        for item_year, start, end, baseline_flag in windows:
            if start <= day <= end:
                year = item_year
                is_baseline = baseline_flag
                break
        if year is None:
            continue
        try:
            data = read_s1_scene(Path(index_path).parent / str(scene["file"]))
            vv_db = s1_to_db(data["vv"])
            valid = np.isfinite(vv_db) & np.asarray(data["valid"], dtype=bool)
            vv_db = np.where(valid, vv_db, np.nan)
        except Exception:
            continue
        grouped.setdefault(int(year), []).append(vv_db)
        if is_baseline:
            baseline_years.add(int(year))
    if not grouped:
        return {}, {"available": False, "reason": "no usable Sentinel-1 VV scenes"}
    season_maps: dict[int, np.ndarray] = {}
    for year, arrays in grouped.items():
        with np.errstate(all="ignore"):
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", category=RuntimeWarning)
                season_maps[int(year)] = np.nanmedian(
                    np.stack(arrays, axis=0), axis=0
                )
    source_years = baseline_years or set(sorted(season_maps)[:1])
    baseline_arrays = [season_maps[year] for year in sorted(source_years)]
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            baseline = np.nanmedian(np.stack(baseline_arrays, axis=0), axis=0)
    drops = {
        year: baseline - values
        for year, values in season_maps.items()
        if year not in source_years
    }
    return drops, {
        "available": bool(drops),
        "reason": None if drops else "no post-planting Sentinel-1 VV season",
        "baseline_years": sorted(int(year) for year in source_years),
        "seasons": sorted(int(year) for year in drops),
    }


def calibrate_changes(
    seasonal: Mapping[str, Any],
    baseline_ndvi: np.ndarray,
    baseline_bsi: np.ndarray,
    codes: np.ndarray,
    plot_mask: np.ndarray,
    cfg: Any,
    *,
    rng: np.random.Generator | None = None,
) -> dict[str, Any]:
    """Compare the observed persistent-change fraction with pseudo-plots."""
    class_maps = list(seasonal.get("class_maps") or [])
    if not class_maps:
        return {"available": False, "reason": "no change seasons"}
    ndvi0 = np.asarray(baseline_ndvi, dtype=np.float64)
    bsi0 = np.asarray(baseline_bsi, dtype=np.float64)
    codes = np.asarray(codes)
    plot_mask = np.asarray(plot_mask, dtype=bool)
    plot_valid = (
        plot_mask
        & np.isfinite(ndvi0)
        & np.isfinite(bsi0)
        & (np.asarray(seasonal.get("baseline_valid"), dtype=bool))
    )
    if not np.any(plot_valid):
        return {"available": False, "reason": "the plot has no finite baseline pixels"}
    plot_rows, plot_cols = np.nonzero(plot_valid)
    plot_values = ndvi0[plot_rows, plot_cols]
    plot_mean = float(np.mean(plot_values))
    plot_sd = float(
        max(float(np.std(plot_values)), float(cfg.control_min_feature_sd))
    )
    caliper = float(cfg.placebo_baseline_caliper_std) * plot_sd
    usable = (
        ((codes == CONTROL_CODES["selected"]) | (codes == CONTROL_CODES["candidate"]))
        & np.isfinite(ndvi0)
        & np.isfinite(bsi0)
        & np.asarray(seasonal.get("baseline_valid"), dtype=bool)
    )
    selected = (codes == CONTROL_CODES["selected"]) & np.asarray(
        seasonal.get("baseline_valid"), dtype=bool
    )
    height, width = codes.shape
    control_rows, control_cols = np.nonzero(selected)
    control_flat = control_rows.astype(np.int64) * width + control_cols.astype(np.int64)
    order = np.argsort(control_flat, kind="stable")
    control_flat = control_flat[order]
    resolution = float(getattr(cfg, "resolution_m", 10.0))
    ring_px = int(math.ceil(float(cfg.control_outer_m) / max(resolution, 1e-9)))
    if rng is None:
        rng = np.random.default_rng(
            int(getattr(cfg, "bootstrap_seed", 0)) + CHANGE_PSEUDO_SEED_OFFSET
        )
    accepted, attempts = translation_placements(
        plot_rows,
        plot_cols,
        plot_mask,
        usable,
        control_flat,
        height=height,
        width=width,
        ring_px=ring_px,
        plot_mean=plot_mean,
        caliper=caliper,
        minimum_fraction=float(cfg.placebo_inside_fraction),
        target=int(cfg.change_pseudo_n),
        rng=rng,
        baseline_ndvi=ndvi0,
    )
    # Use the uncorrected persistence rule for calibration: it measures how
    # often the same detector flags a translated footprint.
    date_codes = [
        _date_code(str(season.get("date") or season.get("start")))
        for season in seasonal.get("seasons") or []
    ]
    pseudo_fractions: list[float] = []
    pseudo_areas: list[float] = []
    pixel_area = _pixel_area_ha(cfg)
    for item in accepted:
        rows = item["rows"]
        cols = item["cols"]
        pseudo_classes = [
            np.asarray(class_map)[rows, cols] for class_map in class_maps
        ]
        persistence = _persistence_arrays(pseudo_classes, date_codes, cfg)
        changed = int(np.count_nonzero(persistence["class"] > 0))
        total = int(rows.size)
        pseudo_fractions.append(float(changed) / float(total) if total else 0.0)
        pseudo_areas.append(float(changed) * pixel_area)
    observed_class = seasonal.get("class")
    observed_mask = np.asarray(seasonal.get("report_mask"), dtype=bool)
    observed_count = (
        int(np.count_nonzero((np.asarray(observed_class) > 0) & observed_mask))
        if observed_class is not None
        else 0
    )
    observed_total = int(np.count_nonzero(observed_mask))
    observed_fraction = (
        float(observed_count) / float(observed_total) if observed_total else 0.0
    )
    fractions = np.asarray(pseudo_fractions, dtype=np.float64)
    areas = np.asarray(pseudo_areas, dtype=np.float64)
    available = bool(fractions.size >= CALIBRATION_MIN_USED)
    percentile = (
        float(100.0 * np.mean(fractions <= observed_fraction))
        if fractions.size
        else None
    )
    return {
        "available": available,
        "reason": (
            None
            if available
            else "fewer than %d accepted pseudo-plots" % CALIBRATION_MIN_USED
        ),
        "method": "spatial_translation_randomisation",
        "n_requested": int(cfg.change_pseudo_n),
        "n_accepted": int(len(accepted)),
        "attempts": int(attempts),
        "seed": int(getattr(cfg, "bootstrap_seed", 0)) + CHANGE_PSEUDO_SEED_OFFSET,
        "observed_changed_pixels": int(observed_count),
        "observed_evaluated_pixels": int(observed_total),
        "observed_fraction": float(observed_fraction),
        "observed_percentile_in_placebo": percentile,
        "placebo_fraction_robust": robust_summary(fractions),
        "placebo_area_ha_robust": robust_summary(areas),
        "placebo_fractions": [float(value) for value in fractions],
        "notes": [
            "Pseudo-plots are translated real-plot footprints; they measure the "
            "detector's tendency to flag unchanged control land.",
            "Calibration uses the same thresholds but a separate seeded "
            "generator, so it cannot change Phase 3 outputs.",
        ],
    }


def _summary_totals(class_map: np.ndarray, cfg: Any) -> dict[str, Any]:
    pixel_area = _pixel_area_ha(cfg)
    counts = {}
    areas = {}
    for code in range(1, len(CHANGE_CLASSES)):
        name = CHANGE_CLASSES[code]
        count = int(np.count_nonzero(class_map == code))
        counts[name] = count
        areas[name] = float(count) * pixel_area
    return {
        "change_pixels": int(sum(counts.values())),
        "change_area_ha": float(sum(areas.values())),
        "class_pixels": counts,
        "class_area_ha": areas,
    }


def build_changes(
    paths: Any,
    cfg: Any,
    plot: Any,
    *,
    analysis_dir: str | Path,
    baseline: Mapping[str, np.ndarray] | None = None,
    composites: Sequence[Mapping[str, Any]] | None = None,
    plot_mask: np.ndarray | None = None,
    rng: np.random.Generator | None = None,
) -> dict[str, Any]:
    """Detect changes, write Phase 4 outputs and return the audit section."""
    folder = Path(analysis_dir)
    grid = load_grid(paths)
    import rasterio

    with rasterio.open(folder / "control" / "control_pixels.tif") as source:
        codes = source.read(1)
    if baseline is None:
        baseline = compute_change_baseline(paths, cfg, plot)
    if composites is None:
        composites = read_change_composites(folder, plot, cfg)
    mask = (
        np.asarray(plot_mask, dtype=bool)
        if plot_mask is not None
        else (np.asarray(codes) == CONTROL_CODES["plot"])
    )
    warnings: list[str] = []
    if not composites:
        warnings.append(
            "Phase 4 change detection found no complete post-planting composite."
        )
    detected = detect_changes(
        baseline["ndvi"],
        baseline["bsi"],
        baseline["ndbi"],
        baseline["n_obs"],
        composites,
        codes,
        cfg,
        plot_mask=mask,
    )
    class_map = clean_patches(detected["class"], int(cfg.change_min_patch_px))
    # Cleaning can only remove pixels; keep the plot-only evaluated mask.
    evaluated = detected["report_mask"] & (detected["class"] != CHANGE_NOT_EVALUATED)
    final_class = np.full(mask.shape, CHANGE_NOT_EVALUATED, dtype=np.uint8)
    final_class[evaluated] = class_map[evaluated]
    persists = np.full(mask.shape, CHANGE_NOT_EVALUATED, dtype=np.uint8)
    persists[evaluated] = detected["persists"][evaluated]
    first_date = np.zeros(mask.shape, dtype=np.uint32)
    first_date[evaluated] = detected["first_date"][evaluated]
    # A removed patch must not claim persistence or a first date.
    removed = evaluated & (final_class == 0)
    persists[removed] = 0
    first_date[removed] = 0

    calibration = calibrate_changes(
        {**detected, "class": final_class},
        baseline["ndvi"],
        baseline["bsi"],
        codes,
        mask,
        cfg,
        rng=rng,
    )

    hansen = read_hansen_arrays(paths, mask.shape)
    planting_year = int(plot.plantation_start_date.year)
    s1_drop, s1_report = read_s1_vv_drop(paths, cfg, plot)
    if not s1_report.get("available"):
        warnings.append(
            "Sentinel-1 VV support unavailable: %s" % s1_report.get("reason")
        )
    features = _polygonise(
        final_class,
        first_date,
        persists,
        detected["seasons_detected"],
        grid,
        evaluated,
        cfg,
        str(getattr(plot, "plot_id", paths.plot_id)),
        hansen=hansen,
        planting_year=planting_year,
        s1_drop=s1_drop,
    )
    totals = _summary_totals(np.where(evaluated, final_class, 0), cfg)
    season_totals = []
    for index, season in enumerate(detected["seasons"]):
        values = np.where(evaluated, np.asarray(detected["class_maps"][index]), 0)
        counts = {
            CHANGE_CLASSES[code]: int(np.count_nonzero(values == code))
            for code in range(1, len(CHANGE_CLASSES))
        }
        season_totals.append(
            {
                **season,
                "class_pixels": counts,
                "class_area_ha": {
                    name: float(count) * _pixel_area_ha(cfg)
                    for name, count in counts.items()
                },
            }
        )
    hansen_summary = {
        "available": hansen is not None,
        "reason": None if hansen is not None else "hansen_gfc.tif is not present or does not match the grid",
        "total_loss_pixels_after_planting": int(
            sum(
                int(feature["properties"]["hansen_loss_pixels_after_planting"] or 0)
                for feature in features
            )
        ),
        "total_loss_area_ha": float(
            sum(
                float(feature["properties"]["hansen_loss_area_ha"] or 0.0)
                for feature in features
            )
        ),
    }
    summary = {
        "available": bool(composites),
        "reason": None if composites else "no complete post-planting composite",
        "method": "control_adjusted_pixel_change",
        "classes": list(CHANGE_CLASSES),
        "class_codes": dict(CHANGE_CLASS_CODES),
        "seasons": season_totals,
        "totals": totals,
        "polygons": [dict(feature["properties"]) for feature in features],
        "persistence": {
            "min_consecutive": int(cfg.change_min_consecutive),
            "recovery_consecutive": int(cfg.change_recovery_consecutive),
        },
        "cleaning": {
            "connectivity": 8,
            "min_patch_px": int(cfg.change_min_patch_px),
            "n_polygons": int(len(features)),
        },
        "calibration": calibration,
        "s1": s1_report,
        "hansen": hansen_summary,
        "config": {
            "change_min_consecutive": int(cfg.change_min_consecutive),
            "change_ndvi_drop": float(cfg.change_ndvi_drop),
            "change_builtup_ndvi_drop": float(cfg.change_builtup_ndvi_drop),
            "change_ndbi_rise": float(cfg.change_ndbi_rise),
            "change_bsi_rise": float(cfg.change_bsi_rise),
            "change_z_min": float(cfg.change_z_min),
            "change_sigma_floor": float(cfg.change_sigma_floor),
            "change_min_patch_px": int(cfg.change_min_patch_px),
            "change_min_baseline_obs": int(cfg.change_min_baseline_obs),
            "change_recovery_consecutive": int(cfg.change_recovery_consecutive),
            "s1_support_vv_db": float(cfg.s1_support_vv_db),
            "change_pseudo_n": int(cfg.change_pseudo_n),
        },
        "warnings": warnings,
        "notes": [
            "All Phase 4 thresholds are uncalibrated starting values.",
            "Reported polygons are restricted to the plot mask.",
            "Classes are mutually exclusive and assigned in the order built-up-like, bare-or-cleared, vegetation-loss-other.",
            "A change persists unless a recovery run of the configured length clears it.",
        ],
    }

    changes_dir = folder / "changes"
    changes_dir.mkdir(parents=True, exist_ok=True)
    write_raster_atomic(
        changes_dir / "change_class.tif",
        final_class,
        grid,
        dtype="uint8",
        nodata=CHANGE_NOT_EVALUATED,
        descriptions=("change_class",),
        predictor=1,
    )
    write_raster_atomic(
        changes_dir / "change_first_date.tif",
        first_date,
        grid,
        dtype="uint32",
        nodata=0,
        descriptions=("change_first_date_yyyymmdd",),
        predictor=1,
    )
    write_raster_atomic(
        changes_dir / "persists.tif",
        persists,
        grid,
        dtype="uint8",
        nodata=CHANGE_NOT_EVALUATED,
        descriptions=("persists_to_end",),
        predictor=1,
    )
    write_json_atomic(
        changes_dir / "changes.geojson",
        {"type": "FeatureCollection", "features": features},
    )
    write_json_atomic(changes_dir / "changes_summary.json", summary)

    files = {
        "change_class": "changes/change_class.tif",
        "change_first_date": "changes/change_first_date.tif",
        "persists": "changes/persists.tif",
        "changes_geojson": CHANGE_GEOJSON_FILE,
        "changes_summary": CHANGE_SUMMARY_FILE,
    }
    encroachment = {
        "available": bool(composites),
        "method": "control_adjusted_pixel_change",
        "classes": list(CHANGE_CLASSES),
        "summary": summary,
        "polygons": summary["polygons"],
        "calibration": calibration,
        "hansen": hansen_summary,
        "files": files,
        "config": summary["config"],
        "warnings": warnings,
        "notes": summary["notes"],
        **totals,
    }
    return {
        "encroachment": encroachment,
        "summary": summary,
        "class_map": final_class,
        "first_date": first_date,
        "persists": persists,
        "features": features,
        "calibration": calibration,
    }


__all__ = [
    "CALIBRATION_MIN_USED",
    "CHANGE_CLASSES",
    "CHANGE_CLASS_CODES",
    "CHANGE_GEOJSON_FILE",
    "CHANGE_NOT_EVALUATED",
    "CHANGE_PSEUDO_SEED_OFFSET",
    "CHANGE_SUMMARY_FILE",
    "ChangeError",
    "_persistence_arrays",
    "build_changes",
    "calibrate_changes",
    "clean_patches",
    "compute_change_baseline",
    "detect_change_seasons",
    "detect_changes",
    "label_components",
    "read_change_composites",
    "read_hansen_arrays",
    "read_s1_vv_drop",
]
