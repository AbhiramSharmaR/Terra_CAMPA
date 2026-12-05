"""Baseline per-pixel features from the cached Sentinel-2 stack.

Only non-skipped scenes inside the configured baseline seasons contribute.
NDVI and BSI are the per-pixel median over valid observations; a pixel needs
``baseline_min_obs`` observations or its features are ``NaN``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .cache import PlotPaths, read_json, write_json_atomic, write_raster_atomic
from .indices import bsi, ndbi, ndvi, read_s2_scene
from .regions import load_grid
from .schemas import GridSpec, PlotInput
from .seasons import baseline_seasons

DEFAULT_BLOCK_ROWS = 64


class BaselineError(RuntimeError):
    """User-facing baseline construction error."""


def scene_date(value: Any) -> str:
    """Return the UTC calendar date of an index ``datetime_utc`` value."""
    text = str(value or "")
    if len(text) < 10:
        return ""
    candidate = text[:10]
    try:
        from datetime import date

        date.fromisoformat(candidate)
    except ValueError:
        return ""
    return candidate


def scenes_in_season(
    scenes: Sequence[Mapping[str, Any]],
    start: str,
    end: str,
    *,
    include_skipped: bool = False,
) -> list[Mapping[str, Any]]:
    selected = []
    for scene in scenes:
        if not include_skipped and scene.get("skipped"):
            continue
        day = scene_date(scene.get("datetime_utc"))
        if day and start <= day <= end:
            selected.append(scene)
    return sorted(
        selected,
        key=lambda scene: (str(scene.get("datetime_utc", "")), str(scene.get("scene_id", ""))),
    )


def _nanmedian(stack: np.ndarray) -> np.ndarray:
    if stack.shape[0] == 0:
        return np.full(stack.shape[1:], np.nan, dtype=np.float64)
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            return np.nanmedian(stack, axis=0)


def compute_baseline_features(
    scene_paths: Sequence[Path],
    grid: GridSpec,
    cfg: Any,
    *,
    block_rows: int = DEFAULT_BLOCK_ROWS,
) -> dict[str, np.ndarray]:
    """Compute median NDVI, BSI, NDBI and observation counts in row blocks."""
    from rasterio.windows import Window

    shape = (grid.height, grid.width)
    median_ndvi = np.full(shape, np.nan, dtype=np.float32)
    median_bsi = np.full(shape, np.nan, dtype=np.float32)
    median_ndbi = np.full(shape, np.nan, dtype=np.float32)
    n_obs = np.zeros(shape, dtype=np.int32)
    min_obs = int(cfg.baseline_min_obs)

    step = max(1, min(int(block_rows), int(grid.height)))
    for row0 in range(0, grid.height, step):
        height = min(step, grid.height - row0)
        window = Window(0, row0, grid.width, height)
        ndvi_stack: list[np.ndarray] = []
        bsi_stack: list[np.ndarray] = []
        ndbi_stack: list[np.ndarray] = []
        for path in scene_paths:
            scene = read_s2_scene(path, window=window)
            valid = scene["valid"]
            ndvi_values = ndvi(scene["B08"], scene["B04"])
            bsi_values = bsi(scene["B11"], scene["B04"], scene["B08"], scene["B02"])
            ndbi_values = ndbi(scene["B11"], scene["B08"])
            ndvi_values[~valid] = np.nan
            bsi_values[~valid] = np.nan
            ndbi_values[~valid] = np.nan
            ndvi_stack.append(ndvi_values.astype(np.float32))
            bsi_stack.append(bsi_values.astype(np.float32))
            ndbi_stack.append(ndbi_values.astype(np.float32))
            n_obs[row0 : row0 + height] += valid.astype(np.int32)
        if ndvi_stack:
            ndvi_med = _nanmedian(np.stack(ndvi_stack, axis=0))
            bsi_med = _nanmedian(np.stack(bsi_stack, axis=0))
            ndbi_med = _nanmedian(np.stack(ndbi_stack, axis=0))
        else:
            ndvi_med = np.full((height, grid.width), np.nan, dtype=np.float64)
            bsi_med = np.full((height, grid.width), np.nan, dtype=np.float64)
            ndbi_med = np.full((height, grid.width), np.nan, dtype=np.float64)
        enough = n_obs[row0 : row0 + height] >= min_obs
        ndvi_med[~enough] = np.nan
        bsi_med[~enough] = np.nan
        ndbi_med[~enough] = np.nan
        median_ndvi[row0 : row0 + height] = ndvi_med
        median_bsi[row0 : row0 + height] = bsi_med
        median_ndbi[row0 : row0 + height] = ndbi_med
    return {
        "ndvi": median_ndvi,
        "bsi": median_bsi,
        "ndbi": median_ndbi,
        "n_obs": n_obs,
    }


def _load_plot_input(paths: PlotPaths, plot_input: PlotInput | None) -> PlotInput:
    if plot_input is not None:
        return plot_input
    if not paths.plot_json.is_file():
        raise BaselineError("plot.json is missing from %s" % paths.plot_dir)
    return PlotInput.from_file(paths.plot_json)


def _plot_mask(paths: PlotPaths, grid: GridSpec) -> np.ndarray:
    import rasterio

    if not paths.plot_mask.is_file():
        raise BaselineError("plot_mask.tif is missing from %s" % paths.cache_dir)
    with rasterio.open(paths.plot_mask) as source:
        if source.width != grid.width or source.height != grid.height:
            raise BaselineError("plot_mask.tif does not match grid.json.")
        return source.read(1) > 0


def _finite_stats(values: np.ndarray) -> dict[str, float | None]:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return {
            "mean": None,
            "p10": None,
            "p50": None,
            "p90": None,
        }
    p10, p50, p90 = np.percentile(finite, [10.0, 50.0, 90.0])
    return {
        "mean": float(np.mean(finite)),
        "p10": float(p10),
        "p50": float(p50),
        "p90": float(p90),
    }


def build_baseline(
    paths: PlotPaths,
    cfg: Any,
    *,
    plot_input: PlotInput | None = None,
    out_dir: str | Path | None = None,
    block_rows: int = DEFAULT_BLOCK_ROWS,
    write: bool = True,
) -> dict[str, Any]:
    """Build baseline raster features and the baseline summary."""
    grid = load_grid(paths)
    plot = _load_plot_input(paths, plot_input)
    seasons = baseline_seasons(
        plot.plantation_start_date,
        int(cfg.baseline_years),
        cfg.seasonal_window,
    )

    index = read_json(paths.s2_index) if paths.s2_index.is_file() else None
    all_scenes = list((index or {}).get("scenes") or [])
    selected: list[Mapping[str, Any]] = []
    for season in seasons:
        selected.extend(
            scenes_in_season(all_scenes, season["start"], season["end"])
        )
    # Deduplicate defensively while preserving the sorted order.
    seen: set[str] = set()
    unique_scenes: list[Mapping[str, Any]] = []
    for scene in selected:
        scene_id = str(scene.get("scene_id", ""))
        if scene_id in seen:
            continue
        seen.add(scene_id)
        unique_scenes.append(scene)

    scene_paths = [
        paths.s2_dir / str(scene["file"])
        for scene in unique_scenes
        if scene.get("file")
    ]
    features = compute_baseline_features(
        scene_paths, grid, cfg, block_rows=block_rows
    )

    plot_mask = _plot_mask(paths, grid)
    valid_plot = plot_mask & np.isfinite(features["ndvi"])
    n_valid_plot = int(np.count_nonzero(valid_plot))
    ndvi_stats = _finite_stats(features["ndvi"][valid_plot])
    bsi_stats = _finite_stats(features["bsi"][valid_plot])
    ndbi_stats = _finite_stats(features["ndbi"][valid_plot])

    if not unique_scenes or n_valid_plot == 0:
        reliability = "unavailable"
    elif len(unique_scenes) < int(cfg.baseline_min_scenes):
        reliability = "thin"
    else:
        reliability = "ok"

    summary = {
        "seasons": seasons,
        "n_scenes": len(unique_scenes),
        "ndvi_mean": ndvi_stats["mean"],
        "ndvi_p10": ndvi_stats["p10"],
        "ndvi_p50": ndvi_stats["p50"],
        "ndvi_p90": ndvi_stats["p90"],
        "bsi_mean": bsi_stats["mean"],
        "ndbi_mean": ndbi_stats["mean"],
        "valid_plot_pixels": n_valid_plot,
        "reliability": reliability,
    }

    if write:
        if out_dir is None:
            out_dir = paths.plot_dir / "analysis" / "_unspecified"
        baseline_dir = Path(out_dir) / "baseline"
        write_raster_atomic(
            baseline_dir / "baseline_features.tif",
            np.stack(
                [features["ndvi"], features["bsi"], features["n_obs"].astype(np.float32)],
                axis=0,
            ),
            grid,
            dtype="float32",
            nodata=float("nan"),
            descriptions=("ndvi_median", "bsi_median", "n_obs"),
            predictor=3,
        )
        write_json_atomic(baseline_dir / "baseline_summary.json", summary)
    return {"summary": summary, "features": features}


def read_baseline_features(path: str | Path) -> dict[str, np.ndarray]:
    import rasterio

    with rasterio.open(path) as source:
        descriptions = [str(value).lower() for value in source.descriptions]
        if descriptions[:3] != ["ndvi_median", "bsi_median", "n_obs"]:
            raise BaselineError("baseline_features.tif does not match the Phase 2 contract.")
        ndvi_values = source.read(1)
        bsi_values = source.read(2)
        n_obs = source.read(3)
    valid = np.isfinite(ndvi_values) & np.isfinite(bsi_values)
    return {"ndvi": ndvi_values, "bsi": bsi_values, "n_obs": n_obs, "valid": valid}
