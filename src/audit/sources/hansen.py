"""Non-fatal Hansen Global Forest Change windowed reads."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from ..cache import PlotPaths, write_raster_atomic
from ..schemas import GridSpec


class HansenError(RuntimeError):
    """Non-fatal Hansen acquisition error."""


def _lat_label(value: int) -> str:
    return "%02d%s" % (abs(int(value)), "N" if value >= 0 else "S")


def _lon_label(value: int) -> str:
    return "%03d%s" % (abs(int(value)), "E" if value >= 0 else "W")


def hansen_tile_names(bbox_lonlat: Sequence[float], version: str | None = None) -> list[str]:
    """Return Hansen 10x10-degree tile names intersecting a lon/lat bbox.

    The tile label is the upper-left corner: latitude uses ``ceil(lat/10)*10``
    and longitude uses ``floor(lon/10)*10``, with N/S and E/W suffixes.
    """
    if len(bbox_lonlat) != 4:
        raise HansenError("bbox_lonlat must have four values.")
    west, south, east, north = (float(v) for v in bbox_lonlat)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise HansenError("bbox_lonlat is not a valid lon/lat bbox.")
    lat_tops: list[int] = []
    top = int(math.ceil(south / 10.0) * 10)
    while (top - 10) < north:
        lat_tops.append(top)
        top += 10
    lon_lefts: list[int] = []
    left = int(math.floor(west / 10.0) * 10)
    while left < east:
        lon_lefts.append(left)
        left += 10
    names = sorted(
        "%s_%s" % (_lat_label(lat), _lon_label(lon))
        for lat in lat_tops
        for lon in lon_lefts
    )
    return names


def _tile_url(tile: str, layer: str, cfg: Any) -> str:
    base = str(cfg.hansen_base_url).format(version=cfg.hansen_version)
    if not base.endswith("/"):
        base += "/"
    filename = "Hansen_%s_%s_%s.tif" % (cfg.hansen_version, layer, tile)
    return base + filename


def _grid_bbox_lonlat(grid: GridSpec) -> list[float]:
    from rasterio.warp import transform_bounds

    left, bottom, right, top = grid.bounds
    return [
        float(v)
        for v in transform_bounds(
            grid.crs, "EPSG:4326", left, bottom, right, top, densify_pts=21
        )
    ]


def _pixel_window(transform: Any, width: int, height: int, bbox: Sequence[float]) -> tuple[int, int, int, int]:
    west, south, east, north = (float(v) for v in bbox)
    inverse = ~transform
    cols = [
        inverse.a * west + inverse.b * north + inverse.c,
        inverse.a * east + inverse.b * south + inverse.c,
    ]
    rows = [
        inverse.d * west + inverse.e * north + inverse.f,
        inverse.d * east + inverse.e * south + inverse.f,
    ]
    col0 = max(0, min(width, int(math.floor(min(cols)))))
    col1 = max(0, min(width, int(math.ceil(max(cols)))))
    row0 = max(0, min(height, int(math.floor(min(rows)))))
    row1 = max(0, min(height, int(math.ceil(max(rows)))))
    if col1 <= col0 or row1 <= row0:
        raise HansenError("Hansen tile does not intersect the requested bbox.")
    return row0, col0, row1 - row0, col1 - col0


def _read_layer_window(url: str, bbox: Sequence[float]) -> tuple[np.ndarray, Any, Any, Any]:
    import rasterio
    from rasterio.transform import Affine
    from rasterio.windows import Window

    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open("/vsicurl/" + url) as source:
            row, col, height, width = _pixel_window(
                source.transform, source.width, source.height, bbox
            )
            window = Window(col, row, width, height)
            data = source.read(1, window=window)
            transform = source.transform * Affine.translation(col, row)
            return data, transform, source.crs, source.nodata


def _reproject_to_grid(
    source_data: np.ndarray,
    source_transform: Any,
    source_crs: Any,
    source_nodata: Any,
    grid: GridSpec,
    destination: np.ndarray,
) -> None:
    from rasterio.warp import Resampling, reproject

    reproject(
        source=source_data,
        destination=destination,
        src_transform=source_transform,
        src_crs=source_crs,
        src_nodata=source_nodata,
        dst_transform=grid.affine,
        dst_crs=grid.crs,
        dst_nodata=255,
        resampling=Resampling.nearest,
    )


def load_hansen_to_grid(grid: GridSpec, cfg: Any) -> tuple[np.ndarray, list[str]]:
    """Window-read remote Hansen layers and reproject them onto the audit grid."""
    bbox = _grid_bbox_lonlat(grid)
    tiles = hansen_tile_names(bbox, cfg.hansen_version)
    if not tiles:
        raise HansenError("No Hansen tiles intersect the grid bbox.")
    treecover = np.full((grid.height, grid.width), 255, dtype=np.uint8)
    lossyear = np.full((grid.height, grid.width), 255, dtype=np.uint8)
    for tile in tiles:
        for layer, destination in (
            ("treecover2000", treecover),
            ("lossyear", lossyear),
        ):
            data, transform, crs, nodata = _read_layer_window(
                _tile_url(tile, layer, cfg), bbox
            )
            _reproject_to_grid(data, transform, crs, nodata, grid, destination)
    return np.stack([treecover, lossyear], axis=0), tiles


def _valid_existing(path: Path, grid: GridSpec) -> bool:
    if not path.is_file():
        return False
    try:
        import rasterio

        with rasterio.open(path) as source:
            return (
                source.count == 2
                and source.width == grid.width
                and source.height == grid.height
                and source.crs is not None
                and source.crs.to_string() == grid.crs
                and source.dtypes[0] == "uint8"
            )
    except Exception:
        return False


def run_hansen(
    cfg: Any,
    grid: GridSpec,
    window: Sequence[Any],
    paths: PlotPaths,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Non-fatal Hansen source adapter."""
    try:
        if not bool(cfg.hansen_enabled):
            return {
                "status": "skipped",
                "error": None,
                "n_items": 0,
                "dir": None,
                "details": {"reason": "hansen_enabled is false"},
            }
        if _valid_existing(paths.hansen_raster, grid) and not overwrite:
            return {
                "status": "ok",
                "error": None,
                "n_items": 1,
                "dir": str(paths.hansen_dir),
                "details": {"reused": True, "version": cfg.hansen_version},
            }
        array, tiles = load_hansen_to_grid(grid, cfg)
        write_raster_atomic(
            paths.hansen_raster,
            array,
            grid,
            dtype="uint8",
            nodata=255,
            descriptions=("treecover2000_percent", "lossyear_2000_plus_value"),
            predictor=1,
        )
        return {
            "status": "ok",
            "error": None,
            "n_items": len(tiles),
            "dir": str(paths.hansen_dir),
            "details": {
                "version": cfg.hansen_version,
                "tiles": tiles,
                "lossyear_semantics": (
                    "lossyear value v means calendar year 2000+v; 0 means no "
                    "loss in the Hansen record."
                ),
                "nodata": 255,
            },
        }
    except Exception as exc:
        return {
            "status": "failed",
            "error": "%s: %s" % (type(exc).__name__, exc),
            "n_items": 0,
            "dir": None,
            "details": {},
        }
