"""Cache layout, grid construction and atomic output helpers."""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .hashing import canonical_json_bytes, sha256_hex
from .schemas import GridSpec, SchemaError


class CacheError(RuntimeError):
    """User-facing cache/layout error."""


def window_payload(window: Sequence[Any] | Mapping[str, Any]) -> dict[str, str]:
    """Normalise a window to ``{"start": ..., "end": ...}`` ISO strings."""
    if isinstance(window, Mapping):
        start = window.get("start")
        end = window.get("end")
    else:
        if len(window) != 2:
            raise CacheError("window must contain start and end.")
        start, end = window
    if isinstance(start, date):
        start = start.isoformat()
    if isinstance(end, date):
        end = end.isoformat()
    return {"start": str(start), "end": str(end)}


def compute_cache_key(
    boundary_sha256: str,
    window: Sequence[Any] | Mapping[str, Any],
    grid: GridSpec | Mapping[str, Any],
    acquisition_fingerprint: str,
    max_scenes: int | None,
) -> str:
    """Full SHA-256 cache key for the data stack."""
    grid_payload = grid.to_dict() if isinstance(grid, GridSpec) else dict(grid)
    payload = {
        "schema_version": "1.0",
        "boundary_sha256": str(boundary_sha256),
        "window": window_payload(window),
        "grid": grid_payload,
        "acquisition_fingerprint": str(acquisition_fingerprint),
        "max_scenes": int(max_scenes) if max_scenes is not None else None,
    }
    return sha256_hex(canonical_json_bytes(payload))


@dataclass
class PlotPaths:
    """All paths for one plot, including a specific cache key."""

    out_root: Path
    plot_id: str
    cache_key: str | None = None

    def __post_init__(self) -> None:
        self.out_root = Path(self.out_root)
        if self.cache_key is not None and len(self.cache_key) < 16:
            raise CacheError("cache_key must have at least 16 hexadecimal characters.")

    @property
    def plot_dir(self) -> Path:
        return self.out_root / self.plot_id

    @property
    def plot_json(self) -> Path:
        return self.plot_dir / "plot.json"

    @property
    def boundary_geojson(self) -> Path:
        return self.plot_dir / "boundary.geojson"

    @property
    def boundary_report(self) -> Path:
        return self.plot_dir / "boundary_report.json"

    @property
    def cache_root(self) -> Path:
        return self.plot_dir / "cache"

    @property
    def cache_dir(self) -> Path:
        if self.cache_key is None:
            raise CacheError("No cache key was supplied.")
        return self.cache_root / self.cache_key[:16]

    @property
    def grid_json(self) -> Path:
        return self.cache_dir / "grid.json"

    @property
    def plot_mask(self) -> Path:
        return self.cache_dir / "plot_mask.tif"

    @property
    def manifest(self) -> Path:
        return self.cache_dir / "acquisition_manifest.json"

    @property
    def s2_dir(self) -> Path:
        return self.cache_dir / "s2"

    @property
    def s2_index(self) -> Path:
        return self.s2_dir / "index.json"

    @property
    def worldcover_dir(self) -> Path:
        return self.cache_dir / "worldcover"

    @property
    def worldcover_raster(self) -> Path:
        return self.worldcover_dir / "worldcover_gs.tif"

    @property
    def s1_dir(self) -> Path:
        return self.cache_dir / "s1"

    @property
    def s1_index(self) -> Path:
        return self.s1_dir / "index.json"

    @property
    def rainfall_dir(self) -> Path:
        return self.cache_dir / "rainfall"

    @property
    def chirps_csv(self) -> Path:
        return self.rainfall_dir / "chirps_monthly.csv"

    @property
    def hansen_dir(self) -> Path:
        return self.cache_dir / "hansen"

    @property
    def hansen_raster(self) -> Path:
        return self.hansen_dir / "hansen_gfc.tif"

    @property
    def external_chirps_dir(self) -> Path:
        return self.out_root / "_external" / "chirps"


def write_atomic(path: str | Path, payload: bytes) -> None:
    """Write bytes to a temporary sibling and atomically replace the target."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    try:
        if temporary.exists():
            temporary.unlink()
        with temporary.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def _json_safe(value: Any) -> Any:
    """Recursively convert non-finite numbers to null for strict JSON.

    Statistical outputs legitimately contain NaN when an interval is
    unavailable.  The contract represents unavailable values as JSON ``null``
    instead of emitting non-standard ``NaN`` tokens.
    """
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def write_json_atomic(path: str | Path, payload: Mapping[str, Any]) -> None:
    text = (
        json.dumps(_json_safe(payload), indent=2, ensure_ascii=True, allow_nan=False)
        + "\n"
    )
    write_atomic(path, text.encode("utf-8"))


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_raster_atomic(
    path: str | Path,
    array: Any,
    grid: GridSpec,
    *,
    dtype: str,
    nodata: int | float | None,
    descriptions: Sequence[str],
    predictor: int = 1,
) -> None:
    """Write a tiled/deflated GeoTIFF atomically on ``grid``."""
    import rasterio

    data = np.asarray(array)
    count = len(descriptions)
    if data.ndim == 2:
        data = data[np.newaxis, ...]
    expected = (count, grid.height, grid.width)
    if data.shape != expected:
        raise CacheError(
            "Refusing to write %s: array shape %s does not match %s."
            % (Path(path).name, data.shape, expected)
        )
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    profile: dict[str, Any] = {
        "driver": "GTiff",
        "height": int(grid.height),
        "width": int(grid.width),
        "count": int(count),
        "dtype": dtype,
        "crs": grid.crs,
        "transform": grid.affine,
        "compress": "deflate",
        "predictor": int(predictor),
        "BIGTIFF": "IF_SAFER",
    }
    if nodata is not None:
        profile["nodata"] = nodata
    if grid.width >= 256 and grid.height >= 256:
        profile["tiled"] = True
        profile["blockxsize"] = 256
        profile["blockysize"] = 256
    else:
        profile["tiled"] = False
    try:
        if temporary.exists():
            temporary.unlink()
        with rasterio.open(temporary, "w", **profile) as destination:
            destination.write(data)
            destination.descriptions = tuple(descriptions)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def build_grid_spec(
    bounds_utm: Sequence[float],
    cfg: Any,
    *,
    epsg: int | None = None,
) -> GridSpec:
    """Build an outward-snapped UTM grid covering the plot plus control ring."""
    if len(bounds_utm) != 4:
        raise CacheError("bounds_utm must have four values.")
    left, bottom, right, top = (float(v) for v in bounds_utm)
    if not (left < right and bottom < top):
        raise CacheError("bounds_utm must satisfy left < right and bottom < top.")
    resolution = float(cfg.resolution_m)
    buffer_m = float(cfg.control_outer_m) + float(cfg.acquisition_margin_m)
    left -= buffer_m
    right += buffer_m
    bottom -= buffer_m
    top += buffer_m
    left = math.floor(left / resolution) * resolution
    bottom = math.floor(bottom / resolution) * resolution
    right = math.ceil(right / resolution) * resolution
    top = math.ceil(top / resolution) * resolution
    width = int(round((right - left) / resolution))
    height = int(round((top - bottom) / resolution))
    if width <= 0 or height <= 0:
        raise CacheError("Computed an empty audit grid.")
    if epsg is None:
        raise CacheError("epsg is required for build_grid_spec.")
    transform = (resolution, 0.0, left, 0.0, -resolution, top)
    return GridSpec(
        epsg=int(epsg),
        transform=transform,
        width=width,
        height=height,
        resolution_m=resolution,
        bounds_utm=(left, bottom, right, top),
    )


def make_plot_mask(
    grid: GridSpec,
    geometry_utm: Any,
    min_plot_pixels: int,
) -> tuple[np.ndarray, bool, int]:
    """Rasterise the plot mask, escalating to all_touched for tiny plots.

    Returns ``(mask, all_touched, pixel_count)``. The caller records the flag
    so downstream phases know why a tiny plot has slightly generous pixels.
    """
    from rasterio.features import rasterize

    shape = (grid.height, grid.width)
    base = rasterize(
        [(geometry_utm, 1)],
        out_shape=shape,
        transform=grid.affine,
        fill=0,
        all_touched=False,
        dtype="uint8",
    )
    count = int(np.count_nonzero(base))
    if count >= int(min_plot_pixels):
        return base, False, count
    generous = rasterize(
        [(geometry_utm, 1)],
        out_shape=shape,
        transform=grid.affine,
        fill=0,
        all_touched=True,
        dtype="uint8",
    )
    return generous, True, int(np.count_nonzero(generous))


def is_complete(cache_dir: str | Path) -> bool:
    """A cache is complete exactly when its manifest exists and parses."""
    manifest = Path(cache_dir) / "acquisition_manifest.json"
    if not manifest.is_file():
        return False
    try:
        payload = read_json(manifest)
    except Exception:
        return False
    return isinstance(payload, dict)

def write_text_atomic(path: str | Path, text: str, encoding: str = "utf-8") -> None:
    """Write *text* to *path* atomically via a sibling temp file + rename.

    Creates parent directories as needed.  On Windows ``os.replace`` is atomic
    within the same volume; on POSIX it is always atomic.

    Previously copy-pasted as ``_write_text_atomic`` in both
    ``portfolio.py`` and ``demo_set.py``.
    """
    import tempfile

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        dir=str(target.parent), prefix=".tmp_", suffix=target.suffix
    )
    os.close(fd)
    try:
        Path(tmp).write_text(text, encoding=encoding)
        os.replace(tmp, target)
    finally:
        try:
            if Path(tmp).exists():
                Path(tmp).unlink()
        except OSError:
            pass
