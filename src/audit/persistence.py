"""Phase 3 persistence tests on the seasonal DiD series.

Every statistic that needs an interval uses the *same* bootstrap draws as the
seasonal inference, so the trend slope interval, decline probabilities and the
changepoint are all conditioned on one resampling scheme.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .cache import write_json_atomic
from .stats import (
    mann_kendall,
    percentile_ci,
    prob_gt,
    single_changepoint,
    theil_sen,
)

PERSISTENCE_FILE = "persistence/persistence.json"


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _series_rows(
    rows: Sequence[Mapping[str, Any]],
    season_draws: Mapping[int, Mapping[str, np.ndarray]],
) -> list[dict[str, Any]]:
    output = []
    for row in rows:
        did = _finite(row.get("did"))
        x_value = _finite(row.get("years_since_planting"))
        if did is None or x_value is None:
            continue
        year = int(row["season_year"])
        output.append(
            {
                "season_year": year,
                "years_since_planting": x_value,
                "phase_mode": row.get("phase_mode"),
                "did": did,
                "ci_low": _finite(row.get("ci_low")),
                "ci_high": _finite(row.get("ci_high")),
                "stationary_positive": bool(
                    _finite(row.get("ci_low")) is not None and float(row["ci_low"]) > 0.0
                ),
                "has_draws": year in season_draws and season_draws[year].get("ndvi") is not None,
            }
        )
    output.sort(key=lambda item: item["season_year"])
    return output


def _trend(
    series: Sequence[Mapping[str, Any]],
    season_draws: Mapping[int, Mapping[str, np.ndarray]],
    cfg: Any,
) -> dict[str, Any]:
    minimum = int(cfg.min_post_seasons_trend)
    if len(series) < minimum:
        return {
            "available": False,
            "reason": "fewer than %d complete post-planting seasons" % minimum,
            "n_seasons": len(series),
            "min_post_seasons_trend": minimum,
        }
    x_values = np.asarray([item["years_since_planting"] for item in series], dtype=np.float64)
    y_values = np.asarray([item["did"] for item in series], dtype=np.float64)
    slope, intercept = theil_sen(x_values, y_values)
    mk = mann_kendall(y_values)
    result: dict[str, Any] = {
        "available": True,
        "reason": None,
        "n_seasons": len(series),
        "min_post_seasons_trend": minimum,
        "slope_per_year": slope,
        "intercept": intercept,
        "slope_ci_low": None,
        "slope_ci_high": None,
        "mk_S": float(mk.S),
        "mk_tau": float(mk.tau),
        "mk_p": float(mk.p),
        "mk_method": mk.method,
    }
    years = [item["season_year"] for item in series]
    if not all(year in season_draws for year in years):
        result["slope_ci_reason"] = "not every trend season has bootstrap draws"
        return result
    draw_arrays = [np.asarray(season_draws[year]["ndvi"], dtype=np.float64) for year in years]
    if len({array.size for array in draw_arrays}) != 1:
        result["slope_ci_reason"] = "bootstrap draw lengths differ across seasons"
        return result
    matrix = np.column_stack(draw_arrays)
    slopes = np.asarray(
        [theil_sen(x_values, matrix[index, :])[0] for index in range(matrix.shape[0])],
        dtype=np.float64,
    )
    slopes = slopes[np.isfinite(slopes)]
    if slopes.size:
        low, high = percentile_ci(slopes, float(cfg.ci_level))
        result["slope_ci_low"] = low
        result["slope_ci_high"] = high
    return result


def _declines(
    series: Sequence[Mapping[str, Any]],
    season_draws: Mapping[int, Mapping[str, np.ndarray]],
    cfg: Any,
) -> list[dict[str, Any]]:
    threshold = float(cfg.drop_threshold_ndvi)
    required_probability = float(cfg.drop_probability)
    candidates: list[dict[str, Any]] = []
    for index in range(1, len(series)):
        earlier = series[:index]
        current = series[index]
        finite_earlier = [item for item in earlier if _finite(item.get("did")) is not None]
        if not finite_earlier:
            continue
        best = max(finite_earlier, key=lambda item: float(item["did"]))
        drop = float(best["did"]) - float(current["did"])
        p_drop = None
        earlier_years = [int(item["season_year"]) for item in earlier]
        if (
            all(year in season_draws for year in earlier_years)
            and int(current["season_year"]) in season_draws
        ):
            arrays = [
                np.asarray(season_draws[year]["ndvi"], dtype=np.float64)
                for year in earlier_years
            ]
            if len({array.size for array in arrays}) == 1:
                current_draws = np.asarray(
                    season_draws[int(current["season_year"])]["ndvi"], dtype=np.float64
                )
                if current_draws.size == arrays[0].size:
                    earlier_best = np.maximum.reduce(arrays)
                    p_drop = prob_gt(earlier_best - current_draws, 0.0)
        flagged = bool(
            drop >= threshold and p_drop is not None and float(p_drop) >= required_probability
        )
        candidates.append(
            {
                "from_year": int(best["season_year"]),
                "to_year": int(current["season_year"]),
                "drop": drop,
                "p_drop": p_drop,
                "flagged": flagged,
            }
        )
    return candidates


def build_persistence(
    paths: Any,
    cfg: Any,
    plot: Any,
    *,
    analysis_dir: str | Path,
    inference_result: Mapping[str, Any],
    rng: np.random.Generator,
    plot_mask: np.ndarray,
) -> dict[str, Any]:
    """Build and write ``persistence/persistence.json``."""
    from .inference import read_hansen_context

    analysis_dir = Path(analysis_dir)
    rows = list(inference_result.get("rows") or [])
    season_draws = dict(inference_result.get("season_draws") or {})
    series = _series_rows(rows, season_draws)

    notes = [
        "Spatial autocorrelation is only partly handled by the 50 m blocks.",
        "A handful of post-planting seasons gives weak trend tests; the Theil-Sen "
        "slope and Mann-Kendall p-value are descriptive evidence, not a verdict.",
        "No sapling-level or canopy claim is made.",
    ]
    if not series:
        trend = {
            "available": False,
            "reason": "no complete post-planting season had a finite DiD",
        }
        sustained_share = None
        positive_share = None
    else:
        trend = _trend(series, season_draws, cfg)
        sustained_share = float(
            sum(1 for item in series if item.get("stationary_positive")) / len(series)
        )
        positive_share = float(
            sum(1 for item in series if float(item["did"]) > 0.0) / len(series)
        )

    declines = _declines(series, season_draws, cfg) if series else []

    if len(series) >= 5:
        changepoint_result = single_changepoint(
            np.asarray([item["did"] for item in series], dtype=np.float64),
            rng,
            int(cfg.bootstrap_n),
        )
    else:
        changepoint_result = None
    if changepoint_result is None:
        changepoint = {
            "available": False,
            "reason": "fewer than 5 post-planting seasons",
        }
    else:
        changepoint = {
            "available": True,
            "index": int(changepoint_result.index),
            "split_year": int(series[changepoint_result.index]["season_year"]),
            "shift": float(changepoint_result.shift),
            "p": float(changepoint_result.p),
            "method": "single_changepoint_sse_permutation",
        }

    hansen = read_hansen_context(
        paths,
        np.asarray(plot_mask, dtype=bool),
        int(plot.plantation_start_date.year),
        float(getattr(cfg, "resolution_m", 10.0)),
    )

    payload = {
        "available": bool(series),
        "reason": None if series else "no complete post-planting season had a finite DiD",
        "series": series,
        "trend": trend,
        "sustained_share": sustained_share,
        "positive_share": positive_share,
        "declines": declines,
        "changepoint": changepoint,
        "hansen": hansen,
        "config": {
            "min_post_seasons_trend": int(cfg.min_post_seasons_trend),
            "drop_threshold_ndvi": float(cfg.drop_threshold_ndvi),
            "drop_probability": float(cfg.drop_probability),
        },
        "notes": notes,
    }
    write_json_atomic(analysis_dir / PERSISTENCE_FILE, payload)
    return payload


__all__ = ["PERSISTENCE_FILE", "build_persistence"]
