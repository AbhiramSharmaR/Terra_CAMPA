"""Runner tests: completion, failure, cancellation and timeout."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import yaml

from geocam_api.jobs.models import Job, Run, RunRequest, utc_now
from geocam_api.jobs.runner import RunQueue
from geocam_api.jobs.store import RunStore
from geocam_api.jobs.ulid import ulid


def _make_site(tmp_path: Path, source_dir: Path, steps: list[dict]) -> Path:
    sites_root = tmp_path / "sites"
    site_dir = sites_root / "SITE"
    site_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "site_id": "SITE",
        "pipeline": {
            "source_dir": str(source_dir.resolve()),
            "plot_id": "fake",
            "steps": steps,
        },
    }
    (site_dir / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    return sites_root


def _store_run(store: RunStore, site_id: str = "SITE"):
    run_id = ulid()
    now = utc_now()
    job = Job(run_id=run_id, status="pending", created_at=now, updated_at=now)
    run = Run(
        run_id=run_id,
        site_id=site_id,
        request=RunRequest(site_id=site_id),
        workspace=str(store.run_dir(run_id) / "workspace"),
        job=job,
    )
    store.create(run)
    return run_id


def _wait(queue: RunQueue, store: RunStore, run_id: str, timeout: float = 30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = store.get(run_id)
        if run and run.job.status in {"completed", "failed", "cancelled", "interrupted"}:
            return run.job
        time.sleep(0.15)
    raise AssertionError("run did not reach a terminal state in time")


def _python_env(monkeypatch) -> None:
    monkeypatch.setenv("GEOCAM_PIPELINE_PYTHON", sys.executable)


def test_runner_fails_on_nonzero_exit(
    monkeypatch, tmp_path: Path, run_source_dir: Path
) -> None:
    _python_env(monkeypatch)
    sites_root = _make_site(
        tmp_path,
        run_source_dir,
        [
            {
                "stage": "inspect_cache",
                "command": ["backend/tests/fake_step.py", "fail", "{workspace}"],
                "markers": ["never"],
                "blueprint_stages": ["x"],
            }
        ],
    )
    store = RunStore(tmp_path / "runs")
    run_id = _store_run(store)
    queue = RunQueue(store, sites_root, step_timeout_s=30)
    queue.start()
    try:
        queue.enqueue(run_id)
        job = _wait(queue, store, run_id)
    finally:
        queue.shutdown()
    assert job.status == "failed"
    assert job.steps[0].exit_code == 3


def test_chart_failed_step_still_completes(
    monkeypatch, tmp_path: Path, run_source_dir: Path
) -> None:
    _python_env(monkeypatch)
    sites_root = _make_site(
        tmp_path,
        run_source_dir,
        [
            {
                "stage": "build_series",
                "command": [
                    "backend/tests/fake_step.py",
                    "build_series_chart_failed",
                    "{workspace}",
                ],
                "markers": ["Analysis complete:"],
                "warning_markers": ["CHART_FAILED"],
                "blueprint_stages": ["Build seasonal series"],
            }
        ],
    )
    store = RunStore(tmp_path / "runs")
    run_id = _store_run(store)
    queue = RunQueue(store, sites_root, step_timeout_s=30)
    queue.start()
    try:
        queue.enqueue(run_id)
        job = _wait(queue, store, run_id)
    finally:
        queue.shutdown()
    assert job.status == "completed"
    assert job.steps[0].status == "completed"


def test_runner_cancel_kills_process(
    monkeypatch, tmp_path: Path, run_source_dir: Path
) -> None:
    _python_env(monkeypatch)
    sites_root = _make_site(
        tmp_path,
        run_source_dir,
        [
            {
                "stage": "sleep",
                "command": ["backend/tests/fake_step.py", "sleep", "60", "{workspace}"],
                "markers": ["Analysis complete:"],
                "blueprint_stages": ["x"],
            }
        ],
    )
    store = RunStore(tmp_path / "runs")
    run_id = _store_run(store)
    queue = RunQueue(store, sites_root, step_timeout_s=120)
    queue.start()
    try:
        queue.enqueue(run_id)
        # Wait until the step is actually running, then cancel.
        deadline = time.time() + 15
        while time.time() < deadline:
            run = store.get(run_id)
            if run and run.job.steps and run.job.steps[0].status == "running":
                break
            time.sleep(0.1)
        assert queue.cancel(run_id) is True
        job = _wait(queue, store, run_id, timeout=20)
    finally:
        queue.shutdown()
    assert job.status == "cancelled"


def test_runner_step_timeout(
    monkeypatch, tmp_path: Path, run_source_dir: Path
) -> None:
    _python_env(monkeypatch)
    sites_root = _make_site(
        tmp_path,
        run_source_dir,
        [
            {
                "stage": "sleep",
                "command": ["backend/tests/fake_step.py", "sleep", "60", "{workspace}"],
                "markers": ["Analysis complete:"],
                "blueprint_stages": ["x"],
            }
        ],
    )
    store = RunStore(tmp_path / "runs")
    run_id = _store_run(store)
    queue = RunQueue(store, sites_root, step_timeout_s=1.0)
    queue.start()
    try:
        queue.enqueue(run_id)
        job = _wait(queue, store, run_id, timeout=30)
    finally:
        queue.shutdown()
    assert job.status == "failed"
    assert job.steps[0].error and "timeout" in job.steps[0].error.lower()
