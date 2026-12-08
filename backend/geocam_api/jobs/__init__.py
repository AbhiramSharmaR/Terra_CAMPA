"""GeoCAM Phase 2 job runner package.

This package runs the protected audit pipeline as an isolated subprocess per
run, tracks job state in per-run directories under ``runs/``, and exposes the
results through the read-only API.  The pipeline itself is never modified.
"""

from __future__ import annotations

from .artifact_index import Artifact, ArtifactIndex, build_artifact_index
from .models import (
    ArtifactKind,
    Job,
    JobStatus,
    Run,
    RunRequest,
    RunStatus,
    RunSummary,
    StepResult,
)
from .pipeline_config import PipelineConfig, PipelineStep, load_pipeline_config
from .runner import RunQueue
from .stage_adapter import StageEvent, StageKind, scan_stdout, StageScan
from .store import RunStore, ensure_startup_recovery
from .workspace import prepare_workspace

__all__ = [
    "Artifact",
    "ArtifactIndex",
    "ArtifactKind",
    "build_artifact_index",
    "Job",
    "JobStatus",
    "Run",
    "RunRequest",
    "RunStatus",
    "RunSummary",
    "StepResult",
    "PipelineConfig",
    "PipelineStep",
    "load_pipeline_config",
    "RunQueue",
    "ensure_startup_recovery",
    "StageEvent",
    "StageKind",
    "scan_stdout",
    "StageScan",
    "RunStore",
    "prepare_workspace",
]
