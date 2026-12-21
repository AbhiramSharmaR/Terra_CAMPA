"""Site thumbnail: the full cached grid rendered at native resolution.

Never uses a "latest run".  The scene is chosen from the prepared source cache
by acquisition date (bounded by the manifest window end), rendered at native
resolution with nearest-neighbour resampling (no upscaling), overlaid with a
boundary outline in the site colour, and cached under
``geocam_cache/sites/{site_id}/``.
"""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from PIL import Image, ImageDraw

from ..rasters import scene_date_from_name
from .models import ThumbnailMeta
from .stretch import load_or_compute_site_stretch, stretch_for_bands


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
    bbox_lonlat: list[float] | None = None,
) -> tuple[bytes, int, int, list[list[float]] | None, float | None]:
    """Render the full grid at native resolution (no warp, no upscaling).

    Rendering in the source CRS keeps the thumbnail exactly the size of the
    cached grid (461 × 461 for the example plots).  Nearest-neighbour is
    inherent: no resampling is performed at all.

    Returns ``(png_bytes, width, height, corners_lonlat, resolution_m)``.
    """
    from rasterio.warp import transform as warp_transform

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

        arrays = [dataset.read(index, masked=True) for index in band_indices]
        height, width = arrays[0].shape
        stretch_map = stretch_for_bands(stretch, band_names)
        channels = []
        valid_mask = np.zeros((height, width), dtype=bool)
        for array, name in zip(arrays, band_names):
            mask = np.ma.getmaskarray(array)
            values = array.astype("float32").filled(np.nan)
            valid_mask = valid_mask | (~mask)
            p2, p98 = stretch_map[name]
            span = max(p98 - p2, 1e-6)
            scaled = np.clip((values - p2) / span, 0.0, 1.0)
            scaled = np.where(np.isfinite(scaled), scaled, 0.0)
            scaled = np.power(scaled, 1.0 / 1.1)
            channels.append((scaled * 255.0).astype("uint8"))
        rgba = np.zeros((height, width, 4), dtype="uint8")
        rgba[..., 0] = channels[0]
        rgba[..., 1] = channels[1]
        rgba[..., 2] = channels[2]
        rgba[..., 3] = np.where(valid_mask, 255, 0).astype("uint8")

        corners: list[list[float]] | None = None
        if dataset.crs is not None:
            left, bottom, right, top = dataset.bounds
            xs = [left, right, right, left]
            ys = [top, top, bottom, bottom]
            lons, lats = warp_transform(dataset.crs, "EPSG:4326", xs, ys)
            corners = [[round(float(lon), 6), round(float(lat), 6)] for lon, lat in zip(lons, lats)]
        resolution_m = None
        if dataset.transform and dataset.transform.a:
            resolution_m = round(abs(float(dataset.transform.a)), 4)

    buffer = io.BytesIO()
    Image.fromarray(rgba).save(buffer, format="PNG")
    return buffer.getvalue(), width, height, corners, resolution_m


def _draw_boundary_outline(
    image: Image.Image,
    bbox_lonlat: list[float] | None,
    corners: list[list[float]] | None,
    colour: str,
    width_px: int = 3,
) -> Image.Image:
    """Draw the site boundary outline on the thumbnail image.

    The boundary is projected from lon/lat into the thumbnail pixel space using
    the thumbnail's geographic corners (top-left → top-right → bottom-right →
    bottom-left).  When corners are unavailable the outline is skipped.
    """
    if not bbox_lonlat or not corners or len(corners) != 4:
        return image
    (tl_x, tl_y), (tr_x, tr_y), (br_x, br_y), (bl_x, bl_y) = corners
    img_w, img_h = image.size

    def project(lon: float, lat: float) -> tuple[float, float]:
        # Bilinear interpolation in the lon/lat->pixel space using the four
        # corners.  Solve for (u, v) in [0,1]x[0,1] then map to pixels.
        # Use a simple Newton-style solve via the two edge interpolations.
        # Corners: TL, TR, BR, BL
        # Top edge: TL + u*(TR-TL); Bottom edge: BL + u*(BR-BL)
        # Left edge: TL + v*(BL-TL); Right edge: TR + v*(BR-TR)
        # Solve bilinear: P = TL*(1-u)*(1-v) + TR*u*(1-v) + BR*u*v + BL*(1-u)*v
        # Approximate with iterative refinement.
        u = 0.5
        v = 0.5
        for _ in range(16):
            px = (
                tl_x * (1 - u) * (1 - v)
                + tr_x * u * (1 - v)
                + br_x * u * v
                + bl_x * (1 - u) * v
            )
            py = (
                tl_y * (1 - u) * (1 - v)
                + tr_y * u * (1 - v)
                + br_y * u * v
                + bl_y * (1 - u) * v
            )
            # Partial derivatives w.r.t. u and v
            dpx_du = -(tl_x) * (1 - v) + tr_x * (1 - v) + br_x * v - bl_x * v
            dpx_dv = -(tl_x) * (1 - u) - tr_x * u + br_x * u + bl_x * (1 - u)
            dpy_du = -(tl_y) * (1 - v) + tr_y * (1 - v) + br_y * v - bl_y * v
            dpy_dv = -(tl_y) * (1 - u) - tr_y * u + br_y * u + bl_y * (1 - u)
            det = dpx_du * dpy_dv - dpx_dv * dpy_du
            if abs(det) < 1e-12:
                break
            fu = px - lon
            fv = py - lat
            du = (dpy_dv * fu - dpx_dv * fv) / det
            dv = (-dpy_du * fu + dpx_du * fv) / det
            u = min(1.0, max(0.0, u + du))
            v = min(1.0, max(0.0, v + dv))
        return u * img_w, v * img_h

    draw = ImageDraw.Draw(image)
    ring = bbox_lonlat
    # ring is [left, bottom, right, top]; build clockwise polygon from TL.
    polygon = [
        project(ring[0], ring[3]),  # top-left
        project(ring[2], ring[3]),  # top-right
        project(ring[2], ring[1]),  # bottom-right
        project(ring[0], ring[1]),  # bottom-left
    ]
    draw.polygon(polygon, outline=colour, width=width_px)
    return image


def get_thumbnail(
    *,
    site_id: str,
    source_dir: str | Path,
    cache_root: str | Path,
    bbox_lonlat: list[float] | None,
    accent_color: str | None = None,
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
    key = {
        "scene": scene.name,
        "scene_sha256": scene_hash,
        "bbox": bbox_key,
        "accent": accent_color or "",
        "render_version": 3,
    }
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
        # Full cached grid extent at native resolution (never cropped to the
        # boundary); the boundary is outlined on top using the grid corners.
        png_bytes, width, height, corners, resolution_m = _render_thumbnail(
            scene, stretch, None
        )
        # Overlay the boundary outline in the site colour.
        if bbox_lonlat:
            image = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
            outline_colour = accent_color or "#1F3D2B"
            image = _draw_boundary_outline(image, bbox_lonlat, corners, outline_colour)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            png_bytes = buffer.getvalue()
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
    # Coverage in km across: grid width × resolution / 1000.
    coverage_km = None
    if width and resolution_m:
        coverage_km = round(width * float(resolution_m) / 1000.0, 1)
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
        corners=corners,
        resolution_m=resolution_m,
        coverage_km=coverage_km,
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