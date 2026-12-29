"""Build the per-run map-preview index from a run's own workspace.

This is a post-run GeoCAM stage: it reads the run's copied source cache
(reflectance bands) and the pipeline's analysis rasters and writes PNG previews
under ``runs/{run_id}/previews/``.  If it fails, the run is unaffected.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import rasterio

from ..analysis_selection import select_newest_analysis
from ..jobs.artifact_index import artifact_id_for
from ..rasters import S2_BAND_ORDER, scene_date_from_name
from .models import (
    Legend,
    LegendStop,
    PreviewIndex,
    PreviewRecord,
)
from .render import (
    CHANGE_CLASSES,
    NDVI_STOPS,
    PERSISTS_CLASSES,
    legend_stops,
    render_categorical,
    render_index,
    render_rgb,
    write_png,
)
from .stretch import band_stretch, load_or_compute_site_stretch, stretch_for_bands

NDVI_MIN = -0.2
NDVI_MAX = 0.9


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _preview_id(run_id: str, relative_path: str, kind: str) -> str:
    payload = ("%s|%s|%s" % (run_id, relative_path, kind)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _record(
    *,
    run_id: str,
    source_path: str,
    kind: str,
    role: str,
    relative_png: str,
    corners: list[list[float]],
    legend: Legend,
    date: str | None,
    period: str | None,
    source_crs: str | None,
    source_resolution: float | None,
    stretch: dict[str, Any] | None,
    png_bytes: bytes,
    width: int,
    height: int,
    subtitle: str | None,
) -> PreviewRecord:
    pid = _preview_id(run_id, source_path, kind)
    run_sha = hashlib.sha256(
        (run_id + "|" + pid + "|").encode("utf-8") + png_bytes
    ).hexdigest()
    return PreviewRecord(
        preview_id=pid,
        run_id=run_id,
        source_artifact_id=artifact_id_for(run_id, source_path),
        kind=kind,
        role=role,  # type: ignore[arg-type]
        relative_path=relative_png,
        url="/api/v1/runs/%s/previews/%s.png" % (run_id, pid),
        date=date,
        period=period,
        corners=corners,
        legend=legend,
        source_crs=source_crs,
        source_resolution=source_resolution,
        stretch=stretch,
        sha256=run_sha,
        png_sha256=_sha256_bytes(png_bytes),
        source_path=source_path,
        width=width,
        height=height,
        subtitle=subtitle,
    )


def _colour_legend(description: str) -> Legend:
    return Legend(type="categorical", stops=[], description=description)


def _ndvi_legend() -> Legend:
    return Legend(
        type="sequential",
        stops=[LegendStop(value=value, color=colour) for value, colour in NDVI_STOPS],
        min=NDVI_MIN,
        max=NDVI_MAX,
        units="NDVI",
        description="Per-pixel NDVI; fixed display range %.2f to %.2f." % (NDVI_MIN, NDVI_MAX),
    )


def _class_legend(classes: dict[int, tuple[str, str | None]], description: str) -> Legend:
    stops = [
        LegendStop(value=float(code), color=colour, label=label)
        for code, (colour, label) in classes.items()
    ]
    return Legend(type="categorical", stops=stops, description=description)


def _composite_period(name: str) -> str | None:
    stem = Path(name).stem
    if stem.startswith("season_"):
        return stem.split("_", 1)[1]
    if "baseline" in stem:
        return "baseline"
    return None


def _render_output_raster(
    *, run_id: str, workspace: Path, path: Path, previews_dir: Path
) -> list[PreviewRecord]:
    relative = path.relative_to(workspace).as_posix()
    name = path.name.lower()
    records: list[PreviewRecord] = []
    with rasterio.open(path) as dataset:
        descriptions = [d or "" for d in dataset.descriptions]
        lowered = [d.lower() for d in descriptions]
        strategy: str | None = None
        band_index = 1
        legend: Legend | None = None
        classes: dict[int, tuple[str, str | None]] | None = None
        kind = "index"
        period = _composite_period(path.name)

        if "change_class" in name or "persists" in name:
            strategy = "categorical"
            if "persists" in name:
                classes = PERSISTS_CLASSES
                kind = "persistence_mask"
                legend = _class_legend(classes, "Pixels whose detected change persists to the last season.")
            else:
                classes = CHANGE_CLASSES
                kind = "change_class"
                legend = _class_legend(classes, "Pipeline change classes (control-adjusted pixel change).")
        elif any("ndvi" in d for d in lowered):
            strategy = "index"
            band_index = next(i for i, d in enumerate(lowered) if "ndvi" in d) + 1
            legend = _ndvi_legend()
            kind = "ndvi"
        elif "change_first_date" in name:
            # Date-encoded raster: not part of the blueprint layer list; skip.
            return []

        if strategy == "categorical" and classes is not None:
            rendered = render_categorical(dataset, band_index, classes)
        elif strategy == "index" and legend is not None:
            rendered = render_index(
                dataset, band_index, NDVI_STOPS, vmin=NDVI_MIN, vmax=NDVI_MAX
            )
        else:
            return []

    pid = _preview_id(run_id, relative, kind)
    relative_png = "previews/%s.png" % pid
    png_path = previews_dir / ("%s.png" % pid)
    write_png(png_path, rendered.rgba)
    png_bytes = png_path.read_bytes()
    records.append(
        _record(
            run_id=run_id,
            source_path=relative,
            kind=kind,
            role="output",
            relative_png=relative_png,
            corners=rendered.corners,
            legend=legend or _colour_legend(""),
            date=None,
            period=period,
            source_crs=rendered.source_crs,
            source_resolution=rendered.source_resolution,
            stretch=None,
            png_bytes=png_bytes,
            width=rendered.width,
            height=rendered.height,
            subtitle=descriptions[band_index - 1] if descriptions else None,
        )
    )
    return records


def _band_lookup(dataset) -> dict[str, int]:
    descriptions = [d or "" for d in dataset.descriptions]
    lookup: dict[str, int] = {}
    for index, name in enumerate(descriptions, start=1):
        if name:
            lookup[name] = index
    if not lookup:
        for index, name in enumerate(S2_BAND_ORDER, start=1):
            if index <= dataset.count:
                lookup[name] = index
    return lookup


def _sensor_for(name: str) -> str:
    if name.startswith("S2A"):
        return "Sentinel-2A"
    if name.startswith("S2B"):
        return "Sentinel-2B"
    if name.startswith("S2C"):
        return "Sentinel-2C"
    return "Sentinel-2"


def _render_input_scene(
    *,
    run_id: str,
    workspace: Path,
    path: Path,
    previews_dir: Path,
    stretch: dict[str, Any],
) -> list[PreviewRecord]:
    relative = path.relative_to(workspace).as_posix()
    date = scene_date_from_name(path.name)
    sensor = _sensor_for(path.name)
    records: list[PreviewRecord] = []
    with rasterio.open(path) as dataset:
        lookup = _band_lookup(dataset)
        combinations = [
            ("true_colour", ["B04", "B03", "B02"], "True colour"),
            ("false_colour", ["B08", "B04", "B03"], "False colour (NIR/red/green)"),
        ]
        for kind, bands, label in combinations:
            if any(b not in lookup for b in bands):
                continue
            indices = [lookup[b] for b in bands]
            stretch_map = stretch_for_bands(stretch, bands)
            rendered = render_rgb(
                dataset,
                indices,
                stretch_map,
                bands,
                max_side=1024,
                gamma=1.1,
            )
            pid = _preview_id(run_id, relative, kind)
            relative_png = "previews/%s.png" % pid
            png_path = previews_dir / ("%s.png" % pid)
            write_png(png_path, rendered.rgba)
            png_bytes = png_path.read_bytes()
            legend = _colour_legend(
                "%s composite from reflectance bands %s; per-band 2-98%% site stretch."
                % (label, "/".join(bands))
            )
            records.append(
                _record(
                    run_id=run_id,
                    source_path=relative,
                    kind=kind,
                    role="input",
                    relative_png=relative_png,
                    corners=rendered.corners,
                    legend=legend,
                    date=date,
                    period=None,
                    source_crs=rendered.source_crs,
                    source_resolution=rendered.source_resolution,
                    stretch={b: stretch_map[b] for b in bands},
                    png_bytes=png_bytes,
                    width=rendered.width,
                    height=rendered.height,
                    subtitle="%s · %s · %s" % (sensor, date or "date unknown", label),
                )
            )
    return records


def _input_scene_paths(workspace: Path) -> list[Path]:
    paths: list[Path] = []
    cache = workspace / "cache"
    if not cache.is_dir():
        return paths
    for scene_dir in sorted(cache.glob("*/s2")):
        paths.extend(sorted(scene_dir.glob("*.tif")))
    return paths


def _mask_preview(
    *, run_id: str, workspace: Path, previews_dir: Path
) -> PreviewRecord | None:
    candidates = list((workspace / "cache").glob("*/plot_mask.tif")) if (workspace / "cache").is_dir() else []
    if not candidates:
        return None
    path = candidates[0]
    relative = path.relative_to(workspace).as_posix()
    classes = {1: ("#2f7d4f", "Plot mask")}
    with rasterio.open(path) as dataset:
        rendered = render_categorical(dataset, 1, classes)
    pid = _preview_id(run_id, relative, "plot_mask")
    relative_png = "previews/%s.png" % pid
    png_path = previews_dir / ("%s.png" % pid)
    write_png(png_path, rendered.rgba)
    png_bytes = png_path.read_bytes()
    return _record(
        run_id=run_id,
        source_path=relative,
        kind="plot_mask",
        role="input",
        relative_png=relative_png,
        corners=rendered.corners,
        legend=_class_legend(classes, "Boolean plot mask from the prepared cache."),
        date=None,
        period=None,
        source_crs=rendered.source_crs,
        source_resolution=rendered.source_resolution,
        stretch=None,
        png_bytes=png_bytes,
        width=rendered.width,
        height=rendered.height,
        subtitle="Plot mask",
    )


def index_path(run_dir: str | Path) -> Path:
    return Path(run_dir) / "previews" / "index.json"


def load_preview_index(run_dir: str | Path) -> PreviewIndex | None:
    path = index_path(run_dir)
    if not path.is_file():
        return None
    try:
        return PreviewIndex.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def build_previews(
    *,
    run_id: str,
    site_id: str,
    workspace: str | Path,
    source_dir: str | Path,
    cache_root: str | Path,
) -> PreviewIndex:
    """Render every displayable raster for a run and persist the index."""

    workspace_path = Path(workspace).resolve()
    previews_dir = workspace_path.parent / "previews"
    previews_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    records: list[PreviewRecord] = []

    try:
        stretch = load_or_compute_site_stretch(source_dir, site_id, cache_root)
    except Exception as exc:  # stretch failure must not stop previews
        warnings.append("site stretch could not be computed: %s" % exc)
        stretch = {"bands": {}, "source_hashes": {}}

    # Analysis output rasters (only the newest selected analysis directory).
    selected_analysis = select_newest_analysis(workspace_path)
    for path in sorted(workspace_path.rglob("*.tif")):
        relative = path.relative_to(workspace_path)
        if relative.parts and relative.parts[0] in {"cache", "previews"}:
            continue
        if relative.parts and relative.parts[0] == "analysis":
            if selected_analysis is None or relative.parts[1:2] != (selected_analysis.name,):
                continue
        try:
            records.extend(
                _render_output_raster(
                    run_id=run_id,
                    workspace=workspace_path,
                    path=path,
                    previews_dir=previews_dir,
                )
            )
        except Exception as exc:
            warnings.append("preview failed for %s: %s" % (relative.as_posix(), exc))

    # Input reflectance scenes (true/false colour).
    for path in _input_scene_paths(workspace_path):
        try:
            records.extend(
                _render_input_scene(
                    run_id=run_id,
                    workspace=workspace_path,
                    path=path,
                    previews_dir=previews_dir,
                    stretch=stretch,
                )
            )
        except Exception as exc:
            warnings.append("input preview failed for %s: %s" % (path.name, exc))

    try:
        mask = _mask_preview(run_id=run_id, workspace=workspace_path, previews_dir=previews_dir)
        if mask is not None:
            records.append(mask)
    except Exception as exc:
        warnings.append("plot mask preview failed: %s" % exc)

    index = PreviewIndex(
        run_id=run_id,
        site_id=site_id,
        built_utc=datetime.now(timezone.utc).isoformat(),
        previews=records,
        warnings=warnings,
    )
    target = previews_dir / "index.json"
    target.write_text(
        json.dumps(index.model_dump(mode="json"), indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    return index