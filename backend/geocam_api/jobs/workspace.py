"""Workspace preparation for a GeoCAM Phase 2 run.

Copies the site's source files (cache, boundary, plot.json, optional
config.yaml) into the run workspace using ``shutil.copy2`` (never symlinks)
and rewrites ``plot.json`` so its boundary path points at the workspace copy.
The source tree is never modified.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

_SOURCE_SUBPATHS = ("cache", "boundary.geojson", "boundary_report.json", "plot.json")
_OPTIONAL_SUBPATHS = ("config.yaml",)


def tree_fingerprint(root: str | Path) -> str:
    """Deterministic SHA-256 over a directory tree's relative paths and bytes.

    Used to prove the protected source cache is byte-for-byte unchanged before
    and after a run.  Symlinks and non-files are ignored.
    """
    base = Path(root)
    digest = hashlib.sha256()
    if not base.is_dir():
        return "missing"
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(base).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def prepare_workspace(source_dir: str | Path, workspace_dir: str | Path) -> Path:
    """Copy source files into ``workspace_dir`` and return the workspace path.

    Copies ``cache/``, ``boundary.geojson``, ``boundary_report.json`` and
    ``plot.json`` from ``source_dir``.  ``config.yaml`` is copied when present.
    ``plot.json`` is rewritten so its ``boundary.path`` points at the workspace
    copy of ``boundary.geojson``.  The source directory is never modified.
    """
    source = Path(source_dir).expanduser().resolve()
    workspace = Path(workspace_dir).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)

    if not source.is_dir():
        raise FileNotFoundError("pipeline source directory not found: %s" % source)

    for subpath in _SOURCE_SUBPATHS:
        src = source / subpath
        if not src.exists():
            raise FileNotFoundError(
                "pipeline source is missing required file %s" % subpath
            )
        dst = workspace / subpath
        if src.is_dir():
            shutil.copytree(src, dst, copy_function=shutil.copy2, dirs_exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    for subpath in _OPTIONAL_SUBPATHS:
        src = source / subpath
        if src.is_file():
            shutil.copy2(src, workspace / subpath)

    _rewrite_plot_boundary(workspace / "plot.json", workspace / "boundary.geojson")
    return workspace


def _rewrite_plot_boundary(plot_json: Path, boundary_geojson: Path) -> None:
    """Rewrite plot.json for a run-scoped workspace.

    The boundary path is repointed at the workspace copy and the plot id is
    set to the workspace directory name so the pipeline's ``out_root / plot_id``
    resolves to the workspace itself (never the protected ``data/audit`` tree).
    """
    if not plot_json.is_file():
        return
    try:
        payload = json.loads(plot_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(payload, dict):
        return
    payload["plot_id"] = boundary_geojson.parent.name
    boundary = payload.get("boundary")
    if isinstance(boundary, dict):
        boundary["path"] = str(boundary_geojson)
    plot_json.write_text(
        json.dumps(payload, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
