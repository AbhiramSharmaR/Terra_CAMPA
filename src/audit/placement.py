"""Shared deterministic pseudo-plot placement.

Phase 3's spatial placebo and Phase 4's pseudo-plot calibration both translate
the real plot pixel footprint by integer offsets.  Keeping the acceptance loop
in one place guarantees the exact random draw order used by the Phase 3 output
contract, while Phase 4 can call the same helper with a separate generator.

The helper is deliberately pure NumPy: it never reads a file and never imports
a geospatial library.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import numpy as np


def translation_placements(
    plot_rows: Sequence[int],
    plot_cols: Sequence[int],
    plot_mask: np.ndarray,
    usable: np.ndarray,
    control_flat: np.ndarray,
    *,
    height: int,
    width: int,
    ring_px: int,
    plot_mean: float,
    caliper: float,
    minimum_fraction: float,
    target: int,
    rng: np.random.Generator,
    max_attempts_factor: int = 50,
    baseline_ndvi: np.ndarray | None = None,
    baseline_bsi: np.ndarray | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Return accepted translated footprints and the attempt count.

    A pseudo-plot is accepted when every pixel stays inside the raster, it does
    not overlap the real plot, enough of its pixels are ``usable``, its mean
    baseline NDVI matches the real plot within ``caliper``, and at least one
    control pixel remains after exclusion.  When ``baseline_bsi`` is supplied,
    the item also records the pseudo-plot mean baseline BSI for Addendum A.
    """
    rows0 = np.asarray(plot_rows, dtype=np.int64)
    cols0 = np.asarray(plot_cols, dtype=np.int64)
    if rows0.size == 0:
        return [], 0
    plot_mask = np.asarray(plot_mask, dtype=bool)
    usable = np.asarray(usable, dtype=bool)
    control_flat = np.asarray(control_flat, dtype=np.int64)

    span_rows = int(rows0.max() - rows0.min() + 1)
    span_cols = int(cols0.max() - cols0.min() + 1)
    max_row_offset = max(1, int(ring_px) + span_rows)
    max_col_offset = max(1, int(ring_px) + span_cols)
    target = int(target)
    max_attempts = max(1, int(max_attempts_factor)) * max(1, target)

    accepted: list[dict[str, Any]] = []
    attempts = 0
    while len(accepted) < target and attempts < max_attempts:
        attempts += 1
        offset_row = int(rng.integers(-max_row_offset, max_row_offset + 1))
        offset_col = int(rng.integers(-max_col_offset, max_col_offset + 1))
        rows = rows0 + offset_row
        cols = cols0 + offset_col
        if (
            np.any(rows < 0)
            or np.any(rows >= int(height))
            or np.any(cols < 0)
            or np.any(cols >= int(width))
        ):
            continue
        if np.any(plot_mask[rows, cols]):
            continue
        inside_fraction = float(np.mean(usable[rows, cols]))
        if inside_fraction < float(minimum_fraction):
            continue
        if baseline_ndvi is not None:
            pseudo_baseline = np.asarray(baseline_ndvi, dtype=np.float64)[rows, cols]
            if not np.all(np.isfinite(pseudo_baseline)):
                continue
            if abs(float(np.mean(pseudo_baseline)) - float(plot_mean)) > float(caliper):
                continue
        pseudo_flat = rows.astype(np.int64) * int(width) + cols.astype(np.int64)
        keep_control = ~np.isin(control_flat, pseudo_flat, assume_unique=False)
        if not np.any(keep_control):
            continue
        item: dict[str, Any] = {
            "offset_row": offset_row,
            "offset_col": offset_col,
            "rows": rows,
            "cols": cols,
            "pseudo_flat": pseudo_flat,
            "keep_control": keep_control,
        }
        if baseline_bsi is not None:
            pseudo_bsi = np.asarray(baseline_bsi, dtype=np.float64)[rows, cols]
            item["baseline_bsi_mean"] = (
                float(np.mean(pseudo_bsi)) if np.all(np.isfinite(pseudo_bsi)) else float("nan")
            )
        accepted.append(item)
    return accepted, attempts


__all__ = ["translation_placements"]
