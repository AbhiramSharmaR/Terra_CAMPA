"""Deterministic baseline-matched control selection for Phase 2.

Candidates come from the buffered control ring after water, built-up, other
plot and baseline-invalid exclusions. Plot pixels are matched to their nearest
candidates in standardised (NDVI, BSI) space. No randomness is used.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .cache import PlotPaths, write_json_atomic, write_raster_atomic
from .regions import RegionMask, build_regions, load_grid, reproject_geometry_to_wgs84
from .schemas import GridSpec

CONTROL_CODES = {
    "outside": 0,
    "selected": 1,
    "candidate": 2,
    "water": 3,
    "built_up": 4,
    "other_plot": 5,
    "invalid_baseline": 6,
    "plot": 7,
}

DEFAULT_MAX_BLOCK_BYTES = 64 * 1024 * 1024


def _smd(plot_values: np.ndarray, control_values: np.ndarray, variance_floor: float) -> float | None:
    plot_values = np.asarray(plot_values, dtype=np.float64)
    control_values = np.asarray(control_values, dtype=np.float64)
    plot_values = plot_values[np.isfinite(plot_values)]
    control_values = control_values[np.isfinite(control_values)]
    if plot_values.size == 0 or control_values.size == 0:
        return None
    variance = (np.var(plot_values) + np.var(control_values)) / 2.0
    denominator = math.sqrt(max(float(variance), float(variance_floor)))
    if denominator <= 0:
        return None
    return float((np.mean(plot_values) - np.mean(control_values)) / denominator)


def _sd(plot_values: np.ndarray, floor: float) -> float:
    values = np.asarray(plot_values, dtype=np.float64)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return float(floor)
    return float(max(float(np.std(values)), float(floor)))


def _select_for_chunk(
    plot_ndvi: np.ndarray,
    plot_bsi: np.ndarray,
    cand_ndvi: np.ndarray,
    cand_bsi: np.ndarray,
    cand_index: np.ndarray,
    sd_ndvi: float,
    sd_bsi: float,
    cfg: Any,
    selected: np.ndarray,
    matched: np.ndarray,
) -> None:
    k = max(1, min(int(cfg.control_k), cand_ndvi.size))
    caliper = float(cfg.control_caliper_std)
    for row in range(plot_ndvi.size):
        d_ndvi = (cand_ndvi - plot_ndvi[row]) / sd_ndvi
        d_bsi = (cand_bsi - plot_bsi[row]) / sd_bsi
        distances = np.sqrt(d_ndvi * d_ndvi + d_bsi * d_bsi)
        kth = np.partition(distances, k - 1)[k - 1]
        within = np.flatnonzero(distances <= kth)
        if within.size > k:
            order = np.lexsort((cand_index[within], distances[within]))
            chosen = within[order[:k]]
        else:
            chosen = within
        accepted = chosen[distances[chosen] <= caliper]
        if accepted.size:
            matched[row] = True
            selected[accepted] = True


def match_candidates(
    plot_ndvi: np.ndarray,
    plot_bsi: np.ndarray,
    cand_ndvi: np.ndarray,
    cand_bsi: np.ndarray,
    cand_index: np.ndarray,
    cfg: Any,
    *,
    max_block_bytes: int = DEFAULT_MAX_BLOCK_BYTES,
) -> tuple[np.ndarray, int]:
    """Return a boolean mask over candidates and the matched-plot-pixel count.

    ``cand_index`` is the flat row-major pixel index used to break distance ties
    deterministically (lowest index wins). Distances are processed in chunks so
    a temporary distance block never exceeds ``max_block_bytes``.
    """
    plot_ndvi = np.asarray(plot_ndvi, dtype=np.float64)
    plot_bsi = np.asarray(plot_bsi, dtype=np.float64)
    cand_ndvi = np.asarray(cand_ndvi, dtype=np.float64)
    cand_bsi = np.asarray(cand_bsi, dtype=np.float64)
    cand_index = np.asarray(cand_index, dtype=np.int64)
    selected = np.zeros(cand_ndvi.size, dtype=bool)
    if plot_ndvi.size == 0 or cand_ndvi.size == 0:
        return selected, 0

    sd_ndvi = _sd(plot_ndvi, float(cfg.control_min_feature_sd))
    sd_bsi = _sd(plot_bsi, float(cfg.control_min_feature_sd))

    bytes_per_row = 8 * int(cand_ndvi.size)
    chunk_rows = max(1, int(max_block_bytes) // max(1, bytes_per_row))
    matched = np.zeros(plot_ndvi.size, dtype=bool)
    for start in range(0, plot_ndvi.size, chunk_rows):
        stop = min(plot_ndvi.size, start + chunk_rows)
        _select_for_chunk(
            plot_ndvi[start:stop],
            plot_bsi[start:stop],
            cand_ndvi,
            cand_bsi,
            cand_index,
            sd_ndvi,
            sd_bsi,
            cfg,
            selected,
            matched[start:stop],
        )
    return selected, int(np.count_nonzero(matched))


def _quality(
    n_selected: int,
    matched_fraction: float,
    smd_after: Mapping[str, float | None],
    cfg: Any,
) -> str:
    if (
        n_selected < int(cfg.control_min_pixels)
        or matched_fraction < float(cfg.control_min_matched_plot_fraction)
    ):
        return "insufficient"
    abs_after = [
        abs(float(value))
        for value in smd_after.values()
        if value is not None and math.isfinite(float(value))
    ]
    worst = max(abs_after) if abs_after else 0.0
    if matched_fraction >= 0.8 and worst <= float(cfg.smd_good):
        return "good"
    if matched_fraction >= 0.6 and worst <= float(cfg.smd_acceptable):
        return "acceptable"
    return "poor"


def _polygonise(selected: np.ndarray, grid: GridSpec) -> Any:
    import shapely
    from rasterio.features import shapes
    from shapely.geometry import shape

    polygons = []
    mask = np.asarray(selected, dtype=np.uint8)
    for geometry, value in shapes(mask, mask=mask == 1, transform=grid.affine):
        if int(value) != 1:
            continue
        polygons.append(shape(geometry))
    if not polygons:
        return None
    merged = shapely.union_all(polygons)
    if merged.is_empty:
        return None
    return merged


def _write_control_geojson(
    path: Path,
    selected: np.ndarray,
    grid: GridSpec,
    plot_id: str,
    method: str,
) -> None:
    from shapely.geometry import mapping

    geometry = _polygonise(selected, grid)
    if geometry is None:
        payload: dict[str, Any] = {"type": "FeatureCollection", "features": []}
    else:
        geometry_wgs84 = reproject_geometry_to_wgs84(geometry, grid.crs)
        # ~1 m simplification in degrees; safe for a visual control footprint.
        simplified = geometry_wgs84.simplify(0.00001)
        payload = {
            "type": "Feature",
            "properties": {"plot_id": plot_id, "method": method},
            "geometry": mapping(simplified),
        }
    write_json_atomic(path, payload)


def _load_baseline_from_dir(out_dir: Path) -> dict[str, np.ndarray] | None:
    from .baseline import read_baseline_features

    path = out_dir / "baseline" / "baseline_features.tif"
    if not path.is_file():
        return None
    return read_baseline_features(path)


def select_control(
    paths: PlotPaths,
    cfg: Any,
    *,
    plot_input: Any = None,
    regions: RegionMask | None = None,
    baseline_features: Mapping[str, np.ndarray] | None = None,
    exclude_geometries: Any = None,
    out_dir: str | Path | None = None,
    write: bool = True,
    max_block_bytes: int = DEFAULT_MAX_BLOCK_BYTES,
) -> dict[str, Any]:
    """Select a baseline-matched control and optionally write its outputs."""
    grid = load_grid(paths) if regions is None else regions.grid
    if regions is None:
        regions = build_regions(paths, cfg, exclude_geometries=exclude_geometries)
    target = Path(out_dir) if out_dir is not None else paths.plot_dir / "analysis" / "_unspecified"
    if baseline_features is None:
        baseline_features = _load_baseline_from_dir(target)

    warnings = list(regions.warnings)
    plot_mask = regions.plot_mask
    ring_mask = regions.ring_mask
    water = ring_mask & regions.water_mask
    built = ring_mask & regions.built_up_mask
    other = ring_mask & regions.other_plot_mask

    fallback = False
    if baseline_features is None:
        fallback = True
        warnings.append(
            "Baseline features are unavailable; used the unmatched ring control."
        )
        valid_baseline = np.ones(ring_mask.shape, dtype=bool)
    else:
        ndvi_values = np.asarray(baseline_features["ndvi"], dtype=np.float64)
        bsi_values = np.asarray(baseline_features["bsi"], dtype=np.float64)
        valid_baseline = np.isfinite(ndvi_values) & np.isfinite(bsi_values)
        if not np.any(plot_mask & valid_baseline):
            fallback = True
            warnings.append(
                "No plot pixel has valid baseline features; used the unmatched ring control."
            )

    excluded = water | built | other
    if fallback:
        invalid = np.zeros(ring_mask.shape, dtype=bool)
        candidate_mask = ring_mask & ~excluded
        selected_mask = candidate_mask.copy()
        matched_count = 0
        n_plot_valid = int(np.count_nonzero(plot_mask))
        matched_fraction = 0.0
        smd_before: dict[str, float | None] = {"ndvi": None, "bsi": None}
        smd_after: dict[str, float | None] = {"ndvi": None, "bsi": None}
        method = "ring_unmatched"
        quality = "poor"
    else:
        invalid = ring_mask & ~valid_baseline
        candidate_mask = ring_mask & ~excluded & valid_baseline

        plot_valid = plot_mask & valid_baseline
        cand_ndvi = np.asarray(baseline_features["ndvi"], dtype=np.float64)[candidate_mask]
        cand_bsi = np.asarray(baseline_features["bsi"], dtype=np.float64)[candidate_mask]
        cand_flat = np.flatnonzero(candidate_mask)
        plot_ndvi = np.asarray(baseline_features["ndvi"], dtype=np.float64)[plot_valid]
        plot_bsi = np.asarray(baseline_features["bsi"], dtype=np.float64)[plot_valid]
        n_plot_valid = int(np.count_nonzero(plot_valid))

        selected_candidates, matched_count = match_candidates(
            plot_ndvi,
            plot_bsi,
            cand_ndvi,
            cand_bsi,
            cand_flat,
            cfg,
            max_block_bytes=max_block_bytes,
        )
        selected_flat = np.zeros(candidate_mask.size, dtype=bool)
        selected_flat[cand_flat[selected_candidates]] = True
        selected_mask = selected_flat.reshape(candidate_mask.shape)
        matched_fraction = (
            float(matched_count) / float(n_plot_valid) if n_plot_valid else 0.0
        )
        floor = float(cfg.control_min_feature_sd) ** 2
        all_cand_ndvi = np.asarray(baseline_features["ndvi"], dtype=np.float64)[candidate_mask]
        all_cand_bsi = np.asarray(baseline_features["bsi"], dtype=np.float64)[candidate_mask]
        sel_ndvi = np.asarray(baseline_features["ndvi"], dtype=np.float64)[selected_mask]
        sel_bsi = np.asarray(baseline_features["bsi"], dtype=np.float64)[selected_mask]
        smd_before = {
            "ndvi": _smd(plot_ndvi, all_cand_ndvi, floor),
            "bsi": _smd(plot_bsi, all_cand_bsi, floor),
        }
        smd_after = {
            "ndvi": _smd(plot_ndvi, sel_ndvi, floor),
            "bsi": _smd(plot_bsi, sel_bsi, floor),
        }
        method = "knn_baseline_matched"
        quality = _quality(int(np.count_nonzero(selected_mask)), matched_fraction, smd_after, cfg)

    n_selected = int(np.count_nonzero(selected_mask))
    if n_selected < int(cfg.control_min_pixels):
        warnings.append(
            "Selected control has %d pixels, below control_min_pixels=%d."
            % (n_selected, int(cfg.control_min_pixels))
        )
    if matched_fraction < float(cfg.control_min_matched_plot_fraction) and not fallback:
        warnings.append(
            "Matched plot fraction %.3f is below the configured minimum %.3f."
            % (matched_fraction, float(cfg.control_min_matched_plot_fraction))
        )

    codes = np.zeros(grid.height * grid.width, dtype=np.uint8).reshape(grid.height, grid.width)
    codes[water] = CONTROL_CODES["water"]
    codes[built & ~water] = CONTROL_CODES["built_up"]
    codes[other & ~(water | built)] = CONTROL_CODES["other_plot"]
    if not fallback:
        codes[invalid & ~(water | built | other)] = CONTROL_CODES["invalid_baseline"]
    codes[candidate_mask] = CONTROL_CODES["candidate"]
    codes[selected_mask] = CONTROL_CODES["selected"]
    codes[plot_mask] = CONTROL_CODES["plot"]

    report = {
        "plot_id": paths.plot_id,
        "method": method,
        "ring_inner_m": float(cfg.control_inner_m),
        "ring_outer_m": float(cfg.control_outer_m),
        "k": int(cfg.control_k),
        "caliper_std": float(cfg.control_caliper_std),
        "n_ring_pixels": int(np.count_nonzero(ring_mask)),
        "exclusions": {
            "water": int(np.count_nonzero(water)),
            "built_up": int(np.count_nonzero(built)),
            "other_plot": int(np.count_nonzero(other)),
            "invalid_baseline": int(np.count_nonzero(invalid)),
        },
        "n_candidates": int(np.count_nonzero(candidate_mask)),
        "n_selected": n_selected,
        "n_plot_pixels_valid": int(n_plot_valid),
        "matched_plot_fraction": float(matched_fraction),
        "smd_before": smd_before,
        "smd_after": smd_after,
        "quality": quality,
        "warnings": warnings,
    }

    if write:
        control_dir = target / "control"
        write_raster_atomic(
            control_dir / "control_pixels.tif",
            codes,
            grid,
            dtype="uint8",
            nodata=0,
            descriptions=("control_class",),
            predictor=1,
        )
        _write_control_geojson(
            control_dir / "control.geojson",
            selected_mask,
            grid,
            paths.plot_id,
            method,
        )
        write_json_atomic(control_dir / "control_report.json", report)
        report["_selected_mask"] = selected_mask
    return report
