"""Pure-NumPy statistical helpers for Phase 3 inference.

The module deliberately depends only on NumPy and the standard library.  No
SciPy, statsmodels, ruptures or pymannkendall.  Every stochastic function takes
an explicit ``numpy.random.Generator`` so the caller owns the seed and the
whole phase is deterministic.
"""

from __future__ import annotations

import math
from itertools import permutations
from typing import Any, NamedTuple, Sequence

import numpy as np

BOOTSTRAP_CHUNK_DRAWS = 512


class BlockStats(NamedTuple):
    """Per-block sufficient statistics over finite pixels only."""

    ids: np.ndarray
    sums: np.ndarray
    counts: np.ndarray


class MannKendallResult(NamedTuple):
    """Mann-Kendall trend test result."""

    S: float
    tau: float
    p: float
    method: str


class ChangepointResult(NamedTuple):
    """Single changepoint result.  ``index`` is the first index after the split."""

    index: int
    shift: float
    p: float


def _as_int_array(values: Any, name: str) -> np.ndarray:
    array = np.asarray(values)
    if array.dtype == bool:
        raise ValueError("%s must be an integer array, not boolean." % name)
    try:
        numeric = array.astype(np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("%s must be integer-like." % name) from exc
    if np.any(~np.isfinite(numeric)):
        raise ValueError("%s must contain finite integer values." % name)
    rounded = np.rint(numeric)
    if np.any(np.abs(numeric - rounded) > 1e-9):
        raise ValueError("%s must contain integer values." % name)
    integers = rounded.astype(np.int64)
    if np.any(integers < 0):
        raise ValueError("%s must be non-negative." % name)
    return integers


def block_ids(rows: Any, cols: Any, block_size: int) -> np.ndarray:
    """Return one packed integer block id per pixel.

    Blocks are aligned to the grid origin, so pixel ``(r, c)`` belongs to
    block ``(r // block_size, c // block_size)``.  The two block coordinates are
    packed into one signed 64-bit integer as ``(block_row << 32) | block_col``;
    this stays stable when different subsets of the grid are passed in separate
    calls.
    """
    try:
        size = int(block_size)
    except (TypeError, ValueError) as exc:
        raise ValueError("block_size must be a positive integer.") from exc
    if isinstance(block_size, bool) or size != block_size or size <= 0:
        raise ValueError("block_size must be a positive integer.")
    row_array = _as_int_array(rows, "rows")
    col_array = _as_int_array(cols, "cols")
    if row_array.shape != col_array.shape:
        raise ValueError("rows and cols must have the same shape.")
    block_rows = row_array // size
    block_cols = col_array // size
    if np.any(block_cols >= (1 << 32)) or np.any(block_rows >= (1 << 31)):
        raise ValueError("Block index is too large to pack into int64.")
    packed = (block_rows.astype(np.int64) << np.int64(32)) | block_cols.astype(np.int64)
    return packed


def block_sufficient_stats(values: Any, block_ids_value: Any) -> BlockStats:
    """Return ``(ids, sums, counts)`` per block over finite values only.

    Blocks with no finite value are omitted.  Results are sorted by block id so
    the output is deterministic.
    """
    values_array = np.asarray(values, dtype=np.float64).ravel()
    ids_array = np.asarray(block_ids_value).ravel()
    if values_array.size != ids_array.size:
        raise ValueError("values and block_ids must have the same number of elements.")
    finite = np.isfinite(values_array)
    if not np.any(finite):
        empty_ids = np.asarray([], dtype=np.int64)
        return BlockStats(empty_ids, np.asarray([], dtype=np.float64), np.asarray([], dtype=np.float64))
    finite_values = values_array[finite]
    finite_ids = ids_array[finite].astype(np.int64)
    unique_ids, inverse = np.unique(finite_ids, return_inverse=True)
    sums = np.bincount(inverse, weights=finite_values, minlength=unique_ids.size)
    counts = np.bincount(inverse, minlength=unique_ids.size).astype(np.float64)
    return BlockStats(unique_ids.astype(np.int64), sums.astype(np.float64), counts)


def _coerce_block_stats(stats: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if isinstance(stats, BlockStats):
        sums = np.asarray(stats.sums, dtype=np.float64).ravel()
        counts = np.asarray(stats.counts, dtype=np.float64).ravel()
        ids = np.asarray(stats.ids).ravel()
    elif isinstance(stats, (tuple, list)) and len(stats) == 3:
        ids, sums, counts = stats
        ids = np.asarray(ids).ravel()
        sums = np.asarray(sums, dtype=np.float64).ravel()
        counts = np.asarray(counts, dtype=np.float64).ravel()
    elif isinstance(stats, (tuple, list)) and len(stats) == 2:
        sums, counts = stats
        sums = np.asarray(sums, dtype=np.float64).ravel()
        counts = np.asarray(counts, dtype=np.float64).ravel()
        ids = np.arange(sums.size, dtype=np.int64)
    else:
        raise TypeError("block stats must be BlockStats, (ids, sums, counts) or (sums, counts).")
    if not (ids.size == sums.size == counts.size):
        raise ValueError("block stats arrays must have equal length.")
    good = np.isfinite(sums) & np.isfinite(counts) & (counts > 0)
    return ids[good], sums[good], counts[good]


def _resample_group(sums: np.ndarray, counts: np.ndarray, indices: np.ndarray) -> np.ndarray:
    total_counts = counts[indices].sum(axis=1)
    total_sums = sums[indices].sum(axis=1)
    out = np.full(indices.shape[0], np.nan, dtype=np.float64)
    good = total_counts > 0
    out[good] = total_sums[good] / total_counts[good]
    return out


def block_bootstrap_mean_diff(
    plot_stats: Any,
    control_stats: Any,
    n_boot: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Bootstrap ``mean_plot - mean_control`` by resampling whole blocks.

    Plot and control blocks are resampled independently with replacement.  Each
    draw's group mean is ``sum(resampled block sums) / sum(resampled block
    counts)``.  Draws are generated in small chunks so memory stays bounded.
    """
    try:
        draws = int(n_boot)
    except (TypeError, ValueError) as exc:
        raise ValueError("n_boot must be a positive integer.") from exc
    if isinstance(n_boot, bool) or draws <= 0 or draws != n_boot:
        raise ValueError("n_boot must be a positive integer.")
    if not isinstance(rng, np.random.Generator):
        raise TypeError("rng must be a numpy.random.Generator.")
    _, plot_sums, plot_counts = _coerce_block_stats(plot_stats)
    _, control_sums, control_counts = _coerce_block_stats(control_stats)
    n_plot = plot_sums.size
    n_control = control_sums.size
    if n_plot == 0 or n_control == 0:
        return np.full(draws, np.nan, dtype=np.float64)

    output = np.empty(draws, dtype=np.float64)
    for start in range(0, draws, BOOTSTRAP_CHUNK_DRAWS):
        stop = min(draws, start + BOOTSTRAP_CHUNK_DRAWS)
        size = stop - start
        plot_indices = rng.integers(0, n_plot, size=(size, n_plot))
        control_indices = rng.integers(0, n_control, size=(size, n_control))
        plot_mean = _resample_group(plot_sums, plot_counts, plot_indices)
        control_mean = _resample_group(control_sums, control_counts, control_indices)
        output[start:stop] = plot_mean - control_mean
    return output


def _finite_draws(draws: Any) -> np.ndarray:
    array = np.asarray(draws, dtype=np.float64).ravel()
    return array[np.isfinite(array)]


def percentile_ci(draws: Any, level: float) -> tuple[float, float]:
    """Return the two-sided percentile interval of ``draws`` at ``level``."""
    try:
        value = float(level)
    except (TypeError, ValueError) as exc:
        raise ValueError("level must be a number in (0, 1).") from exc
    if not 0.0 < value < 1.0:
        raise ValueError("level must be strictly between 0 and 1.")
    finite = _finite_draws(draws)
    if finite.size == 0:
        return (float("nan"), float("nan"))
    alpha = (1.0 - value) / 2.0
    low, high = np.quantile(finite, [alpha, 1.0 - alpha])
    return (float(low), float(high))


def bootstrap_se(draws: Any) -> float:
    """Sample standard deviation of the bootstrap draws."""
    finite = _finite_draws(draws)
    if finite.size < 2:
        return float("nan")
    return float(np.std(finite, ddof=1))


def prob_gt(draws: Any, threshold: float = 0.0) -> float:
    """Share of finite draws strictly greater than ``threshold``."""
    finite = _finite_draws(draws)
    if finite.size == 0:
        return float("nan")
    return float(np.mean(finite > float(threshold)))


def probability_ge(draws: Any, threshold: float) -> float:
    """Share of finite draws greater than or equal to ``threshold``."""
    finite = _finite_draws(draws)
    if finite.size == 0:
        return float("nan")
    return float(np.mean(finite >= float(threshold)))


def theil_sen(x: Any, y: Any) -> tuple[float, float]:
    """Theil-Sen slope and intercept, with tied x values skipped in slopes."""
    x_values = np.asarray(x, dtype=np.float64).ravel()
    y_values = np.asarray(y, dtype=np.float64).ravel()
    if x_values.size != y_values.size:
        raise ValueError("x and y must have the same length.")
    good = np.isfinite(x_values) & np.isfinite(y_values)
    x_values = x_values[good]
    y_values = y_values[good]
    n = x_values.size
    if n < 2:
        return (float("nan"), float("nan"))
    slopes: list[float] = []
    for i in range(n - 1):
        dx = x_values[i + 1 :] - x_values[i]
        dy = y_values[i + 1 :] - y_values[i]
        keep = dx != 0.0
        if np.any(keep):
            slopes.extend((dy[keep] / dx[keep]).tolist())
    if not slopes:
        return (float("nan"), float("nan"))
    slope = float(np.median(np.asarray(slopes, dtype=np.float64)))
    intercept = float(np.median(y_values - slope * x_values))
    return (slope, intercept)


def _sign(value: float) -> int:
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def _mann_kendall_s(values: np.ndarray) -> int:
    n = values.size
    total = 0
    for i in range(n - 1):
        total += int(np.sign(values[i + 1 :] - values[i]).sum())
    return total


def _tie_groups(values: np.ndarray) -> list[int]:
    unique, counts = np.unique(values, return_counts=True)
    return [int(count) for count in counts if int(count) > 1]


def mann_kendall(y: Any) -> MannKendallResult:
    """Mann-Kendall S, tau and two-sided p.

    ``n <= 8`` uses full permutation enumeration (exact).  ``n > 8`` uses the
    normal approximation with tie correction and a continuity correction.
    ``p`` is NaN for ``n < 3``.  ``tau`` is Kendall's tau-a.
    """
    values = np.asarray(y, dtype=np.float64).ravel()
    values = values[np.isfinite(values)]
    n = values.size
    if n < 3:
        s_value = float(_mann_kendall_s(values)) if n >= 2 else float("nan")
        return MannKendallResult(s_value, float("nan"), float("nan"), "insufficient")
    s_value = _mann_kendall_s(values)
    tau = float(s_value) / (0.5 * n * (n - 1))
    if n <= 8:
        observed = abs(s_value)
        total = 0
        at_least = 0
        for permuted in permutations(values.tolist()):
            total += 1
            if abs(_mann_kendall_s(np.asarray(permuted, dtype=np.float64))) >= observed:
                at_least += 1
        p_value = float(at_least) / float(total)
        method = "exact_permutation"
    else:
        variance = n * (n - 1) * (2 * n + 5) / 18.0
        for tie in _tie_groups(values):
            variance -= tie * (tie - 1) * (2 * tie + 5) / 18.0
        if variance <= 0:
            p_value = float("nan")
        elif s_value == 0:
            p_value = 1.0
        else:
            continuity = 1.0 if s_value > 0 else -1.0
            z_value = (s_value - continuity) / math.sqrt(variance)
            p_value = math.erfc(abs(z_value) / math.sqrt(2.0))
        method = "normal_approximation"
    return MannKendallResult(float(s_value), float(tau), float(p_value), method)


def _segment_sse(values: np.ndarray) -> np.ndarray:
    """Return ``sse[0:k]`` for every prefix length ``k`` (0..n)."""
    n = values.size
    cumulative = np.concatenate([[0.0], np.cumsum(values)])
    cumulative_sq = np.concatenate([[0.0], np.cumsum(values * values)])
    k = np.arange(n + 1, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        sse = cumulative_sq - (cumulative * cumulative) / np.where(k > 0, k, 1.0)
    sse[0] = 0.0
    sse = np.maximum(sse, 0.0)
    return sse


def _best_changepoint(values: np.ndarray, min_segment: int = 2) -> tuple[int, float, float]:
    """Return ``(index, shift, sse_reduction)`` for the best split.

    ``index`` is the first index of the second segment; both segments contain
    at least ``min_segment`` observations.
    """
    n = values.size
    if n < 2 * min_segment:
        return (-1, float("nan"), float("nan"))
    prefix = _segment_sse(values)
    total = float(prefix[n])
    best_index = -1
    best_reduction = -math.inf
    best_shift = float("nan")
    for index in range(min_segment, n - min_segment + 1):
        left_mean = np.mean(values[:index])
        right_mean = np.mean(values[index:])
        left_sse = float(np.sum((values[:index] - left_mean) ** 2))
        right_sse = float(np.sum((values[index:] - right_mean) ** 2))
        reduction = float(total - left_sse - right_sse)
        if reduction > best_reduction:
            best_reduction = reduction
            best_index = index
            best_shift = float(right_mean - left_mean)
    return (int(best_index), float(best_shift), float(best_reduction))


def single_changepoint(
    y: Any,
    rng: np.random.Generator,
    n_perm: int = 1000,
) -> ChangepointResult | None:
    """Find the split minimising the summed squared error of two means.

    The split ``index`` is the first index of the second segment; both segments
    have at least two observations.  The p-value is a permutation test on the
    best SSE reduction, exhaustive for ``n <= 8`` and otherwise based on
    ``n_perm`` shuffles.  ``None`` is returned when the series is shorter than
    five observations.
    """
    values = np.asarray(y, dtype=np.float64).ravel()
    values = values[np.isfinite(values)]
    n = values.size
    if n < 5:
        return None
    try:
        permutations_requested = int(n_perm)
    except (TypeError, ValueError) as exc:
        raise ValueError("n_perm must be a positive integer.") from exc
    if permutations_requested <= 0:
        raise ValueError("n_perm must be a positive integer.")
    if not isinstance(rng, np.random.Generator):
        raise TypeError("rng must be a numpy.random.Generator.")
    index, shift, observed = _best_changepoint(values)
    if index < 0:
        return None

    at_least = 0
    if n <= 8:
        total_permutations = 0
        # Enumerating permutations of the values (not indices) keeps ties and
        # duplicate values deterministic.
        for permuted in permutations(values.tolist()):
            total_permutations += 1
            permuted_array = np.asarray(permuted, dtype=np.float64)
            _, _, perm_best = _best_changepoint(permuted_array)
            if perm_best >= observed - 1e-12:
                at_least += 1
        p_value = float(at_least) / float(total_permutations)
    else:
        for _ in range(permutations_requested):
            permuted = rng.permutation(values)
            _, _, perm_best = _best_changepoint(permuted)
            if perm_best >= observed - 1e-12:
                at_least += 1
        p_value = (1.0 + float(at_least)) / (1.0 + float(permutations_requested))
    return ChangepointResult(int(index), float(shift), float(p_value))


def mde(se: float | None, multiplier: float) -> float | None:
    """Minimum detectable effect approximation: ``multiplier * se``."""
    if se is None:
        return None
    try:
        se_value = float(se)
        factor = float(multiplier)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(se_value) or not math.isfinite(factor):
        return None
    return float(factor * se_value)


def robust_summary(values: Any) -> dict[str, Any]:
    """Return descriptive and robust statistics over finite values.

    ``mad`` is the unscaled median absolute deviation.  ``p05``/``p95`` are
    empirical percentiles.  Unavailable entries are ``None`` rather than NaN so
    the result can be serialised as strict JSON.
    """
    array = np.asarray(values, dtype=np.float64).ravel()
    array = array[np.isfinite(array)]
    n = int(array.size)
    result: dict[str, Any] = {
        "n": n,
        "mean": None,
        "median": None,
        "sd": None,
        "mad": None,
        "p05": None,
        "p95": None,
        "min": None,
        "max": None,
    }
    if n == 0:
        return result
    median = float(np.median(array))
    result.update(
        {
            "mean": float(np.mean(array)),
            "median": median,
            "mad": float(np.median(np.abs(array - median))),
            "p05": float(np.percentile(array, 5.0)),
            "p95": float(np.percentile(array, 95.0)),
            "min": float(np.min(array)),
            "max": float(np.max(array)),
        }
    )
    if n > 1:
        result["sd"] = float(np.std(array, ddof=1))
    return result


def finite_mean(values: Any) -> float | None:
    """Mean over finite values, or ``None`` when nothing is finite."""
    array = np.asarray(values, dtype=np.float64).ravel()
    array = array[np.isfinite(array)]
    if array.size == 0:
        return None
    return float(np.mean(array))


def finite_std(values: Any, ddof: int = 0) -> float | None:
    """Standard deviation over finite values, or ``None``."""
    array = np.asarray(values, dtype=np.float64).ravel()
    array = array[np.isfinite(array)]
    if array.size == 0:
        return None
    if array.size <= ddof:
        return None
    return float(np.std(array, ddof=ddof))


__all__ = [
    "BlockStats",
    "ChangepointResult",
    "MannKendallResult",
    "block_bootstrap_mean_diff",
    "block_ids",
    "block_sufficient_stats",
    "bootstrap_se",
    "finite_mean",
    "finite_std",
    "mann_kendall",
    "mde",
    "percentile_ci",
    "prob_gt",
    "probability_ge",
    "robust_summary",
    "single_changepoint",
    "theil_sen",
]
