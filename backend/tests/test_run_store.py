"""Run store tests: atomic persistence, logs and startup recovery."""

from __future__ import annotations

from pathlib import Path

from geocam_api.jobs.models import Job, Run, RunRequest, utc_now
from geocam_api.jobs.store import RunStore, ensure_startup_recovery
from geocam_api.jobs.ulid import ulid


def _new_run(run_id: str, site_id: str = "SITE") -> Run:
    now = utc_now()
    job = Job(run_id=run_id, status="pending", created_at=now, updated_at=now)
    return Run(
        run_id=run_id,
        site_id=site_id,
        request=RunRequest(site_id=site_id),
        workspace="",
        job=job,
    )


def test_create_and_get_roundtrip(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = ulid()
    run = _new_run(run_id)
    run.workspace = str(store.run_dir(run_id) / "workspace")
    store.create(run)

    assert (store.run_dir(run_id) / "request.json").is_file()
    assert (store.run_dir(run_id) / "job.json").is_file()
    assert (store.run_dir(run_id) / "artifact_index.json").is_file()

    loaded = store.get(run_id)
    assert loaded is not None
    assert loaded.site_id == "SITE"
    assert loaded.job.status == "pending"


def test_log_append_and_offset_read(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = ulid()
    store.create(_new_run(run_id))
    for index in range(5):
        store.append_log(run_id, "stdout", "line %d\n" % index)

    lines, total, more = store.read_log(run_id, "stdout", offset=0, limit=2)
    assert lines == ["line 0", "line 1"]
    assert total == 5
    assert more is True

    lines, total, more = store.read_log(run_id, "stdout", offset=2, limit=10)
    assert lines == ["line 2", "line 3", "line 4"]
    assert more is False


def test_list_returns_summaries(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = ulid()
    store.create(_new_run(run_id, site_id="DEV-EXAMPLE"))
    summaries = store.list()
    assert len(summaries) == 1
    assert summaries[0].site_id == "DEV-EXAMPLE"


def test_startup_recovery_marks_interrupted(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = ulid()
    run = _new_run(run_id)
    store.create(run)
    job = store.get(run_id).job
    job.status = "running"
    store.update_job(run_id, job)

    recovered = ensure_startup_recovery(store)
    assert recovered == 1
    assert store.get(run_id).job.status == "interrupted"
