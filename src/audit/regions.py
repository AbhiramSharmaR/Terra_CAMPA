"""Grid regions for the Phase 2 analysis: plot, control ring and exclusions.

The cached rasters all share the Phase 1 grid. This module reconstructs the
plot mask, the buffered control ring and the ring exclusions (water, built-up,
other plots). Baseline invalidity is added by :mod:`src.audit.control` because
it depends on the baseline features.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .cache import PlotPaths, read_json
from .schemas import GridSpec

WATER_CLASS = 0
BUILT_UP_CLASS = 1
IGNORE_CLASS = 255


class RegionError(RuntimeError):
    """User-facing region construction error."""


@dataclass
class RegionMask:
    """Boolean masks and counts for one plot on the shared grid."""

    grid: GridSpec
    plot_mask: np.ndarray
    ring_mask: np.ndarray
    water_mask: np.ndarray
    built_up_mask: np.ndarray
    other_plot_mask: np.ndarray
    warnings: list[str] = field(default_factory=list)

    @property
    def n_plot_pixels(self) -> int:
        return int(np.count_nonzero(self.plot_mask))

    @property
    def n_ring_pixels(self) -> int:
        return int(np.count_nonzero(self.ring_mask))

    def exclusion_counts(self) -> dict[str, int]:
        return {
            "water": int(np.count_nonzero(self.ring_mask & self.water_mask)),
            "built_up": int(np.count_nonzero(self.ring_mask & self.built_up_mask)),
            "other_plot": int(np.count_nonzero(self.ring_mask & self.other_plot_mask)),
        }


def load_grid(paths: PlotPaths) -> GridSpec:
    if not paths.grid_json.is_file():
        raise RegionError("grid.json is missing from %s" % paths.cache_dir)
    return GridSpec.from_dict(read_json(paths.grid_json))


def _geojson_geometry(path: Path) -> Any:
    import shapely
    from shapely.geometry import shape

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("type") == "FeatureCollection":
        features = payload.get("features") or []
        if not features:
            raise RegionError("boundary.geojson has no features.")
        geometries = [shape(feature["geometry"]) for feature in features]
        return shapely.union_all(geometries)
    if payload.get("type") == "Feature":
        return shape(payload["geometry"])
    return shape(payload)


def reproject_geometry(geometry: Any, destination_crs: str) -> Any:
    """Reproject a shapely geometry using ``shapely.transform`` + pyproj.

    ``shapely.ops.transform`` is deprecated; this uses the vectorised
    ``shapely.transform`` coordinate-array API instead.
    """
    import shapely
    from pyproj import Transformer

    transformer = Transformer.from_crs("EPSG:4326", destination_crs, always_xy=True)

    def _transform(coordinates: np.ndarray) -> np.ndarray:
        x, y = transformer.transform(coordinates[:, 0], coordinates[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geometry, _transform)


def reproject_geometry_to_wgs84(geometry: Any, source_crs: str) -> Any:
    import shapely
    from pyproj import Transformer

    transformer = Transformer.from_crs(source_crs, "EPSG:4326", always_xy=True)

    def _transform(coordinates: np.ndarray) -> np.ndarray:
        x, y = transformer.transform(coordinates[:, 0], coordinates[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geometry, _transform)


def rasterize_geometry(geometry: Any, grid: GridSpec, all_touched: bool = False) -> np.ndarray:
    from rasterio.features import rasterize

    return (
        rasterize(
            [(geometry, 1)],
            out_shape=(grid.height, grid.width),
            transform=grid.affine,
            fill=0,
            all_touched=bool(all_touched),
            dtype="uint8",
        )
        > 0
    )


def _read_plot_mask(paths: PlotPaths, grid: GridSpec) -> np.ndarray:
    import rasterio

    if not paths.plot_mask.is_file():
        raise RegionError("plot_mask.tif is missing from %s" % paths.cache_dir)
    with rasterio.open(paths.plot_mask) as source:
        if source.width != grid.width or source.height != grid.height:
            raise RegionError("plot_mask.tif does not match grid.json.")
        return source.read(1) > 0


def _read_worldcover(paths: PlotPaths, grid: GridSpec, warnings: list[str]) -> tuple[np.ndarray | None, np.ndarray | None]:
    import rasterio

    if not paths.worldcover_raster.is_file():
        warnings.append(
            "WorldCover raster is missing; water and built-up exclusions were skipped."
        )
        return None, None
    try:
        with rasterio.open(paths.worldcover_raster) as source:
            if source.width != grid.width or source.height != grid.height:
                warnings.append(
                    "WorldCover raster does not match the grid; water and built-up "
                    "exclusions were skipped."
                )
                return None, None
            classes = source.read(1)
    except Exception as exc:  # pragma: no cover - corrupt raster path
        warnings.append("WorldCover raster could not be read (%s); exclusions skipped." % exc)
        return None, None
    return classes == WATER_CLASS, classes == BUILT_UP_CLASS


def build_regions(
    paths: PlotPaths,
    cfg: Any,
    exclude_geometries: Iterable[Any] | None = None,
) -> RegionMask:
    """Build plot, ring and exclusion masks on the cached grid.

    ``exclude_geometries`` must already be expressed in the grid CRS.
    """
    import shapely
    from shapely.geometry import GeometryCollection

    grid = load_grid(paths)
    plot_mask = _read_plot_mask(paths, grid)
    warnings: list[str] = []

    boundary_path = paths.boundary_geojson
    if not boundary_path.is_file():
        raise RegionError("boundary.geojson is missing from %s" % paths.plot_dir)
    boundary_wgs84 = _geojson_geometry(boundary_path)
    boundary_grid = reproject_geometry(boundary_wgs84, grid.crs)

    inner = boundary_grid.buffer(float(cfg.control_inner_m))
    outer = boundary_grid.buffer(float(cfg.control_outer_m))
    ring_geometry = outer.difference(inner)
    if isinstance(ring_geometry, GeometryCollection) and ring_geometry.is_empty:
        warnings.append("Control ring is empty after buffering.")
    ring_mask = rasterize_geometry(ring_geometry, grid, all_touched=False)
    ring_mask &= ~plot_mask

    water_mask = np.zeros_like(plot_mask, dtype=bool)
    built_up_mask = np.zeros_like(plot_mask, dtype=bool)
    if bool(cfg.control_exclude_water) or bool(cfg.control_exclude_built_up):
        water_classes, built_classes = _read_worldcover(paths, grid, warnings)
        if water_classes is not None:
            if bool(cfg.control_exclude_water):
                water_mask = water_classes & ring_mask
            if bool(cfg.control_exclude_built_up):
                built_up_mask = built_classes & ring_mask

    other_plot_mask = np.zeros_like(plot_mask, dtype=bool)
    for geometry in exclude_geometries or ():
        if geometry is None or getattr(geometry, "is_empty", True):
            continue
        other_plot_mask |= rasterize_geometry(geometry, grid, all_touched=False) & ring_mask

    if not np.any(ring_mask):
        warnings.append(
            "Control ring contains no rasterized pixels; the control will be empty."
        )

    return RegionMask(
        grid=grid,
        plot_mask=plot_mask,
        ring_mask=ring_mask,
        water_mask=water_mask,
        built_up_mask=built_up_mask,
        other_plot_mask=other_plot_mask,
        warnings=warnings,
    )


def exclude_geometries_from_plot_dir(
    folder: str | Path,
    cfg: Any,
    grid: GridSpec,
    *,
    skip_plot_id: str | None = None,
) -> list[Any]:
    """Load plot.json files from a folder and return their grid-CRS boundaries."""
    from .boundary import ingest_boundary
    from .schemas import PlotInput

    geometries: list[Any] = []
    base = Path(folder)
    if not base.is_dir():
        return geometries
    for plot_json in sorted(base.glob("*.json")):
        try:
            plot = PlotInput.from_file(plot_json)
        except Exception:
            continue
        if skip_plot_id is not None and plot.plot_id == skip_plot_id:
            continue
        try:
            result = ingest_boundary(
                plot.boundary_source,
                plot_id=plot.plot_id,
                reported_area_ha=plot.reported_area_ha,
                cfg=cfg,
            )
            geometries.append(reproject_geometry(result.geometry_wgs84, grid.crs))
        except Exception:
            continue
    return geometries
