"""Artifact indexing for a completed GeoCAM run.

Walks the run workspace and records every output artifact (boundary, plot,
config, audit result, verdict, bundle, logs and analysis files) plus the copied
source-cache rasters, which are indexed separately as ``role="input"`` so
previews can read them and the UI can label them as inputs.

Artifact ids are run-scoped: ``sha256(run_id + "\\n" + relative_path)[:16]``.
Two runs of the same site therefore produce disjoint ids even though their
relative paths are identical.  Downloads resolve only inside the run workspace.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterable

from .models import Artifact, ArtifactIndex, ArtifactKind

# Directories that are not analysis outputs (and have dedicated handling).
_IGNORE_DIRS = {"__pycache__", ".git", "cache", "previews"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_id_for(run_id: str, relative_path: str) -> str:
    """Run-scoped artifact id.

    Includes ``run_id`` so identical relative paths in different runs cannot
    collide; the download route is also run-scoped.
    """

    payload = (run_id + "\n" + relative_path.replace("\\", "/")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _kind_for(relative: Path) -> ArtifactKind:
    parts = relative.parts
    name = relative.name.lower()
    if parts[0] == "logs":
        if name == "stdout.log":
            return "stdout"
        if name == "stderr.log":
            return "stderr"
        return "other"
    if name == "audit_result.json":
        return "audit_result"
    if name == "verdict.json":
        return "verdict"
    if name == "plot.json":
        return "plot"
    if name == "boundary.geojson":
        return "boundary"
    if name == "boundary_report.json":
        return "boundary_report"
    if name == "config.yaml":
        return "config"
    if parts[0] == "bundles":
        return "bundle"
    if parts[0] == "cache":
        return "cache"
    suffix = relative.suffix.lower()
    if suffix in {".tif", ".tiff"}:
        return "raster"
    if suffix == ".csv":
        return "csv"
    if suffix == ".geojson":
        return "geojson"
    if suffix == ".json":
        return "json"
    if suffix == ".png":
        return "image"
    return "other"


def _iter_output_files(root: Path) -> Iterable[Path]:
    for entry in sorted(root.rglob("*")):
        if entry.is_dir():
            continue
        if any(part in _IGNORE_DIRS for part in entry.relative_to(root).parts):
            continue
        yield entry


def _iter_input_rasters(root: Path) -> Iterable[Path]:
    cache = root / "cache"
    if not cache.is_dir():
        return
    for entry in sorted(cache.rglob("*.tif")):
        if entry.is_file():
            yield entry


def _index_entry(root: Path, path: Path, run_id: str, *, role: str) -> Artifact:
    relative = path.relative_to(root)
    relative_posix = relative.as_posix()
    digest = sha256_file(path)
    meta = None
    if relative.suffix.lower() in {".tif", ".tiff"}:
        from ..rasters import raster_metadata

        # Input scenes are many; metadata is still complete but value ranges are
        # only computed for the (fewer) analysis rasters to keep reindex usable.
        meta = raster_metadata(path, compute_range=(role == "output"))
    return Artifact(
        id=artifact_id_for(run_id, relative_posix),
        run_id=run_id,
        kind="input_raster" if role == "input" else _kind_for(relative),
        path=relative_posix,
        size=path.stat().st_size,
        sha256=digest,
        role=role,
        meta=meta,
    )


def build_artifact_index(
    workspace: str | Path,
    run_id: str,
    *,
    include_inputs: bool = True,
) -> ArtifactIndex:
    """Build a run-scoped artifact index for ``workspace``."""

    root = Path(workspace).resolve()
    outputs: list[Artifact] = []
    inputs: list[Artifact] = []
    for path in _iter_output_files(root):
        outputs.append(_index_entry(root, path, run_id, role="output"))
    if include_inputs:
        for path in _iter_input_rasters(root):
            try:
                inputs.append(_index_entry(root, path, run_id, role="input"))
            except OSError:
                continue
    return ArtifactIndex(run_id=run_id, artifacts=outputs, inputs=inputs)


def all_artifacts(index: ArtifactIndex | None) -> list[Artifact]:
    if index is None:
        return []
    return list(index.artifacts) + list(index.inputs)