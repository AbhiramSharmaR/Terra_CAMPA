"""Site thumbnail: the most recent source-cache scene, chosen by manifest date.

Never uses a "latest run".  The scene is chosen from the prepared source cache
by acquisition date (bounded by the manifest window end), rendered as a ~640 px
true-colour image clipped to the padded site boundary, and cached under
``geocam_cache/sites/{site_id}/``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import rasterio
from rasterio.io import MemoryFile

from ..rasters import scene_date_from_name
from .models import ThumbnailMeta
from .render import render_rgb, write_png
from .stretch import load_or_compute_site_stretch, stretch_for_bands

_MAX_SIDE = 640


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_manifest_date(source_dir: Path) -> str | None:
    for pattern in ("cache/*/acquisition_manifest.json", "acquisition_manifest.json"):
        for path in sorted(source_dir.glob(pattern)):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            window = payload.get("window") or {}
            end = window.get("end")
            if end:
                return str(end)
    return None


def _scene_dir(source_dir: Path) -> Path | None:
    for pattern in ("cache/*/s2", "s2"):
        for candidate in sorted(source_dir.glob(pattern)):
            if candidate.is_dir() and any(candidate.glob("*.tif")):
                return candidate
    return None


def choose_scene(source_dir: Path) -> tuple[Path, str] | None:
    scene_dir = _scene_dir(source_dir)
    if scene_dir is None:
        return None
    manifest_end = _source_manifest_date(source_dir)
    dated: list[tuple[str, Path]] = []
    for path in scene_dir.glob("*.tif"):
        date = scene_date_from_name(path.name)
        if date:
            dated.append((date, path))
    if not dated:
        return None
    if manifest_end:
        within = [item for item in dated if item[0] <= manifest_end]
        if within:
            dated = within
    dated.sort(key=lambda item: (item[0], item[1].name))
    date, path = dated[-1]
    return path, date


def _sensor(name: str) -> str:
    if name.startswith("S2A"):
        return "Sentinel-2A"
    if name.startswith("S2B"):
        return "Sentinel-2B"
    if name.startswith("S2C"):
        return "Sentinel-2C"
    return "Sentinel-2"


def _pad_bbox(bbox: list[float], fraction: float = 0.1) -> list[float]:
    left, bottom, right, top = bbox
    dx = (right - left) * fraction
    dy = (top - bottom) * fraction
    return [left - dx, bottom - dy, right + dx, top + dy]


def _window_for_bbox(dataset, bbox_lonlat: list[float]):
    from rasterio.warp import transform_bounds

    if dataset.crs is None:
        return None
    left, bottom, right, top = transform_bounds(
        "EPSG:4326", dataset.crs, *bbox_lonlat, densify_pts=21
    )
    window = dataset.window(left, bottom, right, top)
    # Clamp to the raster and round outward.
    col_off = max(0, int(window.col_off))
    row_off = max(0, int(window.row_off))
    col_end = min(dataset.width, int(window.col_off + window.width) + 1)
    row_end = min(dataset.height, int(window.row_off + window.height) + 1)
    if col_end <= col_off or row_end <= row_off:
        return None
    from rasterio.windows import Window

    return Window(col_off, row_off, col_end - col_off, row_end - row_off)


def _render_thumbnail(
    scene: Path,
    stretch: dict[str, Any],
    bbox_lonlat: list[float] | None,
) -> tuple[bytes, int, int]:
    with rasterio.open(scene) as dataset:
        descriptions = [d or "" for d in dataset.descriptions]
        lookup = {name: i for i, name in enumerate(descriptions, start=1) if name}
        bands = ["B04", "B03", "B02"]
        if any(b not in lookup for b in bands):
            band_indices = [1, 2, 3]
            band_names = ["band_1", "band_2", "band_3"]
        else:
            band_indices = [lookup[b] for b in bands]
            band_names = bands
        window = _window_for_bbox(dataset, bbox_lonlat) if bbox_lonlat else None
        profile = dataset.profile.copy()
        if window is not None:
            transform = dataset.window_transform(window)
            arrays = [
                dataset.read(index, window=window, masked=True).filled(0)
                for index in band_indices
            ]
            height = arrays[0].shape[0]
            width = arrays[0].shape[1]
        else:
            transform = dataset.transform
            arrays = [dataset.read(index, masked=True).filled(0) for index in band_indices]
            height = dataset.height
            width = dataset.width
        profile.update(
            driver="GTiff",
            count=len(arrays),
            height=height,
            width=width,
            transform=transform,
            dtype=arrays[0].dtype,
            nodata=0,
        )
        with MemoryFile() as memory:
            with memory.open(**profile) as mem:
                for index, array in enumerate(arrays, start=1):
                    mem.write(array, index)
                    mem.set_band_description(index, band_names[index - 1])
            with memory.open() as mem:
                stretch_map = stretch_for_bands(stretch, band_names)
                rendered = render_rgb(
                    mem, [1, 2, 3], stretch_map, band_names, max_side=_MAX_SIDE, gamma=1.1,
                    target_px=_MAX_SIDE,
                )
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.fromarray(rendered.rgba).save(buffer, format="PNG")
    return buffer.getvalue(), rendered.width, rendered.height


def get_thumbnail(
    *,
    site_id: str,
    source_dir: str | Path,
    cache_root: str | Path,
    bbox_lonlat: list[float] | None,
) -> tuple[bytes | None, ThumbnailMeta]:
    source = Path(source_dir).resolve()
    store = Path(cache_root) / "sites" / site_id
    png_path = store / "thumbnail.png"
    meta_path = store / "thumbnail.json"
    chosen = choose_scene(source)
    if chosen is None:
        return None, ThumbnailMeta(
            site_id=site_id,
            available=False,
            status="not_produced",
            reason="the prepared source cache contains no Sentinel-2 scenes",
        )
    scene, date = chosen
    try:
        scene_hash = _sha256_file(scene)
    except OSError:
        scene_hash = ""
    bbox_key = hashlib.sha256(
        json.dumps(_pad_bbox(bbox_lonlat) if bbox_lonlat else None).encode("utf-8")
    ).hexdigest()[:16]
    key = {"scene": scene.name, "scene_sha256": scene_hash, "bbox": bbox_key, "render_version": 2}
    if png_path.is_file() and meta_path.is_file():
        try:
            cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached_meta = None
        if isinstance(cached_meta, dict) and all(
            cached_meta.get(k) == v for k, v in key.items()
        ):
            meta = ThumbnailMeta.model_validate(cached_meta["meta"])
            meta.url = "/api/v1/campa/sites/%s/thumbnail" % site_id
            return png_path.read_bytes(), meta

    try:
        stretch = load_or_compute_site_stretch(source, site_id, cache_root)
        png_bytes, width, height = _render_thumbnail(
            scene, stretch, _pad_bbox(bbox_lonlat) if bbox_lonlat else None
        )
    except Exception as exc:
        return None, ThumbnailMeta(
            site_id=site_id,
            available=False,
            status="error",
            reason="thumbnail rendering failed: %s" % exc,
        )
    store.mkdir(parents=True, exist_ok=True)
    png_path.write_bytes(png_bytes)
    digest = hashlib.sha256(png_bytes).hexdigest()
    meta = ThumbnailMeta(
        site_id=site_id,
        available=True,
        status="ok",
        sensor=_sensor(scene.name),
        date=date,
        source="%s (prepared source cache)" % scene.name,
        url="/api/v1/campa/sites/%s/thumbnail" % site_id,
        sha256=digest,
        width=width,
        height=height,
        caption="%s true colour - %s - %s" % (_sensor(scene.name), date, scene.name),
    )
    meta_path.write_text(
        json.dumps(
            {**key, "generated_utc": datetime.now(timezone.utc).isoformat(),
             "meta": meta.model_dump(mode="json")},
            indent=2,
            ensure_ascii=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return png_bytes, meta