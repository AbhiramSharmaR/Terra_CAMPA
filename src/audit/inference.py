"""Phase 3 seasonal difference-in-differences inference.

The estimator is deliberately simple and open:

* baseline pixel value = the Phase 2 median NDVI (or BSI) feature;
* seasonal pixel change = composite value minus baseline, only where both are
  finite and the composite has at least one observation;
* the plot/control difference-in-differences is the difference of the two
  group means;
* uncertainty comes from a spatial block bootstrap over ``block_size_px``
  blocks (50 m at 10 m resolution).

No rainfall regression is fitted.  Control differencing removes rainfall that
is shared by plot and control; the rainfall flag exists only to lower
confidence later, because with a handful of seasons a fitted rainfall
coefficient is confounded with the treatment trend.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .control import CONTROL_CODES
from .placement import translation_placements
from .schemas import DID_COLUMNS, PLACEBO_COLUMNS
from .seasons import audit_seasons, baseline_seasons
from .stats import (
    block_bootstrap_mean_diff,
    block_ids,
    block_sufficient_stats,
    bootstrap_se,
    mde,
    percentile_ci,
    prob_gt,
    robust_summary,
)
from .timeseries import _fmt, _read_composite, _write_csv, rainfall_for_season, read_rainfall

PLACEBO_MIN_USED = 20


class InferenceError(RuntimeError):
    """User-facing Phase 3 inference error."""


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    return bool(value)


def read_control_codes(path: str | Path) -> np.ndarray:
    """Read ``control/control_pixels.tif`` as a uint8 code array."""
    import rasterio

    with rasterio.open(path) as source:
        return source.read(1)


def read_hansen_context(
    paths: Any,
    plot_mask: np.ndarray,
    plantation_year: int,
    resolution_m: float,
) -> dict[str, Any]:
    """Summarise Hansen tree cover and loss inside the plot mask."""
    import rasterio

    path = paths.hansen_raster
    if not Path(path).is_file():
        return {
            "available": False,
            "reason": "hansen_gfc.tif is not present in the cache",
            "note": (
                "Hansen only flags loss on pixels with tree cover in 2000, so it "
                "cannot see non-forest changes."
            ),
        }
    try:
        with rasterio.open(path) as source:
            if source.width != plot_mask.shape[1] or source.height != plot_mask.shape[0]:
                return {
                    "available": False,
                    "reason": "Hansen raster does not match the analysis grid",
                }
            treecover = source.read(1)
            lossyear = source.read(2)
    except Exception as exc:  # pragma: no cover - corrupt raster path
        return {"available": False, "reason": "Hansen raster could not be read: %s" % exc}

    inside = np.asarray(plot_mask, dtype=bool)
    tree_valid = inside & np.isfinite(treecover) & (treecover != 255)
    loss_valid = inside & np.isfinite(lossyear) & (lossyear != 255)
    loss_values = lossyear[loss_valid].astype(np.int64)
    after_values = loss_values[
        (loss_values > 0) & (loss_values > int(plantation_year) - 2000)
    ]
    planting_values = loss_values[loss_values == int(plantation_year) - 2000]
    # A value of 0 means "no loss", so a plantation in 2000 cannot also be a
    # planting-year loss observation.  That edge case is documented.
    pixel_area_ha = (float(resolution_m) ** 2) / 10000.0
    years, counts = np.unique(after_values, return_counts=True)
    by_year = {
        str(2000 + int(year)): int(count) for year, count in zip(years.tolist(), counts.tolist())
    }
    all_years, all_counts = np.unique(
        loss_values[(loss_values > 0) & (loss_values != 255)], return_counts=True
    )
    by_year_all = {
        str(2000 + int(year)): int(count)
        for year, count in zip(all_years.tolist(), all_counts.tolist())
    }
    mean_treecover = (
        float(np.mean(treecover[tree_valid])) if np.any(tree_valid) else None
    )
    return {
        "available": True,
        "source": "hansen_gfc.tif",
        "plantation_year": int(plantation_year),
        "loss_pixels_after_planting": int(after_values.size),
        "planting_year_loss_pixels": int(planting_values.size),
        "area_ha": float(after_values.size) * pixel_area_ha,
        "area_ha_planting_year": float(planting_values.size) * pixel_area_ha,
        "by_year": by_year,
        "by_year_all": by_year_all,
        "mean_treecover2000": mean_treecover,
        "n_valid_treecover_pixels": int(np.count_nonzero(tree_valid)),
        "n_valid_lossyear_pixels": int(np.count_nonzero(loss_valid)),
        "note": (
            "Hansen only flags loss on pixels with tree cover in 2000; it cannot "
            "see non-forest changes such as new saplings on bare or agricultural "
            "land."
        ),
    }


def _season_rain(
    rain: Mapping[str, Any],
    baseline_rain: Mapping[str, Any] | None,
    baseline_year: int | None,
    cfg: Any,
) -> dict[str, Any]:
    if baseline_rain is None:
        return {
            "anomaly_diff_vs_baseline_pp": None,
            "metric": None,
            "baseline_year": None,
            "season_anomaly_pct": None,
            "baseline_anomaly_pct": None,
            "confounded": None,
        }
    season_anomaly = _optional_float(rain.get("prev_monsoon_anom_pct"))
    baseline_anomaly = _optional_float(baseline_rain.get("prev_monsoon_anom_pct"))
    metric = "prev_monsoon"
    if season_anomaly is None or baseline_anomaly is None:
        season_anomaly = _optional_float(rain.get("window_anom_pct"))
        baseline_anomaly = _optional_float(baseline_rain.get("window_anom_pct"))
        metric = "window"
    if season_anomaly is None or baseline_anomaly is None:
        return {
            "anomaly_diff_vs_baseline_pp": None,
            "metric": None,
            "baseline_year": baseline_year,
            "season_anomaly_pct": None,
            "baseline_anomaly_pct": None,
            "confounded": None,
        }
    difference = float(season_anomaly - baseline_anomaly)
    return {
        "anomaly_diff_vs_baseline_pp": difference,
        "metric": metric,
        "baseline_year": baseline_year,
        "season_anomaly_pct": float(season_anomaly),
        "baseline_anomaly_pct": float(baseline_anomaly),
        "confounded": bool(abs(difference) > float(cfg.rain_confound_pp)),
    }


def _change_values(
    baseline_values: np.ndarray,
    composite_values: np.ndarray,
    n_obs: np.ndarray,
    mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return flat row/col indices and finite change values inside ``mask``."""
    valid = (
        np.asarray(mask, dtype=bool)
        & np.isfinite(baseline_values)
        & np.isfinite(composite_values)
        & (np.asarray(n_obs) >= 1)
    )
    rows, cols = np.nonzero(valid)
    values = np.asarray(composite_values, dtype=np.float64)[rows, cols] - np.asarray(
        baseline_values, dtype=np.float64
    )[rows, cols]
    return rows.astype(np.int64), cols.astype(np.int64), values.astype(np.float64)


def _group_stats(
    rows: np.ndarray,
    cols: np.ndarray,
    values: np.ndarray,
    block_size_px: int,
) -> tuple[float | None, Any, int]:
    if values.size == 0:
        return (None, block_sufficient_stats(np.asarray([]), np.asarray([], dtype=np.int64)), 0)
    ids = block_ids(rows, cols, block_size_px)
    stats = block_sufficient_stats(values, ids)
    return (float(np.mean(values)), stats, int(stats.ids.size))


def _did_with_bootstrap(
    plot_values: np.ndarray,
    control_values: np.ndarray,
    plot_stats: Any,
    control_stats: Any,
    rng: np.random.Generator,
    cfg: Any,
) -> dict[str, Any]:
    plot_mean = float(np.mean(plot_values)) if plot_values.size else None
    control_mean = float(np.mean(control_values)) if control_values.size else None
    did = (
        float(plot_mean - control_mean)
        if plot_mean is not None and control_mean is not None
        else None
    )
    n_plot_blocks = int(plot_stats.ids.size)
    n_control_blocks = int(control_stats.ids.size)
    if n_plot_blocks < 3 or n_control_blocks < 3:
        return {
            "plot_change": plot_mean,
            "control_change": control_mean,
            "did": did,
            "draws": None,
            "se": None,
            "ci_low": None,
            "ci_high": None,
            "p_boot_gt0": None,
            "n_plot_blocks": n_plot_blocks,
            "n_control_blocks": n_control_blocks,
            "too_few_blocks": True,
        }
    draws = block_bootstrap_mean_diff(plot_stats, control_stats, int(cfg.bootstrap_n), rng)
    draws = np.asarray(draws, dtype=np.float64)
    if np.all(~np.isfinite(draws)):
        return {
            "plot_change": plot_mean,
            "control_change": control_mean,
            "did": did,
            "draws": None,
            "se": None,
            "ci_low": None,
            "ci_high": None,
            "p_boot_gt0": None,
            "n_plot_blocks": n_plot_blocks,
            "n_control_blocks": n_control_blocks,
            "too_few_blocks": True,
        }
    se = bootstrap_se(draws)
    low, high = percentile_ci(draws, float(cfg.ci_level))
    return {
        "plot_change": plot_mean,
        "control_change": control_mean,
        "did": did,
        "draws": draws,
        "se": se,
        "ci_low": low,
        "ci_high": high,
        "p_boot_gt0": prob_gt(draws, 0.0),
        "n_plot_blocks": n_plot_blocks,
        "n_control_blocks": n_control_blocks,
        "too_few_blocks": False,
    }


def _build_placebo_pool(
    codes: np.ndarray,
    baseline_ndvi: np.ndarray,
    composite_changes: Mapping[int, tuple[np.ndarray, np.ndarray, np.ndarray]],
    cfg: Any,
) -> dict[str, Any]:
    """Pre-compute arrays used by the spatial placebo search."""
    plot_mask = codes == CONTROL_CODES["plot"]
    plot_valid = plot_mask & np.isfinite(baseline_ndvi)
    plot_rows, plot_cols = np.nonzero(plot_valid)
    plot_values = np.asarray(baseline_ndvi, dtype=np.float64)[plot_rows, plot_cols]
    if plot_values.size == 0:
        return {
            "available": False,
            "reason": "the plot has no finite baseline NDVI pixels",
        }
    plot_mean = float(np.mean(plot_values))
    floor = float(cfg.control_min_feature_sd)
    plot_sd = float(max(float(np.std(plot_values)), floor))
    caliper = float(cfg.placebo_baseline_caliper_std) * plot_sd

    selected = codes == CONTROL_CODES["selected"]
    candidate = (codes == CONTROL_CODES["selected"]) | (codes == CONTROL_CODES["candidate"])
    finite_baseline = np.isfinite(baseline_ndvi)
    usable = candidate & finite_baseline
    # Require at least one season of finite change data somewhere in the pool.
    any_change = np.zeros(codes.shape, dtype=bool)
    for rows, cols, _ in composite_changes.values():
        any_change[rows, cols] = True
    usable &= any_change
    return {
        "available": True,
        "plot_mask": plot_mask,
        "plot_rows": plot_rows,
        "plot_cols": plot_cols,
        "plot_mean": plot_mean,
        "plot_sd": plot_sd,
        "caliper": caliper,
        "usable": usable,
        "selected": selected,
    }


def _placebo_percentile(values: np.ndarray, observed: float | None) -> float | None:
    """Percentile (0-100) of the observed value in the placebo distribution.

    Defined as ``100 * share(values <= observed)``.  It is a descriptive
    calibration position, not a p-value.
    """
    array = np.asarray(values, dtype=np.float64)
    array = array[np.isfinite(array)]
    if observed is None or array.size == 0 or not math.isfinite(float(observed)):
        return None
    return float(100.0 * np.mean(array <= float(observed)))


def _placebo_season_stats(
    values: np.ndarray,
    observed: float | None,
    *,
    minimum: int = PLACEBO_MIN_USED,
) -> dict[str, Any]:
    values = np.asarray(values, dtype=np.float64)
    values = values[np.isfinite(values)]
    result: dict[str, Any] = {
        "available": bool(values.size >= int(minimum)),
        "reason": (
            None
            if values.size >= int(minimum)
            else "fewer than %d accepted pseudo-plots" % int(minimum)
        ),
        "n_used": int(values.size),
        "p_two_sided": None,
        "sd": None,
        "robust": robust_summary(values),
        "observed_percentile_in_placebo": _placebo_percentile(values, observed),
    }
    if values.size >= int(minimum):
        p_value = None
        if observed is not None and math.isfinite(float(observed)):
            extreme = int(np.count_nonzero(np.abs(values) >= abs(float(observed))))
            p_value = float((1 + extreme) / (1 + values.size))
        result["p_two_sided"] = p_value
        if values.size > 1:
            result["sd"] = float(np.std(values, ddof=1))
    return result


def _placebo_search(
    pool: Mapping[str, Any],
    codes: np.ndarray,
    baseline_ndvi: np.ndarray,
    composite_changes: Mapping[int, tuple[np.ndarray, np.ndarray, np.ndarray]],
    season_order: Sequence[int],
    observed_did: Mapping[int, float | None],
    cfg: Any,
    rng: np.random.Generator,
    *,
    baseline_bsi: np.ndarray | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Translate the plot pixel set and collect placebo DiD values.

    ``baseline_bsi`` is optional and only used for Addendum A's tight subset;
    the original positional call signature remains valid.
    """
    tight_calipers = {
        "ndvi_abs": float(getattr(cfg, "placebo_tight_ndvi_abs", 0.05)),
        "bsi_abs": float(getattr(cfg, "placebo_tight_bsi_abs", 0.03)),
    }
    if not pool.get("available"):
        return [], {
            "available": False,
            "reason": pool.get("reason", "placebo unavailable"),
            "seasons": {},
            "tight_calipers": tight_calipers,
            "n_tight": 0,
        }
    plot_rows = np.asarray(pool["plot_rows"], dtype=np.int64)
    plot_cols = np.asarray(pool["plot_cols"], dtype=np.int64)
    plot_mask = np.asarray(pool["plot_mask"], dtype=bool)
    usable = np.asarray(pool["usable"], dtype=bool)
    selected = np.asarray(pool["selected"], dtype=bool)
    height, width = codes.shape
    resolution = float(getattr(cfg, "resolution_m", 10.0))
    ring_px = int(math.ceil(float(cfg.control_outer_m) / max(resolution, 1e-9)))

    control_rows, control_cols = np.nonzero(selected)
    control_flat = control_rows.astype(np.int64) * width + control_cols.astype(np.int64)
    # Stable ordering makes the per-pseudo exclusion deterministic.
    order = np.argsort(control_flat, kind="stable")
    control_flat = control_flat[order]

    # Pre-compute per-season change values aligned with the control pixels.
    control_change_by_season: dict[int, np.ndarray] = {}
    for year in season_order:
        rows, cols, values = composite_changes[year]
        flat = rows.astype(np.int64) * width + cols.astype(np.int64)
        lookup = np.full(height * width, np.nan, dtype=np.float64)
        lookup[flat] = values
        control_change_by_season[year] = lookup[control_flat]

    accepted, attempts = translation_placements(
        plot_rows,
        plot_cols,
        plot_mask,
        usable,
        control_flat,
        height=height,
        width=width,
        ring_px=ring_px,
        plot_mean=float(pool["plot_mean"]),
        caliper=float(pool["caliper"]),
        minimum_fraction=float(cfg.placebo_inside_fraction),
        target=int(cfg.placebo_n),
        rng=rng,
        baseline_ndvi=baseline_ndvi,
        baseline_bsi=baseline_bsi,
    )

    tight_ids: set[str] = set()
    if baseline_bsi is not None:
        ndvi_values = np.asarray(baseline_ndvi, dtype=np.float64)
        bsi_values = np.asarray(baseline_bsi, dtype=np.float64)
        plot_valid = plot_mask & np.isfinite(ndvi_values) & np.isfinite(bsi_values)
        plot_bsi_values = bsi_values[plot_valid]
        if plot_bsi_values.size:
            plot_bsi_mean = float(np.mean(plot_bsi_values))
            for index, item in enumerate(accepted, start=1):
                rows = item["rows"]
                cols = item["cols"]
                pseudo_ndvi = ndvi_values[rows, cols]
                pseudo_bsi = bsi_values[rows, cols]
                if not (np.all(np.isfinite(pseudo_ndvi)) and np.all(np.isfinite(pseudo_bsi))):
                    continue
                if (
                    abs(float(np.mean(pseudo_ndvi)) - float(pool["plot_mean"]))
                    <= tight_calipers["ndvi_abs"]
                    and abs(float(np.mean(pseudo_bsi)) - plot_bsi_mean)
                    <= tight_calipers["bsi_abs"]
                ):
                    tight_ids.add("placebo_%04d" % index)

    placebo_rows: list[dict[str, Any]] = []
    season_stats: dict[str, Any] = {}
    for index, item in enumerate(accepted, start=1):
        rows = item["rows"]
        cols = item["cols"]
        keep_control = item["keep_control"]
        for year in season_order:
            change_rows, change_cols, change_values = composite_changes[year]
            pseudo_lookup = np.full(height * width, np.nan, dtype=np.float64)
            pseudo_lookup[change_rows.astype(np.int64) * width + change_cols.astype(np.int64)] = change_values
            pseudo_values = pseudo_lookup[item["pseudo_flat"]]
            pseudo_values = pseudo_values[np.isfinite(pseudo_values)]
            control_values = control_change_by_season[year][keep_control]
            control_values = control_values[np.isfinite(control_values)]
            if pseudo_values.size == 0 or control_values.size == 0:
                continue
            did = float(np.mean(pseudo_values) - np.mean(control_values))
            if not math.isfinite(did):
                continue
            placebo_rows.append(
                {
                    "pseudo_plot_id": "placebo_%04d" % index,
                    "offset_row": int(item["offset_row"]),
                    "offset_col": int(item["offset_col"]),
                    "season_year": int(year),
                    "did": did,
                }
            )

    for year in season_order:
        values = np.asarray(
            [row["did"] for row in placebo_rows if row["season_year"] == year],
            dtype=np.float64,
        )
        observed = observed_did.get(year)
        stats = _placebo_season_stats(values, observed)
        tight_values = np.asarray(
            [
                row["did"]
                for row in placebo_rows
                if row["season_year"] == year
                and row["pseudo_plot_id"] in tight_ids
            ],
            dtype=np.float64,
        )
        tight = _placebo_season_stats(tight_values, observed)
        tight["calipers"] = dict(tight_calipers)
        stats["tight"] = tight
        season_stats[str(year)] = stats
    summary = {
        "available": bool(accepted),
        "reason": None if accepted else "no pseudo-plots satisfied the constraints",
        "method": "spatial_translation_randomisation",
        "attempts": int(attempts),
        "n_accepted": int(len(accepted)),
        "inside_fraction_min": float(cfg.placebo_inside_fraction),
        "baseline_caliper_std": float(cfg.placebo_baseline_caliper_std),
        "tight_calipers": tight_calipers,
        "n_tight": int(len(tight_ids)),
        "seasons": season_stats,
    }
    return placebo_rows, summary


def _pretrend(
    paths: Any,
    cfg: Any,
    plot: Any,
    baseline_features: Mapping[str, np.ndarray],
    codes: np.ndarray,
    rng: np.random.Generator,
    baseline_rain: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    seasons = baseline_seasons(
        plot.plantation_start_date,
        int(cfg.baseline_years),
        cfg.seasonal_window,
    )
    if len(seasons) < 2:
        return {
            "available": False,
            "reason": "fewer than 2 baseline seasons",
            "n_baseline_seasons": len(seasons),
        }
    first = seasons[0]
    last = seasons[-1]
    composite_dir = Path(paths["analysis_dir"]) / "composites"
    first_path = composite_dir / ("season_%d.tif" % int(first["year"]))
    last_path = composite_dir / ("season_%d.tif" % int(last["year"]))
    if not first_path.is_file() or not last_path.is_file():
        return {
            "available": False,
            "reason": "baseline season composite is missing",
            "n_baseline_seasons": len(seasons),
        }
    first_data = _read_composite(first_path)
    last_data = _read_composite(last_path)
    valid = (
        np.isfinite(first_data["ndvi"])
        & np.isfinite(last_data["ndvi"])
        & (first_data["n_obs"] >= 1)
        & (last_data["n_obs"] >= 1)
    )
    change = np.where(valid, last_data["ndvi"] - first_data["ndvi"], np.nan)
    plot_mask = codes == CONTROL_CODES["plot"]
    control_mask = codes == CONTROL_CODES["selected"]
    plot_rows, plot_cols = np.nonzero(plot_mask & np.isfinite(change))
    control_rows, control_cols = np.nonzero(control_mask & np.isfinite(change))
    plot_values = change[plot_rows, plot_cols]
    control_values = change[control_rows, control_cols]
    plot_mean, plot_stats, n_plot_blocks = _group_stats(
        plot_rows, plot_cols, plot_values, int(cfg.block_size_px)
    )
    control_mean, control_stats, n_control_blocks = _group_stats(
        control_rows, control_cols, control_values, int(cfg.block_size_px)
    )
    result = {
        "available": True,
        "first_season_year": int(first["year"]),
        "last_season_year": int(last["year"]),
        "n_baseline_seasons": len(seasons),
        "plot_change": plot_mean,
        "control_change": control_mean,
        "did": (
            float(plot_mean - control_mean)
            if plot_mean is not None and control_mean is not None
            else None
        ),
        "n_plot_blocks": int(n_plot_blocks),
        "n_control_blocks": int(n_control_blocks),
        "se": None,
        "ci_low": None,
        "ci_high": None,
        "p_boot_gt0": None,
        "violation": None,
        "draws": None,
    }
    if n_plot_blocks < 3 or n_control_blocks < 3:
        result["available"] = False
        result["reason"] = "too few spatial blocks"
        return result
    draws = block_bootstrap_mean_diff(plot_stats, control_stats, int(cfg.bootstrap_n), rng)
    draws = np.asarray(draws, dtype=np.float64)
    finite = draws[np.isfinite(draws)]
    if finite.size == 0:
        result["available"] = False
        result["reason"] = "bootstrap produced no finite draws"
        return result
    low, high = percentile_ci(draws, float(cfg.ci_level))
    result.update(
        {
            "se": bootstrap_se(draws),
            "ci_low": low,
            "ci_high": high,
            "p_boot_gt0": prob_gt(draws, 0.0),
            "violation": bool(low > 0.0 or high < 0.0),
            "draws": draws,
        }
    )
    return result


def run_inference(
    paths: Any,
    cfg: Any,
    plot: Any,
    *,
    analysis_dir: str | Path,
    baseline_features: Mapping[str, np.ndarray],
    rng: np.random.Generator | None = None,
) -> dict[str, Any]:
    """Compute seasonal DiD rows, bootstrap draws, placebo and pre-trend."""
    analysis_dir = Path(analysis_dir)
    codes = read_control_codes(analysis_dir / "control" / "control_pixels.tif")
    baseline_ndvi = np.asarray(baseline_features["ndvi"], dtype=np.float64)
    baseline_bsi = np.asarray(baseline_features["bsi"], dtype=np.float64)
    plot_mask = codes == CONTROL_CODES["plot"]
    control_mask = codes == CONTROL_CODES["selected"]
    # The placebo pool spans every usable ring candidate, not just the
    # matched control pixels used for the observed DiD.
    placebo_mask = (codes == CONTROL_CODES["selected"]) | (
        codes == CONTROL_CODES["candidate"]
    )

    if rng is None:
        rng = np.random.default_rng(int(cfg.bootstrap_seed))

    rain_table = read_rainfall(paths)
    baseline_season_list = baseline_seasons(
        plot.plantation_start_date,
        int(cfg.baseline_years),
        cfg.seasonal_window,
    )
    baseline_rain_by_season = {
        int(season["year"]): rainfall_for_season(rain_table, cfg, season)
        for season in baseline_season_list
    }
    if baseline_season_list:
        reference_baseline = baseline_season_list[-1]
        reference_year = int(reference_baseline["year"])
        reference_rain = baseline_rain_by_season[reference_year]
    else:
        reference_year = None
        reference_rain = None

    post_seasons = [
        season
        for season in audit_seasons(
            plot.plantation_start_date,
            plot.audit_end_date,
            cfg.seasonal_window,
            float(cfg.canopy_closure_year),
        )
    ]
    warnings: list[str] = []
    composite_changes: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    season_inputs: list[dict[str, Any]] = []
    for season in post_seasons:
        year = int(season["year"])
        if not season.get("complete"):
            warnings.append("Season %d is incomplete and was excluded from inference." % year)
            continue
        path = analysis_dir / "composites" / ("season_%d.tif" % year)
        if not path.is_file():
            warnings.append("Season %d has no composite and was excluded from inference." % year)
            continue
        composite = _read_composite(path)
        plot_rows, plot_cols, plot_values = _change_values(
            baseline_ndvi, composite["ndvi"], composite["n_obs"], plot_mask
        )
        control_rows, control_cols, control_values = _change_values(
            baseline_ndvi, composite["ndvi"], composite["n_obs"], control_mask
        )
        pool_rows, pool_cols, pool_values = _change_values(
            baseline_ndvi, composite["ndvi"], composite["n_obs"], placebo_mask
        )
        bsi_plot_rows, bsi_plot_cols, bsi_plot_values = _change_values(
            baseline_bsi, composite["bsi"], composite["n_obs"], plot_mask
        )
        bsi_control_rows, bsi_control_cols, bsi_control_values = _change_values(
            baseline_bsi, composite["bsi"], composite["n_obs"], control_mask
        )
        # The placebo needs every season's pixel changes aligned by pixel.
        # Include all ring candidates so pseudo-plots are not restricted to
        # the sparse matched-control subset.
        composite_changes[year] = (
            np.concatenate([plot_rows, pool_rows]),
            np.concatenate([plot_cols, pool_cols]),
            np.concatenate([plot_values, pool_values]),
        )
        season_inputs.append(
            {
                "season": season,
                "year": year,
                "plot_rows": plot_rows,
                "plot_cols": plot_cols,
                "plot_values": plot_values,
                "control_rows": control_rows,
                "control_cols": control_cols,
                "control_values": control_values,
                "bsi_plot_values": bsi_plot_values,
                "bsi_control_values": bsi_control_values,
                "bsi_plot_rows": bsi_plot_rows,
                "bsi_plot_cols": bsi_plot_cols,
                "bsi_control_rows": bsi_control_rows,
                "bsi_control_cols": bsi_control_cols,
                "rain": rainfall_for_season(rain_table, cfg, season),
            }
        )

    rows: list[dict[str, Any]] = []
    season_details: dict[int, dict[str, Any]] = {}
    season_draws: dict[int, dict[str, np.ndarray]] = {}
    observed_did: dict[int, float | None] = {}
    for item in season_inputs:
        year = int(item["year"])
        plot_mean, plot_stats, n_plot_blocks = _group_stats(
            item["plot_rows"], item["plot_cols"], item["plot_values"], int(cfg.block_size_px)
        )
        control_mean, control_stats, n_control_blocks = _group_stats(
            item["control_rows"],
            item["control_cols"],
            item["control_values"],
            int(cfg.block_size_px),
        )
        ndvi = _did_with_bootstrap(
            item["plot_values"],
            item["control_values"],
            plot_stats,
            control_stats,
            rng,
            cfg,
        )
        _, bsi_plot_stats, _ = _group_stats(
            item["bsi_plot_rows"],
            item["bsi_plot_cols"],
            item["bsi_plot_values"],
            int(cfg.block_size_px),
        )
        _, bsi_control_stats, _ = _group_stats(
            item["bsi_control_rows"],
            item["bsi_control_cols"],
            item["bsi_control_values"],
            int(cfg.block_size_px),
        )
        bsi = _did_with_bootstrap(
            item["bsi_plot_values"],
            item["bsi_control_values"],
            bsi_plot_stats,
            bsi_control_stats,
            rng,
            cfg,
        )
        if ndvi["too_few_blocks"] and item["plot_values"].size and item["control_values"].size:
            warnings.append(
                "too few spatial blocks for season %d (plot=%d, control=%d); "
                "CI/SE/p are null." % (year, ndvi["n_plot_blocks"], ndvi["n_control_blocks"])
            )
        rain = _season_rain(item["rain"], reference_rain, reference_year, cfg)
        row = {
            "plot_id": plot.plot_id,
            "season_year": year,
            "years_since_planting": item["season"].get("years_since_planting"),
            "phase_mode": item["season"].get("phase_mode"),
            "n_plot_pixels": int(item["plot_values"].size),
            "n_control_pixels": int(item["control_values"].size),
            "n_plot_blocks": int(ndvi["n_plot_blocks"]),
            "n_control_blocks": int(ndvi["n_control_blocks"]),
            "plot_change": ndvi["plot_change"],
            "control_change": ndvi["control_change"],
            "did": ndvi["did"],
            "se": ndvi["se"],
            "ci_low": ndvi["ci_low"],
            "ci_high": ndvi["ci_high"],
            "p_boot_gt0": ndvi["p_boot_gt0"],
            "bsi_did": bsi["did"],
            "bsi_ci_low": bsi["ci_low"],
            "bsi_ci_high": bsi["ci_high"],
            "mde_80": mde(ndvi["se"], float(cfg.mde_multiplier)),
            "placebo_n_used": None,
            "placebo_p": None,
            "rain_anom_diff_pp": rain["anomaly_diff_vs_baseline_pp"],
            "rain_confounded": rain["confounded"],
            "_rain": rain,
        }
        rows.append(row)
        observed_did[year] = ndvi["did"]
        season_details[year] = {
            "rain": rain,
            "ndvi": ndvi,
            "bsi": bsi,
            "season": item["season"],
        }
        if ndvi["draws"] is not None:
            season_draws[year] = {
                "ndvi": ndvi["draws"],
                "bsi": bsi["draws"] if bsi["draws"] is not None else np.full(len(ndvi["draws"]), np.nan),
            }

    season_order = [int(item["year"]) for item in season_inputs]
    pool = _build_placebo_pool(codes, baseline_ndvi, composite_changes, cfg)
    placebo_rows, placebo_summary = _placebo_search(
        pool,
        codes,
        baseline_ndvi,
        composite_changes,
        season_order,
        observed_did,
        cfg,
        rng,
        baseline_bsi=baseline_bsi,
    )
    for row in rows:
        stats = placebo_summary.get("seasons", {}).get(str(row["season_year"]), {})
        row["placebo_n_used"] = stats.get("n_used")
        row["placebo_p"] = stats.get("p_two_sided")

    pretrend = _pretrend(
        {"analysis_dir": analysis_dir},
        cfg,
        plot,
        baseline_features,
        codes,
        rng,
        baseline_rain_by_season,
    )
    pretrend.pop("draws", None)

    # Public row dicts (no private keys) for CSV and the audit result.
    public_rows = []
    for row in rows:
        public_rows.append({key: row[key] for key in DID_COLUMNS})
    audit_season_rows = []
    for row in rows:
        item = {key: row[key] for key in DID_COLUMNS}
        item["rain"] = row["_rain"]
        audit_season_rows.append(item)

    inference_warnings = list(warnings)
    if pretrend.get("available") and pretrend.get("violation"):
        inference_warnings.append(
            "pre-trend violation: the baseline-season DiD confidence interval excludes zero."
        )
    if any(
        stats.get("available") is False
        for stats in (placebo_summary.get("seasons") or {}).values()
    ):
        inference_warnings.append(
            "spatial placebo is unavailable for at least one season (fewer than %d "
            "accepted pseudo-plots)." % PLACEBO_MIN_USED
        )

    audit_section = {
        "method": "seasonal_composite_did_spatial_block_bootstrap",
        "metric": "ndvi",
        "ci_level": float(cfg.ci_level),
        "n_boot": int(cfg.bootstrap_n),
        "seed": int(cfg.bootstrap_seed),
        "block_size_px": int(cfg.block_size_px),
        "seasons": audit_season_rows,
        "pretrend": pretrend,
        "placebo": placebo_summary,
        "rainfall_adjustment": "none: control differencing; confounding flags only",
        "warnings": inference_warnings,
    }
    return {
        "rows": public_rows,
        "placebo_rows": placebo_rows,
        "audit_section": audit_section,
        "season_details": season_details,
        "season_draws": season_draws,
        "season_order": season_order,
        "pretrend": pretrend,
        "warnings": inference_warnings,
        "reference_baseline_year": reference_year,
    }


PLACEBO_SUMMARY_FILE = "inference/placebo_summary.json"


def build_placebo_summary(
    inference_result: Mapping[str, Any],
    cfg: Any,
) -> dict[str, Any]:
    """Assemble Addendum A's robust placebo calibration summary.

    The summary is additive: it reads the already-accepted placements and does
    not consume randomness, so the Phase 3 CSV outputs are unchanged.
    """
    audit = inference_result.get("audit_section") or {}
    placebo = audit.get("placebo") or {}
    seasons: dict[str, Any] = {}
    for row in inference_result.get("rows") or []:
        year = str(int(row.get("season_year")))
        stats = (placebo.get("seasons") or {}).get(year) or {}
        tight = stats.get("tight") or {}
        seasons[year] = {
            "season_year": int(row.get("season_year")),
            "observed_did": _optional_float(row.get("did")),
            "available": bool(stats.get("available")),
            "n_used": stats.get("n_used"),
            "empirical_p_two_sided": stats.get("p_two_sided"),
            "observed_percentile_in_placebo": stats.get(
                "observed_percentile_in_placebo"
            ),
            "robust": stats.get("robust") or robust_summary([]),
            "tight": {
                "available": bool(tight.get("available")),
                "n_used": tight.get("n_used"),
                "empirical_p_two_sided": tight.get("p_two_sided"),
                "observed_percentile_in_placebo": tight.get(
                    "observed_percentile_in_placebo"
                ),
                "robust": tight.get("robust") or robust_summary([]),
            },
        }
    return {
        "method": str(placebo.get("method") or "spatial_translation_randomisation"),
        "available": bool(placebo.get("available")),
        "n_accepted": placebo.get("n_accepted"),
        "n_tight": placebo.get("n_tight"),
        "tight_calipers": placebo.get("tight_calipers")
        or {
            "ndvi_abs": float(getattr(cfg, "placebo_tight_ndvi_abs", 0.05)),
            "bsi_abs": float(getattr(cfg, "placebo_tight_bsi_abs", 0.03)),
        },
        "seasons": seasons,
        "definitions": {
            "observed_percentile_in_placebo": (
                "100 * share of accepted placebo DiD values at or below the "
                "observed DiD; 0-100 descriptive scale."
            ),
            "mad": "unscaled median absolute deviation.",
            "tight": (
                "Subset of the main accepted placements whose pseudo-plot mean "
                "baseline NDVI and BSI are also within the absolute tight "
                "calipers."
            ),
        },
        "notes": [
            "Robust statistics describe the placebo distribution; they do not "
            "replace the empirical two-sided p-value.",
            "The tight subset is a calibration diagnostic and is not used to "
            "change the observed estimate.",
        ],
    }


def write_placebo_summary(
    path: str | Path,
    inference_result: Mapping[str, Any],
    cfg: Any,
) -> dict[str, Any]:
    """Write ``inference/placebo_summary.json`` atomically."""
    from .cache import write_json_atomic

    payload = build_placebo_summary(inference_result, cfg)
    write_json_atomic(Path(path), payload)
    return payload


def write_did_seasons(path: str | Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """Write ``series/did_seasons.csv`` with the Phase 3 column contract."""
    formatted = []
    for row in rows:
        item = dict(row)
        for key in (
            "years_since_planting",
            "plot_change",
            "control_change",
            "did",
            "se",
            "ci_low",
            "ci_high",
            "p_boot_gt0",
            "bsi_did",
            "bsi_ci_low",
            "bsi_ci_high",
            "mde_80",
            "placebo_p",
            "rain_anom_diff_pp",
        ):
            item[key] = _fmt(row.get(key))
        for key in (
            "season_year",
            "n_plot_pixels",
            "n_control_pixels",
            "n_plot_blocks",
            "n_control_blocks",
            "placebo_n_used",
        ):
            value = row.get(key)
            item[key] = "" if value is None else str(int(value))
        confounded = row.get("rain_confounded")
        item["rain_confounded"] = (
            "" if confounded is None else ("true" if bool(confounded) else "false")
        )
        formatted.append(item)
    _write_csv(Path(path), DID_COLUMNS, formatted)


def write_placebo_dids(path: str | Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """Write ``series/placebo_dids.csv``."""
    formatted = []
    for row in rows:
        item = dict(row)
        item["offset_row"] = str(int(row["offset_row"]))
        item["offset_col"] = str(int(row["offset_col"]))
        item["season_year"] = str(int(row["season_year"]))
        item["did"] = _fmt(row.get("did"))
        formatted.append(item)
    _write_csv(Path(path), PLACEBO_COLUMNS, formatted)


__all__ = [
    "DID_COLUMNS",
    "InferenceError",
    "PLACEBO_MIN_USED",
    "PLACEBO_SUMMARY_FILE",
    "build_placebo_summary",
    "read_control_codes",
    "read_hansen_context",
    "run_inference",
    "write_did_seasons",
    "write_placebo_dids",
    "write_placebo_summary",
]
