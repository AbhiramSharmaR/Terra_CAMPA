"""Sentinel-2 per-scene acquisition for the audit grid.

The network/STAC/odc layer is isolated behind ``load_scene_odc`` and an
injectable catalog + loader. Pure record, masking and index assembly helpers
are kept separate so the offline tests can exercise the full control flow with
fake arrays.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from ..cache import PlotPaths, write_json_atomic, write_raster_atomic
from ..schemas import S2_INDEX_SCHEMA_VERSION

import src.data.download_data as dd


class Sentinel2Error(RuntimeError):
    """Fatal Sentinel-2 acquisition error."""


STORAGE_DESCRIPTION = (
    "uint16 surface reflectance x 10000, nodata 0, invalid pixels "
    "(SCL-masked) = 0, valid pixels clipped to >= 1"
)


def _as_datetime_text(item: Any) -> str:
    value = dd.normalized_sensing_datetime(item) or dd.scene_datetime(item) or ""
    if not value:
        return ""
    if value.endswith("+00:00"):
        value = value[:-6] + "Z"
    return value


def _properties(item: Any) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return dict(item.get("properties") or {})
    to_dict = getattr(item, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict().get("properties") or {})
    return {}


def _scene_id(item: Any) -> str:
    if isinstance(item, Mapping):
        return str(item.get("id", ""))
    return str(getattr(item, "id", ""))


def scene_file_name(scene_id: str) -> str:
    """Return a Windows-safe, deterministic scene filename."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(scene_id)).strip("._")
    if not safe:
        safe = "scene"
    if len(safe) > 180:
        import hashlib

        safe = safe[:150] + "_" + hashlib.sha256(scene_id.encode("utf-8")).hexdigest()[:16]
    return safe + ".tif"


def build_scene_record(item: Any) -> dict[str, Any]:
    """Build one contract 2.6 scene record from a STAC item or mapping."""
    offset_dn, offset_method = dd.select_boa_offset(item)
    props = _properties(item)
    baseline = props.get("s2:processing_baseline")
    return {
        "scene_id": _scene_id(item),
        "datetime_utc": _as_datetime_text(item),
        "platform": dd.scene_platform(item) or "",
        "mgrs_tile": dd.scene_mgrs_tile(item) or "",
        "cloud_cover_scene": dd.scene_cloud_cover(item),
        "processing_baseline": str(baseline) if baseline is not None else "",
        "offset_dn": int(offset_dn),
        "offset_source": "metadata" if "metadata" in str(offset_method).lower() else "fallback",
        "file": scene_file_name(_scene_id(item)),
        "valid_fraction_region": 0.0,
        "valid_fraction_plot": 0.0,
        "skipped": False,
        "skip_reason": None,
    }


def prepare_scene_arrays(
    raw_bands: Any,
    scl: Any,
    offset_dn: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Apply the existing SCL mask, per-scene offset and uint16 semantics."""
    bands = np.asarray(raw_bands)
    scl_array = np.asarray(scl)
    if bands.ndim != 3:
        raise Sentinel2Error("Raw band array must be (bands, height, width).")
    if scl_array.shape != bands.shape[1:]:
        raise Sentinel2Error(
            "SCL shape %s does not match band shape %s."
            % (scl_array.shape, bands.shape[1:])
        )
    valid = dd.build_scl_valid_mask(scl_array)
    corrected = np.empty(bands.shape, dtype=np.float32)
    for index in range(bands.shape[0]):
        corrected[index] = dd.apply_scene_offset(
            bands[index], int(offset_dn), valid
        )
    stored = dd.finalize_composite(corrected, valid.astype(np.uint8))
    return stored, valid


def compute_valid_fractions(
    stored: Any,
    plot_mask: Any | None,
) -> tuple[float, float]:
    """Compute valid fractions over the whole grid and the plot pixels."""
    array = np.asarray(stored)
    if array.ndim == 3:
        valid = np.all(array > 0, axis=0)
    else:
        valid = np.asarray(array) > 0
    region_fraction = float(np.count_nonzero(valid)) / float(valid.size) if valid.size else 0.0
    if plot_mask is None:
        return region_fraction, 0.0
    mask = np.asarray(plot_mask) > 0
    n_plot = int(np.count_nonzero(mask))
    plot_fraction = (
        float(np.count_nonzero(valid & mask)) / float(n_plot) if n_plot else 0.0
    )
    return region_fraction, plot_fraction


def should_skip_scene(valid_fraction_region: float, min_fraction: float) -> tuple[bool, str | None]:
    """Pure skip rule for a scene below the configured regional coverage."""
    if float(valid_fraction_region) < float(min_fraction):
        return True, "valid_fraction_region_below_minimum"
    return False, None


def assemble_index(
    *,
    cfg: Any,
    search: Mapping[str, Any],
    scenes: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Assemble the contract 2.6 index, with deterministic scene ordering."""
    ordered = sorted(
        (dict(record) for record in scenes),
        key=lambda record: (str(record.get("datetime_utc", "")), str(record.get("scene_id", ""))),
    )
    payload = {
        "schema_version": S2_INDEX_SCHEMA_VERSION,
        "grid_ref": "../grid.json",
        "bands": list(cfg.bands),
        "storage": STORAGE_DESCRIPTION,
        "scl_valid_classes": list(dd.SCL_VALID_CLASSES),
        "search": dict(search),
        "scenes": ordered,
    }
    return payload


def _read_existing_scene(path: Path, grid: Any, cfg: Any) -> np.ndarray | None:
    """Return a cached scene only when it matches the grid and band contract."""
    if not path.is_file():
        return None
    try:
        import rasterio

        with rasterio.open(path) as source:
            if (
                source.count != len(cfg.bands)
                or source.width != grid.width
                or source.height != grid.height
                or source.crs is None
                or source.crs.to_string() != grid.crs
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
            if tuple(source.descriptions) != tuple(cfg.bands):
                return None
            return source.read()
    except Exception:
        return None


def _load_with_retry(
    loader: Callable[[Any, Any, Any], tuple[np.ndarray, np.ndarray]],
    item: Any,
    grid: Any,
    cfg: Any,
    attempts: int = 3,
) -> tuple[np.ndarray, np.ndarray]:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return loader(item, grid, cfg)
        except Exception as exc:  # network/odc transient errors
            last_error = exc
            if attempt < attempts:
                time.sleep(0.5 * (2 ** (attempt - 1)))
    raise Sentinel2Error(
        "Sentinel-2 scene %s failed after %d attempts: %s"
        % (_scene_id(item), attempts, last_error)
    )


def load_scene_odc(item: Any, grid: Any, cfg: Any) -> tuple[np.ndarray, np.ndarray]:
    """Load one signed STAC item onto the exact audit grid with odc-stac.

    This is the only network/odc entry point. It is deliberately single-item:
    one load call can never mix processing-baseline offsets.
    """
    try:
        import odc.stac
        import planetary_computer
        from odc.geo.geobox import GeoBox
    except ImportError as exc:
        raise Sentinel2Error(
            "Sentinel-2 acquisition requires odc-stac, xarray and "
            "planetary-computer. Install requirements-data.txt. (%s)" % (exc,)
        ) from exc

    signed = planetary_computer.sign(item)
    geobox = GeoBox((grid.height, grid.width), grid.affine, grid.crs)
    resampling = {str(band): "bilinear" for band in cfg.bands}
    resampling["SCL"] = "nearest"
    dataset = odc.stac.load(
        [signed],
        bands=list(cfg.bands) + ["SCL"],
        geobox=geobox,
        resampling=resampling,
        chunks=None,
        fail_on_error=True,
    )
    expected = dd.grid_signature(grid.crs, grid.affine, grid.width, grid.height)
    dd.assert_same_grid(
        expected,
        dd.dataset_grid_signature(dataset),
        "planned audit grid",
        "loaded Sentinel-2 grid",
    )

    def single_time(data: Any) -> Any:
        if "time" in data.dims:
            return data.isel(time=0, drop=True)
        return data

    bands = np.stack(
        [np.asarray(single_time(dataset[band]).values) for band in cfg.bands],
        axis=0,
    )
    scl = np.asarray(single_time(dataset["SCL"]).values)
    return bands, scl


def _bbox_lonlat_for_grid(grid: Any) -> list[float]:
    from rasterio.warp import transform_bounds

    left, bottom, right, top = grid.bounds
    west, south, east, north = transform_bounds(
        grid.crs, "EPSG:4326", left, bottom, right, top, densify_pts=21
    )
    return [float(west), float(south), float(east), float(north)]


def _open_catalog(cfg: Any) -> Any:
    try:
        import pystac_client
    except ImportError as exc:
        raise Sentinel2Error(
            "Sentinel-2 search requires pystac-client. Install "
            "requirements-data.txt. (%s)" % (exc,)
        ) from exc
    return pystac_client.Client.open(cfg.planetary_computer_stac_url)


def run_sentinel2(
    cfg: Any,
    grid: Any,
    window: Sequence[date],
    paths: PlotPaths,
    *,
    catalog: Any = None,
    load_scene: Callable[[Any, Any, Any], tuple[np.ndarray, np.ndarray]] | None = None,
    max_scenes: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Acquire all selected Sentinel-2 scenes and write the S2 index."""
    start, end = window
    if catalog is None:
        catalog = _open_catalog(cfg)
    loader = load_scene or load_scene_odc
    bbox = _bbox_lonlat_for_grid(grid)
    try:
        provenance = dd.search_sentinel2_scenes_with_provenance(
            catalog,
            bbox,
            start,
            end,
            float(cfg.scene_cloud_cover_max),
        )
    except Exception as exc:
        raise Sentinel2Error("Sentinel-2 scene search failed: %s" % (exc,)) from exc

    items = list(provenance["items"])
    if max_scenes is not None:
        if int(max_scenes) <= 0:
            raise Sentinel2Error("max_scenes must be a positive integer.")
        items = items[: int(max_scenes)]
    if not items:
        raise Sentinel2Error("No Sentinel-2 scenes remained after selection.")

    plot_mask = None
    if paths.plot_mask.is_file():
        import rasterio

        with rasterio.open(paths.plot_mask) as source:
            plot_mask = source.read(1)

    paths.s2_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    for item in items:
        records.append(build_scene_record(item))

    def process_one(pair: tuple[int, Any]) -> dict[str, Any]:
        index, item = pair
        record = dict(records[index])
        file_name = record["file"]
        target = paths.s2_dir / file_name
        stored = None if overwrite else _read_existing_scene(target, grid, cfg)
        if stored is None:
            raw_bands, scl = _load_with_retry(loader, item, grid, cfg)
            stored, _ = prepare_scene_arrays(raw_bands, scl, int(record["offset_dn"]))
        region_fraction, plot_fraction = compute_valid_fractions(stored, plot_mask)
        record["valid_fraction_region"] = float(region_fraction)
        record["valid_fraction_plot"] = float(plot_fraction)
        skip, reason = should_skip_scene(
            region_fraction, float(cfg.min_region_valid_fraction)
        )
        record["skipped"] = bool(skip)
        record["skip_reason"] = reason
        if skip:
            record["file"] = None
            return record
        if stored is None:
            raise Sentinel2Error("Internal error: no scene array for %s" % file_name)
        write_raster_atomic(
            target,
            stored,
            grid,
            dtype="uint16",
            nodata=0,
            descriptions=list(cfg.bands),
            predictor=2,
        )
        return record

    workers = max(1, int(cfg.max_workers))
    if workers == 1:
        processed = [process_one(pair) for pair in enumerate(items)]
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            processed = list(executor.map(process_one, enumerate(items)))

    search_payload = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "cloud_cover_max": float(cfg.scene_cloud_cover_max),
        "max_scenes": int(max_scenes) if max_scenes is not None else None,
        "scenes_discovered": int(provenance.get("discovered_count", len(items))),
        "scenes_after_cloud_filter": int(
            provenance.get("after_cloud_filter_count", len(items))
        ),
        "duplicate_scenes_discarded": int(
            provenance.get("duplicate_discarded_count", 0)
        ),
        "unique_scenes_retained": int(provenance.get("retained_count", len(items))),
        "scenes_after_max_scenes": len(items),
        "discarded_scenes": list(provenance.get("discarded_scenes") or []),
    }
    index = assemble_index(cfg=cfg, search=search_payload, scenes=processed)
    write_json_atomic(paths.s2_index, index)
    written = sum(1 for record in processed if not record["skipped"])
    skipped = len(processed) - written
    return {
        "status": "ok",
        "error": None,
        "n_items": int(len(processed)),
        "dir": str(paths.s2_dir),
        "details": {
            "index": str(paths.s2_index),
            "written_scenes": int(written),
            "skipped_scenes": int(skipped),
            "max_scenes": int(max_scenes) if max_scenes is not None else None,
            "scenes_discovered": search_payload["scenes_discovered"],
            "unique_scenes_retained": search_payload["unique_scenes_retained"],
        },
    }
