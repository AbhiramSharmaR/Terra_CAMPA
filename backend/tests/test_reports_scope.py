"""Report/bundle keying contract and the reindex command."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from geocam_api import reindex as reindex_module
from geocam_api.jobs.artifact_index import build_artifact_index
from geocam_api.jobs.models import Job, Run, RunRequest, utc_now
from geocam_api.jobs.store import RunStore
from geocam_api.reports import bundle_dir

BACKEND = Path(__file__).resolve().parents[1]
PACKAGE = BACKEND / "geocam_api"


def test_bundle_lookup_requires_run_id() -> None:
    with pytest.raises(ValueError):
        bundle_dir("runs/x/workspace", None, "abc")  # bundle_id alone is forbidden
    with pytest.raises(ValueError):
        bundle_dir("runs/x/workspace", "run-1", None)
    with pytest.raises(ValueError):
        bundle_dir("runs/x/workspace", "run-1", "latest")


def test_bundle_lookup_is_run_scoped(tmp_path: Path) -> None:
    workspace = tmp_path / "runs" / "run-1" / "workspace"
    (workspace / "bundles" / "b1").mkdir(parents=True)
    resolved = bundle_dir(workspace, "run-1", "b1")
    assert resolved == (workspace / "bundles" / "b1").resolve()


def test_no_code_path_looks_up_a_bundle_without_a_run_id() -> None:
    """Static guard: no ``bundles/<id>`` literal without a run context.

    The only place a bundle path is formed is ``reports.bundle_dir`` (which
    requires both ids) and test/config fixtures.  A new line that joins a
    ``bundles`` directory with a bundle id must include ``run_id``/``workspace``.
    """

    offenders: list[str] = []
    pattern = re.compile(r"bundles[/\\]")
    for path in PACKAGE.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line) and "run" not in line.lower() and "workspace" not in line.lower():
                offenders.append("%s:%d: %s" % (path.name, number, line.strip()))
    assert offenders == []


def test_reindex_rebuilds_run_scoped_ids(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    run_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    workspace = tmp_path / "runs" / run_id / "workspace"
    (workspace / "analysis" / "k").mkdir(parents=True)
    (workspace / "analysis" / "k" / "result.json").write_text("{}", encoding="utf-8")
    job = Job(run_id=run_id, status="completed", created_at=utc_now(), updated_at=utc_now())
    store.create(
        Run(run_id=run_id, site_id="SITE", request=RunRequest(site_id="SITE"), workspace=str(workspace), job=job)
    )
    results = reindex_module.reindex(store.root)
    assert results and results[0][0] == run_id
    stored = store.get(run_id)
    assert stored is not None and stored.artifact_index is not None
    expected = build_artifact_index(str(workspace), run_id)
    assert stored.artifact_index.artifacts[0].id == expected.artifacts[0].id