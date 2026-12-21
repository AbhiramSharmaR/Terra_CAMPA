"""Raster rendering: warp to EPSG:3857, colour-map and write an RGBA PNG.

No scientific value is computed here.  The module only *displays* values the
pipeline (or the prepared source cache) already wrote: reflectance bands become
true/false colour (visualisation), index rasters use a fixed ramp, categorical
rasters use discrete classes.  NoData becomes transparent.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds

WEB_MERCATOR = "EPSG:3857"
_SENTINEL = -9999.0


@dataclass
class RenderedImage:
    rgba: np.ndarray
    width: int
    height: int
    corners: list[list[float]]
    source_crs: str | None
    source_resolution: float | None


def _parse_colour(colour: str) -> tuple[int, int, int]:
    colour = colour.lstrip("#")
    return int(colour[0:2], 16), int(colour[2:4], 16), int(colour[4:6], 16)


def interpolate_stops(
    stops: Sequence[tuple[float, str]], value: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Map values to RGB by linear interpolation over ``(value, colour)`` stops."""

    xs = np.array([s[0] for s in stops], dtype="float64")
    cols = np.array([_parse_colour(s[1]) for s in stops], dtype="float64")
    clipped = np.clip(value, xs[0], xs[-1])
    r = np.interp(clipped, xs, cols[:, 0]).astype("uint8")
    g = np.interp(clipped, xs, cols[:, 1]).astype("uint8")
    b = np.interp(clipped, xs, cols[:, 2]).astype("uint8")
    return r, g, b


def _dst_grid(dataset, max_side: int, target_px: int | None = None):
    """Compute a north-up EPSG:3857 grid covering the dataset bounds.

    ``target_px`` forces the longest side to roughly that many pixels (used for
    the ~640 px site thumbnail); otherwise the native resolution is preserved.
    """

    bounds = dataset.bounds
    src_crs = dataset.crs
    if src_crs is None:
        # Unreferenced raster: fall back to a degree-like grid (unlikely here).
        left, bottom, right, top = bounds.left, bounds.bottom, bounds.right, bounds.top
    else:
        left, bottom, right, top = transform_bounds(
            src_crs, WEB_MERCATOR, bounds.left, bounds.bottom, bounds.right, bounds.top,
            densify_pts=21,
        )
    # Preserve the native ground resolution as the starting point.
    transform = dataset.transform
    res = float(abs(transform.a)) if transform.a else 10.0
    if res <= 0 or not np.isfinite(res):
        res = 10.0
    if target_px:
        span = max(right - left, top - bottom)
        if span > 0:
            res = span / float(target_px)
    width = max(1, int(round((right - left) / res)))
    height = max(1, int(round((top - bottom) / res)))
    longest = max(width, height)
    if longest > max_side:
        factor = longest / float(max_side)
        res *= factor
        width = max(1, int(round((right - left) / res)))
        height = max(1, int(round((top - bottom) / res)))
    dst_transform = from_bounds(left, bottom, right, top, width, height)
    return dst_transform, width, height, (left, bottom, right, top)


def _corners_lonlat(bounds: tuple[float, float, float, float]) -> list[list[float]]:
    from pyproj import Transformer

    left, bottom, right, top = bounds
    transformer = Transformer.from_crs(WEB_MERCATOR, "EPSG:4326", always_xy=True)
    tl = transformer.transform(left, top)
    tr = transformer.transform(right, top)
    br = transformer.transform(right, bottom)
    bl = transformer.transform(left, bottom)
    return [
        [round(tl[0], 6), round(tl[1], 6)],
        [round(tr[0], 6), round(tr[1], 6)],
        [round(br[0], 6), round(br[1], 6)],
        [round(bl[0], 6), round(bl[1], 6)],
    ]


def _warp_band(
    dataset,
    index: int,
    dst_transform,
    width: int,
    height: int,
    resampling: Resampling,
) -> np.ndarray:
    data = dataset.read(index, masked=True)
    values = data.astype("float64").filled(np.nan).astype("float32")
    valid = np.isfinite(values)
    src = np.where(valid, values, _SENTINEL)
    dst = np.full((height, width), _SENTINEL, dtype="float32")
    reproject(
        source=src,
        destination=dst,
        src_transform=dataset.transform,
        src_crs=dataset.crs,
        src_nodata=_SENTINEL,
        dst_transform=dst_transform,
        dst_crs=WEB_MERCATOR,
        dst_nodata=_SENTINEL,
        resampling=resampling,
    )
    dst[dst == _SENTINEL] = np.nan
    return dst


def _to_rgba(rgb: tuple[np.ndarray, np.ndarray, np.ndarray], valid: np.ndarray) -> np.ndarray:
    rgba = np.zeros((valid.shape[0], valid.shape[1], 4), dtype="uint8")
    rgba[..., 0] = rgb[0]
    rgba[..., 1] = rgb[1]
    rgba[..., 2] = rgb[2]
    rgba[..., 3] = np.where(valid, 255, 0).astype("uint8")
    return rgba


def render_rgb(
    dataset,
    bands: Sequence[int],
    band_stretch: dict[str, list[float]],
    band_names: Sequence[str],
    *,
    max_side: int = 2048,
    gamma: float = 1.0,
    target_px: int | None = None,
    resampling: Resampling = Resampling.bilinear,
) -> RenderedImage:
    """Render three bands as an 8-bit RGB image using per-band 2-98% stretch.

    ``resampling`` controls the warp resampling (nearest-neighbour keeps
    crisp native pixels; bilinear is the smoother default).
    """

    dst_transform, width, height, bounds = _dst_grid(dataset, max_side, target_px)
    channels = []
    valid_any = None
    for band_index, name in zip(bands, band_names):
        warped = _warp_band(
            dataset, band_index, dst_transform, width, height, resampling
        )
        valid = np.isfinite(warped)
        valid_any = valid if valid_any is None else (valid_any & valid)
        p2, p98 = band_stretch.get(name, [0.0, 1.0])
        span = max(p98 - p2, 1e-6)
        scaled = np.clip((warped - p2) / span, 0.0, 1.0)
        scaled = np.where(np.isfinite(scaled), scaled, 0.0)
        if gamma != 1.0:
            scaled = np.power(scaled, 1.0 / gamma)
        channels.append((scaled * 255.0).astype("uint8"))
    assert valid_any is not None
    # Fill invalid pixels before colouring so they do not affect interpolation.
    channels = [np.where(valid_any, ch, 0) for ch in channels]
    rgba = _to_rgba((channels[0], channels[1], channels[2]), valid_any)
    return RenderedImage(
        rgba=rgba,
        width=width,
        height=height,
        corners=_corners_lonlat(bounds),
        source_crs=str(dataset.crs) if dataset.crs else None,
        source_resolution=_native_resolution(dataset),
    )


def render_index(
    dataset,
    band_index: int,
    stops: Sequence[tuple[float, str]],
    *,
    vmin: float,
    vmax: float,
    max_side: int = 2048,
    resampling: Resampling = Resampling.nearest,
) -> RenderedImage:
    """Render a single continuous band with a fixed periodic ramp."""

    dst_transform, width, height, bounds = _dst_grid(dataset, max_side)
    warped = _warp_band(dataset, band_index, dst_transform, width, height, resampling)
    valid = np.isfinite(warped)
    clipped = np.clip(warped, vmin, vmax)
    rgb = interpolate_stops(stops, np.where(valid, clipped, vmin))
    rgba = _to_rgba(rgb, valid)
    return RenderedImage(
        rgba=rgba,
        width=width,
        height=height,
        corners=_corners_lonlat(bounds),
        source_crs=str(dataset.crs) if dataset.crs else None,
        source_resolution=_native_resolution(dataset),
    )


def render_categorical(
    dataset,
    band_index: int,
    classes: dict[int, tuple[str, str | None]],
    *,
    max_side: int = 2048,
) -> RenderedImage:
    """Render a categorical raster using nearest-neighbour resampling."""

    dst_transform, width, height, bounds = _dst_grid(dataset, max_side)
    warped = _warp_band(dataset, band_index, dst_transform, width, height, Resampling.nearest)
    rounded = np.round(warped)
    rgba = np.zeros((height, width, 4), dtype="uint8")
    for code, (colour, _label) in classes.items():
        r, g, b = _parse_colour(colour)
        mask = np.isfinite(rounded) & (rounded == code)
        rgba[mask, 0] = r
        rgba[mask, 1] = g
        rgba[mask, 2] = b
        rgba[mask, 3] = 255
    return RenderedImage(
        rgba=rgba,
        width=width,
        height=height,
        corners=_corners_lonlat(bounds),
        source_crs=str(dataset.crs) if dataset.crs else None,
        source_resolution=_native_resolution(dataset),
    )


def _native_resolution(dataset) -> float | None:
    transform = dataset.transform
    if transform and transform.a:
        return round(float(abs(transform.a)), 4)
    return None


def write_png(path: str | Path, rgba: np.ndarray) -> None:
    from PIL import Image

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba).save(target, format="PNG", optimize=False)


# -- Fixed ramps (documented in the legend) --------------------------------

NDVI_STOPS: list[tuple[float, str]] = [
    (-0.2, "#f7f4ea"),
    (0.0, "#e3ddc5"),
    (0.15, "#c7d59f"),
    (0.3, "#9ec97a"),
    (0.45, "#67ae55"),
    (0.6, "#3d8b3d"),
    (0.75, "#1f6b2e"),
    (0.9, "#0b4a20"),
]

DIVERGING_STOPS: list[tuple[float, str]] = [
    (-1.0, "#0b4f9c"),
    (-0.5, "#5aa0d8"),
    (0.0, "#f4f4f2"),
    (0.5, "#f0a85a"),
    (1.0, "#b5541f"),
]

CHANGE_CLASSES: dict[int, tuple[str, str | None]] = {
    0: ("#d9d9d9", "No change"),
    1: ("#b2182b", "Built-up-like"),
    2: ("#ef8a62", "Bare or cleared"),
    3: ("#9970ab", "Vegetation loss (other)"),
}
PERSISTS_CLASSES: dict[int, tuple[str, str | None]] = {
    0: ("#d9d9d9", "Not persistent"),
    1: ("#d95f02", "Persists to end"),
}


def legend_stops(stops: Iterable[tuple[float, str]]) -> list[dict[str, object]]:
    return [{"value": value, "color": colour} for value, colour in stops]