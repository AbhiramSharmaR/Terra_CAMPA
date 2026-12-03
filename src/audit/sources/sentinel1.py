"""Non-fatal Sentinel-1 RTC acquisition (linear gamma0 power)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

import numpy as np

from ..cache import PlotPaths, write_json_atomic, write_raster_atomic
from ..schemas import GridSpec

from .sentinel2 import scene_file_name

import src.data.download_data as dd


class Sentinel1Error(RuntimeError):
    """Non-fatal Sentinel-1 acquisition error."""


def _bbox_lonlat(grid: GridSpec) -> list[float]:
    from rasterio.warp import transform_bounds

    left, bottom, right, top = grid.bounds
    west, south, east, north = transform_bounds(
        grid.crs, "EPSG:4326", left, bottom, right, top, densify_pts=21
    )
    return [float(west), float(south), float(east), float(north)]


def _dt(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if text.endswith("+00:00"):
        text = text[:-6] + "Z"
    return text


def _read_existing_scene(path: Path, grid: GridSpec, cfg: Any) -> np.ndarray | None:
    """Return a cached S1 scene only when it matches the grid and band contract."""
    if not path.is_file():
        return None
    try:
        import rasterio

        with rasterio.open(path) as source:
            if (
                source.count != len(cfg.sentinel1_polarizations)
                or source.width != grid.width
                or source.height != grid.height
                or source.crs is None
                or tuple(source.descriptions) != tuple(cfg.sentinel1_polarizations)
            ):
                return None
            expected = dd.grid_signature(
                grid.crs, grid.affine, grid.width, grid.height
            )
            actual = dd.grid_signature(
                source.crs, source.transform, source.width, source.height
            )
            if not dd.grids_match(expected, actual):
                return None
            return source.read()
    except Exception:
        return None


def _load_item(item: Any, grid: GridSpec, cfg: Any) -> np.ndarray:
    try:
        import odc.stac
        import planetary_computer
        from odc.geo.geobox import GeoBox
    except ImportError as exc:
        raise Sentinel1Error(
            "Sentinel-1 acquisition requires odc-stac, xarray and "
            "planetary-computer. (%s)" % (exc,)
        ) from exc
    signed = planetary_computer.sign(item)
    geobox = GeoBox((grid.height, grid.width), grid.affine, grid.crs)
    dataset = odc.stac.load(
        [signed],
        bands=list(cfg.sentinel1_polarizations),
        geobox=geobox,
        resampling="bilinear",
        chunks=None,
        fail_on_error=True,
    )

    def single_time(data: Any) -> Any:
        if "time" in data.dims:
            return data.isel(time=0, drop=True)
        return data

    arrays = [
        np.asarray(single_time(dataset[pol]).values, dtype=np.float32)
        for pol in cfg.sentinel1_polarizations
    ]
    return np.stack(arrays, axis=0)


def run_sentinel1(
    cfg: Any,
    grid: GridSpec,
    window: Sequence[Any],
    paths: PlotPaths,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Acquire Sentinel-1 RTC scenes; any failure is returned as status failed."""
    try:
        if not bool(cfg.sentinel1_enabled):
            return {
                "status": "skipped",
                "error": None,
                "n_items": 0,
                "dir": None,
                "details": {"reason": "sentinel1_enabled is false"},
            }
        try:
            import planetary_computer
            import pystac_client
        except ImportError as exc:
            raise Sentinel1Error(
                "Sentinel-1 acquisition requires pystac-client and "
                "planetary-computer. (%s)" % (exc,)
            ) from exc
        catalog = pystac_client.Client.open(cfg.planetary_computer_stac_url)
        start, end = window
        search = catalog.search(
            collections=[cfg.sentinel1_collection],
            bbox=_bbox_lonlat(grid),
            datetime="%sT00:00:00Z/%sT23:59:59Z"
            % (start.isoformat(), end.isoformat()),
        )
        items = sorted(
            list(search.items()),
            key=lambda item: (
                str(getattr(item, "id", "")),
                str((item.to_dict().get("properties") or {}).get("datetime", "")),
            ),
        )
        if not items:
            raise Sentinel1Error(
                "No Sentinel-1 RTC scenes found in the acquisition window."
            )
        paths.s1_dir.mkdir(parents=True, exist_ok=True)
        records: list[dict[str, Any]] = []
        for item in items:
            item_id = str(getattr(item, "id", ""))
            file_name = scene_file_name(item_id)
            target = paths.s1_dir / file_name
            properties = item.to_dict().get("properties") or {}
            array = None if overwrite else _read_existing_scene(target, grid, cfg)
            if array is None:
                array = _load_item(item, grid, cfg)
                write_raster_atomic(
                    target,
                    array,
                    grid,
                    dtype="float32",
                    nodata=-9999.0,
                    descriptions=list(cfg.sentinel1_polarizations),
                    predictor=3,
                )
            finite = np.all(np.isfinite(array), axis=0) & np.all(array > -9000.0, axis=0)
            fraction = (
                float(np.count_nonzero(finite)) / float(finite.size)
                if finite.size
                else 0.0
            )
            records.append(
                {
                    "scene_id": item_id,
                    "datetime_utc": _dt(properties.get("datetime")),
                    "sat:orbit_state": properties.get("sat:orbit_state"),
                    "sat:relative_orbit": properties.get("sat:relative_orbit"),
                    "platform": properties.get("platform") or "",
                    "polarizations": list(cfg.sentinel1_polarizations),
                    "file": file_name,
                    "valid_fraction": float(fraction),
                }
            )
        records.sort(key=lambda rec: (rec["datetime_utc"], rec["scene_id"]))
        index = {
            "schema_version": "1.0",
            "grid_ref": "../grid.json",
            "collection": cfg.sentinel1_collection,
            "polarizations": list(cfg.sentinel1_polarizations),
            "storage": "float32 linear gamma0 power, nodata -9999",
            "scenes": records,
        }
        write_json_atomic(paths.s1_index, index)
        return {
            "status": "ok",
            "error": None,
            "n_items": len(records),
            "dir": str(paths.s1_dir),
            "details": {"index": str(paths.s1_index), "collection": cfg.sentinel1_collection},
        }
    except Exception as exc:
        return {
            "status": "failed",
            "error": "%s: %s" % (type(exc).__name__, exc),
            "n_items": 0,
            "dir": None,
            "details": {},
        }
