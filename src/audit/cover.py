"""Phase 4 descriptive cover-state fractions.

The categories are deliberately coarse and are reported in the fixed order
``dense_vegetation, moderate_vegetation, sparse_vegetation, bare_soil,
built_up, other``.  They are a descriptive mix, not a land-cover
classification and not a compliance finding.

Precedence is built-up, bare soil, then the three NDVI vegetation states.  This
keeps a bright built-up surface with an unusually high NDVI from being labelled
dense vegetation.  A pixel is ``other`` when no rule matches (for example a
negative NDVI with low BSI and low NDBI).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .cache import write_atomic
from .schemas import COVER_COLUMNS, COVER_STATES
from .timeseries import _read_composite, _write_csv, combined_seasons

COVER_CODES = {name: index for index, name in enumerate(COVER_STATES)}


def classify_cover(
    ndvi_values: np.ndarray,
    bsi_values: np.ndarray,
    ndbi_values: np.ndarray,
    cfg: Any,
) -> np.ndarray:
    """Return one ``COVER_STATES`` code per pixel (0..5)."""
    ndvi = np.asarray(ndvi_values, dtype=np.float64)
    bsi = np.asarray(bsi_values, dtype=np.float64)
    ndbi = np.asarray(ndbi_values, dtype=np.float64)
    classes = np.full(ndvi.shape, COVER_CODES["other"], dtype=np.uint8)
    valid = np.isfinite(ndvi)
    finite_bsi = np.isfinite(bsi)
    finite_ndbi = np.isfinite(ndbi)

    sparse = valid & (ndvi >= float(cfg.cover_ndvi_sparse))
    moderate = valid & (ndvi >= float(cfg.cover_ndvi_moderate))
    dense = valid & (ndvi >= float(cfg.cover_ndvi_dense))
    bare = (
        valid
        & (ndvi < float(cfg.cover_ndvi_sparse))
        & finite_bsi
        & (bsi >= float(cfg.cover_bare_bsi_min))
    )
    built = valid & finite_ndbi & (ndbi >= float(cfg.cover_builtup_ndbi_min))

    classes[sparse] = COVER_CODES["sparse_vegetation"]
    classes[moderate] = COVER_CODES["moderate_vegetation"]
    classes[dense] = COVER_CODES["dense_vegetation"]
    classes[bare] = COVER_CODES["bare_soil"]
    classes[built] = COVER_CODES["built_up"]
    return classes


def cover_fraction_payload(
    classes: np.ndarray,
    mask: np.ndarray,
) -> dict[str, Any]:
    """Return count and fraction payload for one region and season."""
    mask = np.asarray(mask, dtype=bool)
    values = np.asarray(classes)
    n_pixels = int(np.count_nonzero(mask))
    if n_pixels == 0:
        payload: dict[str, Any] = {
            "n_pixels": 0,
            "n_valid_pixels": 0,
            "counts": {state: 0 for state in COVER_STATES},
            "fractions": {state: 0.0 for state in COVER_STATES},
        }
        return payload
    valid = mask
    counts = {
        state: int(np.count_nonzero((values == code) & valid))
        for state, code in COVER_CODES.items()
    }
    total = int(np.count_nonzero(valid))
    fractions = {
        state: (float(counts[state]) / float(total) if total else 0.0)
        for state in COVER_STATES
    }
    return {
        "n_pixels": n_pixels,
        "n_valid_pixels": total,
        "counts": counts,
        "fractions": fractions,
    }


def _valid_class_mask(
    ndvi_values: np.ndarray,
    bsi_values: np.ndarray,
    ndbi_values: np.ndarray,
) -> np.ndarray:
    return (
        np.isfinite(ndvi_values)
        & np.isfinite(bsi_values)
        & np.isfinite(ndbi_values)
    )


def _composite_classes(
    composite: Mapping[str, np.ndarray],
    cfg: Any,
) -> np.ndarray:
    classes = classify_cover(
        composite["ndvi"], composite["bsi"], composite["ndbi"], cfg
    )
    valid = _valid_class_mask(
        composite["ndvi"], composite["bsi"], composite["ndbi"]
    )
    classes = np.asarray(classes, dtype=np.uint8).copy()
    # Unvalidated pixels are not part of any fraction.
    classes[~valid] = 255
    return classes


def build_cover_rows(
    analysis_dir: str | Path,
    cfg: Any,
    plot: Any,
    *,
    plot_mask: np.ndarray,
    control_mask: np.ndarray,
    plot_id: str | None = None,
) -> list[dict[str, Any]]:
    """Build one row per season and region for ``series/cover_fractions.csv``."""
    folder = Path(analysis_dir)
    rows: list[dict[str, Any]] = []
    for season in combined_seasons(plot, cfg):
        year = int(season["year"])
        path = folder / "composites" / ("season_%d.tif" % year)
        if not path.is_file():
            continue
        composite = _read_composite(path)
        classes = _composite_classes(composite, cfg)
        for region_name, mask in (
            ("plot", np.asarray(plot_mask, dtype=bool)),
            ("control", np.asarray(control_mask, dtype=bool)),
        ):
            payload = cover_fraction_payload(classes, mask)
            row = {
                "plot_id": plot_id or getattr(plot, "plot_id", ""),
                "season_year": year,
                "region": region_name,
                "n_pixels": payload["n_pixels"],
                "n_valid_pixels": payload["n_valid_pixels"],
            }
            for state in COVER_STATES:
                row["%s_fraction" % state] = payload["fractions"][state]
            rows.append(row)
    rows.sort(key=lambda row: (int(row["season_year"]), str(row["region"])))
    return rows


def write_cover_fractions(path: str | Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """Write ``series/cover_fractions.csv`` with the frozen column order."""
    formatted = []
    for row in rows:
        item = dict(row)
        for state in COVER_STATES:
            key = "%s_fraction" % state
            value = item.get(key)
            item[key] = "" if value is None else ("%.6f" % float(value))
        for key in ("season_year", "n_pixels", "n_valid_pixels"):
            item[key] = str(int(item.get(key) or 0))
        formatted.append(item)
    _write_csv(Path(path), COVER_COLUMNS, formatted)


def baseline_class_mix(
    baseline_ndvi: np.ndarray,
    baseline_bsi: np.ndarray,
    baseline_ndbi: np.ndarray,
    plot_mask: np.ndarray,
    cfg: Any,
) -> dict[str, Any]:
    """Return the baseline cover-state mix inside the plot mask."""
    classes = classify_cover(baseline_ndvi, baseline_bsi, baseline_ndbi, cfg)
    valid = _valid_class_mask(baseline_ndvi, baseline_bsi, baseline_ndbi)
    classes = np.asarray(classes, dtype=np.uint8).copy()
    classes[~valid] = 255
    payload = cover_fraction_payload(classes, np.asarray(plot_mask, dtype=bool))
    return {
        "states": list(COVER_STATES),
        "counts": payload["counts"],
        "fractions": payload["fractions"],
        "n_valid_pixels": payload["n_valid_pixels"],
        "n_plot_pixels": payload["n_pixels"],
    }


__all__ = [
    "COVER_CODES",
    "COVER_STATES",
    "baseline_class_mix",
    "build_cover_rows",
    "classify_cover",
    "cover_fraction_payload",
    "write_cover_fractions",
]
