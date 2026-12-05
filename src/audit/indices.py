"""Pure spectral-index helpers for the Phase 2 audit engine.

Ratios are scale invariant, so uint16 reflectance x 10000 can be passed in
directly. Inputs are cast to float before subtraction to avoid unsigned integer
underflow. Invalid pixels (any input band equal to zero) and zero denominators
produce ``NaN``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import numpy as np

S2_BANDS = ("B02", "B03", "B04", "B08", "B11", "B12")


def _as_float(value: Any) -> np.ndarray:
    return np.asarray(value, dtype=np.float64)


def _invalid(*arrays: np.ndarray) -> np.ndarray:
    bad = np.zeros(arrays[0].shape, dtype=bool)
    for array in arrays:
        bad |= ~np.isfinite(array) | (array <= 0.0)
    return bad


def _ratio(numerator: np.ndarray, denominator: np.ndarray) -> np.ndarray:
    out = np.full(numerator.shape, np.nan, dtype=np.float64)
    good = np.isfinite(numerator) & np.isfinite(denominator) & (denominator != 0.0)
    np.divide(numerator, denominator, out=out, where=good)
    return out


def ndvi(b08: Any, b04: Any) -> np.ndarray:
    """Normalised Difference Vegetation Index ``(B08 - B04) / (B08 + B04)``."""
    nir = _as_float(b08)
    red = _as_float(b04)
    bad = _invalid(nir, red)
    result = _ratio(nir - red, nir + red)
    result[bad] = np.nan
    return result


def bsi(b11: Any, b04: Any, b08: Any, b02: Any) -> np.ndarray:
    """Bare Soil Index ``((B11 + B04) - (B08 + B02)) / ((B11 + B04) + (B08 + B02))``."""
    swir = _as_float(b11)
    red = _as_float(b04)
    nir = _as_float(b08)
    blue = _as_float(b02)
    bad = _invalid(swir, red, nir, blue)
    numerator = (swir + red) - (nir + blue)
    denominator = (swir + red) + (nir + blue)
    result = _ratio(numerator, denominator)
    result[bad] = np.nan
    return result


def ndbi(b11: Any, b08: Any) -> np.ndarray:
    """Normalised Difference Built-up Index ``(B11 - B08) / (B11 + B08)``."""
    swir = _as_float(b11)
    nir = _as_float(b08)
    bad = _invalid(swir, nir)
    result = _ratio(swir - nir, swir + nir)
    result[bad] = np.nan
    return result


def s1_to_db(linear: Any) -> np.ndarray:
    """Convert linear gamma0 power to dB, with nodata and tiny values as NaN."""
    values = _as_float(linear)
    out = np.full(values.shape, np.nan, dtype=np.float64)
    good = np.isfinite(values) & (values > 1e-6) & (values > -9000.0)
    np.log10(values, out=out, where=good)
    out[good] *= 10.0
    return out


def band_indices_by_description(descriptions: Any) -> dict[str, int]:
    """Map upper-case band descriptions to band indices (never rely on order)."""
    mapping: dict[str, int] = {}
    for index, description in enumerate(descriptions or ()):
        if description is None:
            continue
        mapping[str(description).strip().upper()] = int(index)
    return mapping


def read_s2_scene(path: str | Path, window: Any = None) -> dict[str, Any]:
    """Read a cached Sentinel-2 scene by band description.

    Returns a dict with the six upper-case band names (``B02``, ``B03``, ...)
    plus ``valid`` (all six bands > 0). ``window`` is an optional
    ``rasterio.windows.Window`` used by the row-block processors.
    """
    import rasterio

    with rasterio.open(path) as source:
        mapping = band_indices_by_description(source.descriptions)
        missing = [band for band in S2_BANDS if band not in mapping]
        if missing:
            raise ValueError(
                "Scene %s is missing band description(s): %s"
                % (Path(path).name, ", ".join(missing))
            )
        bands: dict[str, np.ndarray] = {}
        for band in S2_BANDS:
            bands[band] = source.read(mapping[band] + 1, window=window)
    arrays = [bands[band] for band in S2_BANDS]
    valid = np.ones(arrays[0].shape, dtype=bool)
    for array in arrays:
        valid &= np.asarray(array) > 0
    bands["valid"] = valid
    return bands


def read_s1_scene(path: str | Path, window: Any = None) -> dict[str, Any]:
    """Read a cached Sentinel-1 scene by polarization description (vh, vv)."""
    import rasterio

    with rasterio.open(path) as source:
        mapping = band_indices_by_description(source.descriptions)
        for name in ("VH", "VV"):
            if name not in mapping:
                raise ValueError(
                    "Scene %s is missing polarization description %s."
                    % (Path(path).name, name)
                )
        vh = source.read(mapping["VH"] + 1, window=window)
        vv = source.read(mapping["VV"] + 1, window=window)
    valid = (
        np.isfinite(vh)
        & np.isfinite(vv)
        & (np.asarray(vh) > -9000.0)
        & (np.asarray(vv) > -9000.0)
    )
    return {"vh": vh, "vv": vv, "valid": valid}
