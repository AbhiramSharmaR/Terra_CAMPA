"""Non-fatal ESA WorldCover acquisition onto the audit grid."""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from ..cache import PlotPaths, write_raster_atomic
from ..schemas import GridSpec

import src.data.download_data as dd


class WorldCoverError(RuntimeError):
    """Non-fatal WorldCover acquisition error."""


class _GridAdapter:
    """Adapt GridSpec to the existing download_data loader contract."""

    def __init__(self, grid: GridSpec) -> None:
        self.height = int(grid.height)
        self.width = int(grid.width)
        self.crs = grid.crs
        self.transform = grid.affine
        self.resolution = float(grid.resolution_m)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return tuple(float(v) for v in self._bounds)

    def transform_list(self) -> list[float]:
        return [float(v) for v in self.transform][:6]


def _adapter(grid: GridSpec) -> _GridAdapter:
    adapter = _GridAdapter(grid)
    adapter._bounds = grid.bounds
    return adapter


def _bbox_lonlat(grid: GridSpec) -> list[float]:
    from rasterio.warp import transform_bounds

    left, bottom, right, top = grid.bounds
    west, south, east, north = transform_bounds(
        grid.crs, "EPSG:4326", left, bottom, right, top, densify_pts=21
    )
    return [float(west), float(south), float(east), float(north)]


def _valid_existing(path: Any, grid: GridSpec) -> bool:
    if not path.is_file():
        return False
    try:
        import rasterio

        with rasterio.open(path) as source:
            return (
                source.count == 1
                and source.width == grid.width
                and source.height == grid.height
                and source.crs is not None
                and source.crs.to_string() == grid.crs
                and source.dtypes[0] == "uint8"
            )
    except Exception:
        return False


def run_worldcover(
    cfg: Any,
    grid: GridSpec,
    window: Sequence[Any],
    paths: PlotPaths,
    *,
    catalog: Any = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Search, load and remap WorldCover; failures are returned, never raised."""
    try:
        if _valid_existing(paths.worldcover_raster, grid) and not overwrite:
            return {
                "status": "ok",
                "error": None,
                "n_items": 1,
                "dir": str(paths.worldcover_dir),
                "details": {"reused": True, "year": int(cfg.worldcover_year)},
            }
        try:
            import planetary_computer
            import pystac_client
        except ImportError as exc:
            raise WorldCoverError(
                "WorldCover acquisition requires pystac-client and "
                "planetary-computer. (%s)" % (exc,)
            ) from exc
        if catalog is None:
            catalog = pystac_client.Client.open(cfg.planetary_computer_stac_url)
        search = catalog.search(
            collections=[dd.WORLDCOVER_COLLECTION],
            bbox=_bbox_lonlat(grid),
        )
        all_items = list(search.items())
        items = dd.filter_worldcover_items(all_items, int(cfg.worldcover_year))
        items.sort(key=lambda item: str(getattr(item, "id", "")))
        if not items:
            years = sorted(
                {str(dd.worldcover_item_year(item)) for item in all_items}
            )
            raise WorldCoverError(
                "No ESA WorldCover items found for year %d (available tags: %s)."
                % (int(cfg.worldcover_year), ", ".join(years) or "none")
            )
        labels, item_ids = dd.load_worldcover_labels(
            items, _adapter(grid), planetary_computer
        )
        write_raster_atomic(
            paths.worldcover_raster,
            labels,
            grid,
            dtype="uint8",
            nodata=255,
            descriptions=("geospectra_class",),
            predictor=1,
        )
        return {
            "status": "ok",
            "error": None,
            "n_items": len(item_ids),
            "dir": str(paths.worldcover_dir),
            "details": {
                "year": int(cfg.worldcover_year),
                "item_ids": item_ids,
                "class_map": {str(k): int(v) for k, v in dd.WORLDCOVER_TO_GEOSPECTRA.items()},
                "ignore_class": int(dd.IGNORE_CLASS),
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
