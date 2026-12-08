"""Workspace preparation tests: real copy, plot rewrite, source untouched."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from geocam_api.jobs.workspace import prepare_workspace, tree_fingerprint


def test_prepare_workspace_copies_and_rewrites(run_source_dir: Path, tmp_path: Path) -> None:
    before = tree_fingerprint(run_source_dir / "cache")
    workspace = tmp_path / "workspace"
    prepare_workspace(run_source_dir, workspace)

    assert (workspace / "cache").is_dir()
    assert (workspace / "boundary.geojson").is_file()
    assert (workspace / "boundary_report.json").is_file()

    plot = json.loads((workspace / "plot.json").read_text(encoding="utf-8"))
    # Plot id is scoped to the workspace so out_root/plot_id == workspace.
    assert plot["plot_id"] == "workspace"
    # Boundary path points at the workspace copy, not the source.
    assert plot["boundary"]["path"] == str((workspace / "boundary.geojson").resolve())

    after = tree_fingerprint(run_source_dir / "cache")
    assert before == after


def test_prepare_workspace_missing_source_raises(tmp_path: Path) -> None:
    source = tmp_path / "empty"
    source.mkdir()
    with pytest.raises(FileNotFoundError):
        prepare_workspace(source, tmp_path / "workspace")


def test_tree_fingerprint_detects_changes(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    (root / "cache").mkdir(parents=True)
    target = root / "cache" / "a.bin"
    target.write_bytes(b"one")
    before = tree_fingerprint(root / "cache")
    target.write_bytes(b"two")
    assert tree_fingerprint(root / "cache") != before
