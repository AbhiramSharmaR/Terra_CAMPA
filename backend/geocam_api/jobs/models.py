"""Pydantic v2 contracts for GeoCAM Phase 2 runs, jobs and artifacts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .ulid import is_ulid


RunStatus = Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
JobStatus = Literal[
    "pending", "running", "completed", "failed", "cancelled", "interrupted"
]
ArtifactKind = Literal[
    "cache",
    "input_raster",
    "boundary",
    "boundary_report",
    "plot",
    "config",
    "audit_result",
    "verdict",
    "bundle",
    "audit_log",
    "stdout",
    "stderr",
    "preview",
    "chart",
    "raster",
    "csv",
    "geojson",
    "json",
    "image",
    "other",
]

ArtifactRole = Literal["input", "output"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class StepResult(StrictModel):
    """Result of one pipeline step within a job."""

    stage: str = Field(min_length=1)
    status: JobStatus = "pending"
    command: list[str] = Field(default_factory=list)
    markers: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    blueprint_stages: list[str] = Field(default_factory=list)
    warning_markers: list[str] = Field(default_factory=list)
    exit_code: int | None = None
    stdout_tail: list[str] = Field(default_factory=list)
    stderr_tail: list[str] = Field(default_factory=list)
    bundle_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    error: str | None = None
    #: True for post-run GeoCAM stages that are not part of the protected
    #: pipeline (currently only "Build map previews").
    geocam_stage: bool = False


class Job(StrictModel):
    """Observable job state for one run."""

    run_id: str
    status: JobStatus = "pending"
    steps: list[StepResult] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    step_timeout_s: float | None = None
    error: str | None = None
    source_cache_before: str | None = None
    source_cache_after: str | None = None
    source_cache_unchanged: bool | None = None

    @field_validator("run_id")
    @classmethod
    def _valid_run_id(cls, value: str) -> str:
        if not is_ulid(value):
            raise ValueError("run_id must be a ULID")
        return value


class EnvironmentCapture(StrictModel):
    """Reproducibility snapshot recorded with every run (Phase 4, A3)."""

    captured_utc: datetime
    api_version: str
    pipeline_python: str | None = None
    pipeline_python_version: str | None = None
    #: SHA-256 of ``pip freeze`` / ``conda list --export`` in the pipeline env.
    env_fingerprint: str | None = None
    env_fingerprint_source: str | None = None
    repo_head: str | None = None
    protected_clean: bool | None = None
    config_sha256: str | None = None
    cache_key: str | None = None


class RunRequest(StrictModel):
    """Client request that created a run."""

    site_id: str = Field(min_length=1)
    config: dict[str, Any] | None = None
    environment: EnvironmentCapture | None = None
    #: "live" executes the pipeline; "replay" serves a source run read-only.
    mode: Literal["live", "replay"] = "live"
    replay_of: str | None = None


class Run(StrictModel):
    """Full per-run record persisted under runs/<run_id>/."""

    run_id: str
    site_id: str
    request: RunRequest
    workspace: str
    job: Job
    artifact_index: ArtifactIndex | None = None
    log_stdout: str = "logs/stdout.log"
    log_stderr: str = "logs/stderr.log"

    @field_validator("run_id")
    @classmethod
    def _valid_run_id(cls, value: str) -> str:
        if not is_ulid(value):
            raise ValueError("run_id must be a ULID")
        return value


class Artifact(StrictModel):
    """One indexed artifact belonging to a run.

    ``role`` distinguishes analysis outputs from the copied source-cache rasters
    (``input``).  Input rasters are labelled as inputs everywhere in the API and
    UI; they are never presented as analysis results.
    """

    id: str
    run_id: str
    kind: ArtifactKind
    path: str
    size: int
    sha256: str = Field(min_length=8)
    role: ArtifactRole = "output"
    #: Raster metadata (CRS, transform, bands, ...) for raster artifacts.
    meta: dict[str, Any] | None = None


class ArtifactIndex(StrictModel):
    run_id: str
    artifacts: list[Artifact] = Field(default_factory=list)
    inputs: list[Artifact] = Field(default_factory=list)


class RunSummary(StrictModel):
    run_id: str
    site_id: str
    status: RunStatus
    created_at: datetime
    finished_at: datetime | None = None
    bundle_id: str | None = None
    bundle_verified: bool | None = None
    verdict: str | None = None
    is_fixture: bool = False
    is_replay: bool = False
    replay_of: str | None = None


class VerdictInfo(StrictModel):
    """Verdict keys read from the run's audit_result.json."""

    state: str | None = None
    confidence: float | None = None
    confidence_label: str | None = None
    headline: str | None = None


class RunDetailResponse(StrictModel):
    """Summary passthrough returned by ``GET /runs/{run_id}``."""

    run: RunSummary
    request: RunRequest
    job: Job
    artifacts: list[Artifact] = Field(default_factory=list)
    inputs: list[Artifact] = Field(default_factory=list)
    verdict: VerdictInfo | None = None
    bundle_id: str | None = None
    bundle_verified: bool | None = None
    workspace: str
    is_replay: bool = False
    replay_of: str | None = None


def utc_now() -> datetime:
    return datetime.utcnow()


# -- API request/response models -------------------------------------------

class RunCreateRequest(StrictModel):
    site_id: str = Field(min_length=1)
    config: dict[str, Any] | None = None


class RunListResponse(StrictModel):
    runs: list[RunSummary]


class JobResponse(StrictModel):
    run_id: str
    status: JobStatus
    steps: list[StepResult]
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    source_cache_unchanged: bool | None = None


class LogResponse(StrictModel):
    lines: list[str]
    total: int
    offset: int
    more_available: bool


class CancelResponse(StrictModel):
    run_id: str
    status: str
    cancelled: bool


class ArtifactListResponse(StrictModel):
    run_id: str
    artifacts: list[Artifact]
    inputs: list[Artifact] = Field(default_factory=list)


class ErrorResponse(StrictModel):
    message: str
    reasons: list[str] = Field(default_factory=list)
