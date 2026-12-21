"""Per-run filesystem store for GeoCAM Phase 2 jobs.

Each run lives under ``runs/<run_id>/`` with:

* ``request.json`` — the original run request
* ``workspace/`` — real copy of the site source files
* ``logs/stdout.log`` / ``logs/stderr.log`` — streamed subprocess output
* ``job.json`` — atomically rewritten job state
* ``artifact_index.json`` — atomically rewritten artifact index

All JSON writes use a temp-sibling + atomic replace so a crash never leaves a
half-written state file.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .models import (
    ArtifactIndex,
    Job,
    Run,
    RunRequest,
    RunStatus,
    RunSummary,
    VerdictInfo,
    utc_now,
)


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Write JSON to a temp sibling then atomically replace the target.

    On Windows, ``os.replace`` can transiently fail with ``PermissionError``
    while another thread has the target open for reading (the API reads
    ``job.json`` while the worker rewrites it).  Retry with a short backoff so
    the last write always wins.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    data = json.dumps(payload, indent=2, ensure_ascii=True, default=str) + "\n"
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    last_error: OSError | None = None
    for attempt in range(25):
        try:
            os.replace(temporary, path)
            return
        except PermissionError as exc:  # another reader holds the file briefly
            last_error = exc
            time.sleep(0.01 * (attempt + 1))
    if last_error is not None:
        raise last_error


def _read_json(path: Path) -> Any:
    last_error: OSError | None = None
    for attempt in range(25):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError as exc:  # replaced while opening on Windows
            last_error = exc
            time.sleep(0.01 * (attempt + 1))
    if last_error is not None:
        raise last_error
    return json.loads(path.read_text(encoding="utf-8"))


class RunStore:
    """Filesystem-backed run store.  One instance per API process."""

    def __init__(self, runs_root: str | Path) -> None:
        self.root = Path(runs_root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # -- directory helpers -------------------------------------------------

    def run_dir(self, run_id: str) -> Path:
        return self.root / run_id

    def _job_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "job.json"

    def _index_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "artifact_index.json"

    def _request_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "request.json"

    def _log_path(self, run_id: str, stream: str) -> Path:
        return self.run_dir(run_id) / "logs" / (stream + ".log")

    # -- lifecycle ----------------------------------------------------------

    def create(self, run: Run) -> None:
        """Initialize a run directory and write request.json + initial job.json."""
        directory = self.run_dir(run.run_id)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "workspace").mkdir(parents=True, exist_ok=True)
        (directory / "logs").mkdir(parents=True, exist_ok=True)

        _atomic_write_json(self._request_path(run.run_id), run.request.model_dump(mode="json"))
        self.update_job(run.run_id, run.job)
        _atomic_write_json(
            self._index_path(run.run_id),
            ArtifactIndex(run_id=run.run_id).model_dump(mode="json"),
        )

    def get(self, run_id: str) -> Run | None:
        directory = self.run_dir(run_id)
        job_path = self._job_path(run_id)
        request_path = self._request_path(run_id)
        if not job_path.is_file() or not request_path.is_file():
            return None
        job = Job.model_validate(_read_json(job_path))
        request = RunRequest.model_validate(_read_json(request_path))
        workspace = str(directory / "workspace")
        index_path = self._index_path(run_id)
        artifact_index = None
        if index_path.is_file():
            artifact_index = ArtifactIndex.model_validate(_read_json(index_path))
        # Phase 4 D2: a replay run serves the source run's workspace and index
        # read-only; nothing is copied.
        if request.mode == "replay" and request.replay_of:
            source_dir = self.run_dir(request.replay_of)
            if (source_dir / "workspace").is_dir():
                workspace = str(source_dir / "workspace")
            source_index = self._index_path(request.replay_of)
            if source_index.is_file():
                try:
                    artifact_index = ArtifactIndex.model_validate(_read_json(source_index))
                except Exception:
                    pass
        return Run(
            run_id=run_id,
            site_id=request.site_id,
            request=request,
            workspace=workspace,
            job=job,
            artifact_index=artifact_index,
        )

    def list(self) -> list[RunSummary]:
        summaries: list[RunSummary] = []
        if not self.root.is_dir():
            return summaries
        for entry in sorted(self.root.iterdir(), key=lambda p: p.name, reverse=True):
            if not entry.is_dir():
                continue
            run = self.get(entry.name)
            if run is None:
                continue
            bundle_id: str | None = None
            bundle_verified: bool | None = None
            for step in run.job.steps:
                if step.bundle_id and step.stage == "run_audit":
                    bundle_id = step.bundle_id
                if step.stage == "verify_bundle":
                    bundle_verified = step.status == "completed"
            verdict = _read_verdict(run.workspace)
            summaries.append(
                RunSummary(
                    run_id=run.run_id,
                    site_id=run.site_id,
                    status=self.rollup_status(run.job),
                    created_at=run.job.created_at,
                    finished_at=run.job.finished_at,
                    bundle_id=bundle_id,
                    bundle_verified=bundle_verified,
                    verdict=verdict.state if verdict else None,
                    is_replay=run.request.mode == "replay",
                    replay_of=run.request.replay_of,
                )
            )
        return summaries

    def update_job(self, run_id: str, job: Job) -> None:
        job.updated_at = utc_now()
        _atomic_write_json(self._job_path(run_id), job.model_dump(mode="json"))

    def replace_steps(self, run_id: str, steps: list[StepResult]) -> None:
        run = self.get(run_id)
        if run is None:
            return
        run.job.steps = steps
        run.job.updated_at = utc_now()
        self.update_job(run_id, run.job)

    # -- logs ---------------------------------------------------------------

    def append_log(self, run_id: str, stream: str, line: str) -> None:
        path = self._log_path(run_id, stream)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            if not line.endswith("\n"):
                handle.write("\n")

    def read_log(
        self, run_id: str, stream: str, offset: int = 0, limit: int = 2000
    ) -> tuple[list[str], int, bool]:
        """Return ``(lines, total_lines, more_available)`` starting at offset."""
        path = self._log_path(run_id, stream)
        if not path.is_file():
            return [], 0, False
        all_lines = path.read_text(encoding="utf-8").splitlines()
        total = len(all_lines)
        window = all_lines[offset : offset + limit]
        more_available = offset + len(window) < total
        return window, total, more_available

    # -- artifact index -----------------------------------------------------

    def set_artifact_index(self, run_id: str, index: ArtifactIndex) -> None:
        index.run_id = run_id
        _atomic_write_json(self._index_path(run_id), index.model_dump(mode="json"))

    # -- internals ----------------------------------------------------------

    def rollup_status(self, job: Job) -> RunStatus:
        if job.status == "interrupted":
            return "interrupted"
        if not job.steps:
            return "queued"
        states = {step.status for step in job.steps}
        if job.status == "cancelled":
            return "cancelled"
        if "failed" in states or job.status == "failed":
            return "failed"
        if "running" in states or job.status == "running":
            return "running"
        if "cancelled" in states:
            return "cancelled"
        if all(step.status == "completed" for step in job.steps):
            return "completed"
        return "queued"


def _read_verdict(workspace: str) -> VerdictInfo | None:
    """Read the verdict, preferring the full analysis verdict.json."""

    payload: dict[str, Any] | None = None
    analysis_root = Path(workspace) / "analysis"
    if analysis_root.is_dir():
        for verdict_path in sorted(analysis_root.glob("*/verdict/verdict.json")):
            try:
                candidate = json.loads(verdict_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(candidate, dict):
                payload = candidate
                break
    if payload is None:
        audit_path = Path(workspace) / "audit_result.json"
        if audit_path.is_file():
            try:
                audit = json.loads(audit_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                audit = None
            if isinstance(audit, dict) and isinstance(audit.get("verdict"), dict):
                payload = audit["verdict"]
    if not isinstance(payload, dict):
        return None
    confidence = payload.get("confidence")
    headline = payload.get("headline")
    if not headline and isinstance(payload.get("reasons"), list) and payload["reasons"]:
        headline = str(payload["reasons"][0])
    return VerdictInfo(
        state=payload.get("state"),
        confidence=float(confidence) if isinstance(confidence, (int, float)) else None,
        confidence_label=payload.get("confidence_label"),
        headline=headline,
    )


def ensure_startup_recovery(store: RunStore) -> int:
    """Mark any run left ``running`` at startup as ``interrupted``.

    Returns the number of runs recovered.  Called once when the API starts so
    a crashed worker does not leave jobs stuck forever.
    """
    recovered = 0
    if not store.root.is_dir():
        return 0
    for entry in store.root.iterdir():
        if not entry.is_dir():
            continue
        run = store.get(entry.name)
        if run is None:
            continue
        if run.job.status in {"running", "pending"}:
            run.job.status = "interrupted"
            run.job.finished_at = utc_now()
            run.job.error = "run was interrupted by service restart"
            store.update_job(entry.name, run.job)
            recovered += 1
    return recovered
