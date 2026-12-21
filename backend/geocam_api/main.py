"""FastAPI application for GeoCAM (site registry, runs, previews).

The protected audit pipeline is executed only as a subprocess through the job
runner; this module never invokes pipeline logic.  Phase 3 adds run-scoped
artifacts, map previews, timeseries/candidates/chart passthrough, point
sampling and site thumbnails.
"""

from __future__ import annotations

import sys

# ``uvicorn main:app`` from inside backend/geocam_api/ imports this module as a
# top-level module; the relative imports below cannot work.  Fail with one clear
# line instead of a traceback.
if __package__ in (None, ""):  # pragma: no cover - exercised by a subprocess test
    sys.stderr.write(
        "GeoCAM: this module must be imported as a package.\n"
        "Run one of:\n"
        "  (repo root)  backend\\.venv\\Scripts\\python.exe backend\\scripts\\run_api.py\n"
        "  (backend/)   .venv\\Scripts\\python.exe -m geocam_api\n"
        "  (backend/)   .venv\\Scripts\\uvicorn.exe geocam_api.main:app --reload\n"
    )
    raise SystemExit(2)

import csv
import hashlib
import io
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response

from . import __version__
from . import settings
from .jobs import (
    RunQueue,
    RunStore,
    ensure_startup_recovery,
    load_pipeline_config,
)
from .jobs.artifact_index import all_artifacts as index_all_artifacts
from .jobs.artifact_index import artifact_id_for
from .jobs.models import (
    Artifact,
    ArtifactListResponse,
    CancelResponse,
    EnvironmentCapture,
    ErrorResponse,
    Job,
    JobResponse,
    LogResponse,
    Run,
    RunDetailResponse,
    RunListResponse,
    RunRequest,
    RunSummary,
    StepResult,
    VerdictInfo,
    utc_now,
)
from .jobs.ulid import ulid as generate_ulid
from .models import (
    HealthResponse,
    MonitoringEntry,
    SiteDetail,
    SiteSummary,
)
from .previews import (
    build_candidates,
    build_charts,
    build_layers,
    build_previews,
    build_timeseries,
    find_chart_path,
    get_thumbnail,
    sample_artifact,
)
from .previews.models import (
    CandidatesResponse,
    ChartsResponse,
    LayersResponse,
    SampleResponse,
    ThumbnailMeta,
    TimeseriesResponse,
)
from . import fallback as fallback_store
from . import preflight as preflight_mod
from . import reports as report_store
from .report_composer import compose_assessment, compose_consolidated
from .sites.registry import SiteRegistry


router = APIRouter(prefix="/api/v1")


def _registry(request: Request) -> SiteRegistry:
    return request.app.state.registry


def _queue(request: Request) -> RunQueue:
    return request.app.state.queue


def _store(request: Request) -> RunStore:
    return request.app.state.store


def _cache_root(request: Request) -> Path:
    return request.app.state.cache_root


def _site_dir(registry: SiteRegistry, site_id: str) -> Path:
    site_dir = registry.site_dir(site_id)
    if site_dir is None or not site_dir.is_dir():
        raise HTTPException(status_code=404, detail="CAMPA site not found")
    return site_dir


def _cors_origins() -> list[str]:
    configured = os.environ.get("GEOCAM_CORS_ORIGINS")
    if configured:
        return [item.strip() for item in configured.split(",") if item.strip()]
    return [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ]


def _health_payload(request: Request | None = None) -> HealthResponse:
    info = settings.pipeline_python_info()
    try:
        registry: SiteRegistry = request.app.state.registry if request else SiteRegistry(settings.sites_dir())
    except Exception:
        registry = SiteRegistry(settings.sites_dir())
    api_url = None
    if request is not None:
        api_url = str(request.base_url).rstrip("/")
    return HealthResponse(
        version=__version__,
        api_url=api_url,
        sites_dir=str(registry.root),
        site_count=len(registry.site_ids()),
        runs_dir=str(request.app.state.store.root) if request else str(settings.runs_dir()),
        pipeline_python=info.path,
        pipeline_python_exists=info.exists,
        pipeline_python_version=info.version,
        runs_enabled=info.runs_enabled,
        runs_disabled_reason=info.disabled_reason,
        fixture_mode=settings.fixture_mode(),
    )


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(request: Request) -> HealthResponse:
    return _health_payload(request)


@router.get("/campa/sites", response_model=list[SiteSummary], tags=["campa"])
def list_sites(request: Request) -> list[SiteSummary]:
    return _registry(request).list()


_NOT_AVAILABLE = "Not available in source record"

_REGISTER_COLUMNS = [
    "site_id",
    "site_name",
    "state",
    "district",
    "division",
    "range",
    "work_type",
    "fca_project_id",
    "activity_type",
    "reported_work_year",
    "plantation_date",
    "reported_area_ha",
    "reported_area_source_value",
    "boundary_file",
    "boundary_checksum",
    "boundary_source_file",
    "boundary_source_checksum",
    "progress_status",
    "progress_date",
    "progress_source_url",
    "supporting_documents",
    "satellite_period_start",
    "satellite_period_end",
    "readiness_grade",
    "readiness_explanation",
    "limitations",
]


@router.get("/campa/sites/register.csv", tags=["campa"])
def export_register(request: Request) -> Response:
    """Blueprint 3.4 evidence register for all non-fixture sites."""

    registry = _registry(request)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(_REGISTER_COLUMNS)
    for site_id in registry.site_ids():
        bundle = registry.load(site_id)
        if bundle is None or bundle.record is None or bundle.is_fixture:
            continue
        record = bundle.record
        progress = record.progress_status
        period = record.satellite_period
        source_docs = "; ".join(
            " ".join(part for part in (doc.title, doc.url) if part)
            for doc in record.supporting_documents
        )
        writer.writerow(
            [
                record.site_id,
                record.site_name,
                record.state if record.state is not None else _NOT_AVAILABLE,
                record.district if record.district is not None else _NOT_AVAILABLE,
                record.division if record.division is not None else _NOT_AVAILABLE,
                record.range if record.range is not None else _NOT_AVAILABLE,
                record.work_type if record.work_type is not None else _NOT_AVAILABLE,
                record.fca_project_id if record.fca_project_id is not None else _NOT_AVAILABLE,
                record.activity_type if record.activity_type is not None else _NOT_AVAILABLE,
                record.reported_work_year if record.reported_work_year is not None else _NOT_AVAILABLE,
                record.plantation_date.isoformat() if record.plantation_date else _NOT_AVAILABLE,
                record.reported_area_ha if record.reported_area_ha is not None else _NOT_AVAILABLE,
                record.reported_area_source_value
                if record.reported_area_source_value is not None
                else _NOT_AVAILABLE,
                record.boundary_file.path,
                record.boundary_file.checksum,
                record.original_boundary.path if record.original_boundary else _NOT_AVAILABLE,
                record.original_boundary.checksum if record.original_boundary else _NOT_AVAILABLE,
                progress.status if progress and progress.status else _NOT_AVAILABLE,
                progress.date.isoformat() if progress and progress.date else _NOT_AVAILABLE,
                progress.source_url if progress and progress.source_url else _NOT_AVAILABLE,
                source_docs or _NOT_AVAILABLE,
                period.start.isoformat() if period else _NOT_AVAILABLE,
                period.end.isoformat() if period else _NOT_AVAILABLE,
                bundle.readiness.grade if bundle.readiness else _NOT_AVAILABLE,
                record.readiness_explanation if record.readiness_explanation is not None else _NOT_AVAILABLE,
                "; ".join(record.limitations) or _NOT_AVAILABLE,
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=geocam_evidence_register.csv"},
    )


@router.get("/campa/sites/{site_id}", response_model=SiteDetail, tags=["campa"])
def get_site(site_id: str, request: Request) -> SiteDetail:
    bundle = _registry(request).load(site_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="CAMPA site not found")
    detail = bundle.detail()
    if detail is None:
        raise HTTPException(
            status_code=422,
            detail={"message": "site record is invalid", "problems": bundle.problems},
        )
    return detail


def _site_source_dir(registry: SiteRegistry, site_id: str) -> Path | None:
    site_dir = registry.site_dir(site_id)
    if site_dir is None:
        return None
    config_path = site_dir / "config.yaml"
    if not config_path.is_file():
        return None
    try:
        pipeline_config = load_pipeline_config(config_path, site_dir)
    except Exception:
        return None
    try:
        return pipeline_config.resolve_source_dir(site_dir)
    except Exception:
        return None


def _ascii_header(value: str | None) -> str:
    return (value or "").encode("ascii", "replace").decode("ascii")


@router.get("/campa/sites/{site_id}/thumbnail", tags=["campa"])
def site_thumbnail(site_id: str, request: Request) -> Response:
    registry = _registry(request)
    _site_dir(registry, site_id)
    source_dir = _site_source_dir(registry, site_id)
    if source_dir is None:
        raise HTTPException(status_code=404, detail="site has no prepared source cache")
    bundle = registry.load(site_id)
    bbox = bundle.boundary.bbox_lonlat if bundle and bundle.boundary else None
    png, meta = get_thumbnail(
        site_id=site_id,
        source_dir=source_dir,
        cache_root=_cache_root(request),
        bbox_lonlat=list(bbox) if bbox else None,
        accent_color=bundle.accent_color if bundle else None,
    )
    if png is None:
        raise HTTPException(status_code=404, detail=meta.reason or "thumbnail unavailable")
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "X-GeoCAM-Sensor": _ascii_header(meta.sensor),
            "X-GeoCAM-Date": _ascii_header(meta.date),
            "X-GeoCAM-Source": _ascii_header(meta.source),
            "X-GeoCAM-Caption": _ascii_header(meta.caption),
            "Cache-Control": "public, max-age=300",
        },
    )


@router.get(
    "/campa/sites/{site_id}/thumbnail/meta",
    response_model=ThumbnailMeta,
    tags=["campa"],
)
def site_thumbnail_meta(site_id: str, request: Request) -> ThumbnailMeta:
    registry = _registry(request)
    _site_dir(registry, site_id)
    source_dir = _site_source_dir(registry, site_id)
    if source_dir is None:
        return ThumbnailMeta(
            site_id=site_id,
            available=False,
            status="not_produced",
            reason="site has no prepared source cache",
        )
    bundle = registry.load(site_id)
    bbox = bundle.boundary.bbox_lonlat if bundle and bundle.boundary else None
    _png, meta = get_thumbnail(
        site_id=site_id,
        source_dir=source_dir,
        cache_root=_cache_root(request),
        bbox_lonlat=list(bbox) if bbox else None,
    )
    return meta


def _conflict(message: str, reasons: list[str]) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=ErrorResponse(message=message, reasons=reasons).model_dump(),
    )


def _content_run_id(run: Run) -> str:
    """The run whose workspace/artifacts back this run (replay-aware)."""

    if run.request.mode == "replay" and run.request.replay_of:
        return run.request.replay_of
    return run.run_id


def _reports_backing(run: Run, store: Any) -> tuple[str, Any]:
    """The (run_id, run_dir) whose report registry backs this run."""

    if run.request.mode == "replay" and run.request.replay_of:
        source = run.request.replay_of
        return source, store.run_dir(source)
    return run.run_id, store.run_dir(run.run_id)


def _create_replay_run(site_id: str, body: dict[str, Any], request: Request) -> RunSummary:
    """Create a read-only replay pointer to a completed, verified run."""

    store = _store(request)
    replay_of = body.get("replay_of")
    if not isinstance(replay_of, str) or not replay_of:
        raise HTTPException(status_code=422, detail="replay_of is required for replay mode")
    source = store.get(replay_of)
    if source is None:
        raise HTTPException(status_code=404, detail="source run not found")
    if source.site_id != site_id:
        raise _conflict(
            "replay cannot be created: the source run belongs to a different site",
            [replay_of],
        )
    source_status = store.rollup_status(source.job)
    if source_status != "completed":
        raise _conflict(
            "replay cannot be created: the source run is not completed",
            ["source run status is %s" % source_status],
        )
    verified = any(
        step.stage == "verify_bundle" and step.status == "completed"
        for step in source.job.steps
    )
    if not verified:
        raise _conflict(
            "replay cannot be created: the source run is not verified",
            ["source run has no completed verify_bundle step"],
        )

    run_id = generate_ulid()
    now = utc_now()
    job = Job(
        run_id=run_id,
        status="completed",
        created_at=now,
        updated_at=now,
        started_at=now,
        finished_at=now,
        steps=[
            StepResult(
                stage="replay",
                status="completed",
                started_at=now,
                finished_at=now,
                outputs=["read-only replay of %s" % replay_of],
                geocam_stage=True,
            )
        ],
    )
    run = Run(
        run_id=run_id,
        site_id=site_id,
        request=RunRequest(site_id=site_id, mode="replay", replay_of=replay_of),
        workspace=str((store.root / run_id / "workspace").resolve()),
        job=job,
    )
    store.create(run)
    site_dir = _site_dir(_registry(request), site_id)
    return RunSummary(
        run_id=run_id,
        site_id=site_id,
        status="completed",
        created_at=now,
        finished_at=now,
        bundle_id=None,
        verdict=None,
        is_fixture=bool((site_dir / ".geocam_fixture").is_file()),
        is_replay=True,
        replay_of=replay_of,
    )


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


@router.post(
    "/campa/sites/{site_id}/runs",
    response_model=RunSummary,
    status_code=status.HTTP_201_CREATED,
    tags=["runs"],
)
def create_run(
    site_id: str,
    request: Request,
    payload: dict[str, Any] | None = None,
) -> RunSummary:
    """Create and queue a run for a site (409 with reasons when blocked)."""

    registry = _registry(request)
    site_dir = _site_dir(registry, site_id)

    body = payload or {}
    mode = body.get("mode", "live")
    if mode == "replay":
        return _create_replay_run(site_id, body, request)
    if mode != "live":
        raise HTTPException(status_code=422, detail="mode must be 'live' or 'replay'")

    config_override = body.get("config")
    if config_override is not None and not isinstance(config_override, dict):
        raise HTTPException(
            status_code=422,
            detail=ErrorResponse(message="request body config must be an object").model_dump(),
        )

    info = settings.pipeline_python_info()
    if not info.runs_enabled:
        raise _conflict(
            "run cannot be created: pipeline runs are disabled",
            [str(info.disabled_reason)],
        )

    config_path = site_dir / "config.yaml"
    reasons: list[str] = []
    if not config_path.is_file():
        raise _conflict("run cannot be created: config.yaml is missing", reasons)

    try:
        pipeline_config = load_pipeline_config(config_path, site_dir)
    except FileNotFoundError:
        reasons.append("config.yaml is missing")
        raise _conflict("run cannot be created: config.yaml is missing", reasons)
    except ValueError as exc:
        reasons.append("pipeline block is missing or invalid: %s" % exc)
        raise _conflict("run cannot be created: pipeline block is missing", reasons)

    source_dir = pipeline_config.resolve_source_dir(site_dir)
    cache_root = source_dir / "cache"
    manifest_entries: list[dict[str, Any]] = []
    if cache_root.is_dir():
        for child in sorted(cache_root.iterdir()):
            manifest = child / "acquisition_manifest.json"
            if manifest.is_file():
                try:
                    manifest_entries.append(json.loads(manifest.read_text(encoding="utf-8")))
                except ValueError:
                    pass
    if not manifest_entries:
        reasons.append("prepared cache is missing acquisition_manifest.json")
        raise _conflict("run cannot be created: source cache is not prepared", reasons)

    expected_cache_key = pipeline_config.expected_cache_key
    if expected_cache_key:
        matches = any(str(entry.get("cache_key")) == expected_cache_key for entry in manifest_entries)
        if not matches:
            reasons.append(
                "expected cache key %s does not match the prepared cache" % expected_cache_key
            )
            raise _conflict("run cannot be created: cache verification failed", reasons)

    # Phase 4 A3: capture the environment this run depends on.
    config_sha256 = hashlib.sha256(config_path.read_bytes()).hexdigest()
    cache_key = expected_cache_key or next(
        (str(entry.get("cache_key")) for entry in manifest_entries if entry.get("cache_key")),
        None,
    )
    capture = settings.capture_environment(
        config_sha256=config_sha256, cache_key=cache_key
    )
    environment = EnvironmentCapture(captured_utc=utc_now(), **capture)

    run_id = generate_ulid()
    job = Job(
        run_id=run_id,
        status="pending",
        created_at=utc_now(),
        updated_at=utc_now(),
        step_timeout_s=_queue(request).step_timeout_s,
    )
    run = Run(
        run_id=run_id,
        site_id=site_id,
        request=RunRequest(site_id=site_id, config=config_override, environment=environment),
        workspace=str((_store(request).root / run_id / "workspace").resolve()),
        job=job,
    )
    _store(request).create(run)
    _queue(request).enqueue(run_id)

    return RunSummary(
        run_id=run_id,
        site_id=site_id,
        status="queued",
        created_at=job.created_at,
        finished_at=None,
        bundle_id=None,
        verdict=None,
        is_fixture=bool((site_dir / ".geocam_fixture").is_file()),
    )


@router.get("/campa/sites/{site_id}/runs", response_model=RunListResponse, tags=["runs"])
def list_site_runs(site_id: str, request: Request) -> RunListResponse:
    _site_dir(_registry(request), site_id)
    runs = [summary for summary in _store(request).list() if summary.site_id == site_id]
    return RunListResponse(runs=runs)


@router.get("/runs", response_model=RunListResponse, tags=["runs"])
def list_runs(request: Request) -> RunListResponse:
    return RunListResponse(runs=_store(request).list())


@router.get(
    "/monitoring", response_model=list[MonitoringEntry], tags=["monitoring"]
)
def list_monitoring(request: Request) -> list[MonitoringEntry]:
    """Latest completed+verified run per site for the Site Monitoring hub.

    A run qualifies when its rollup status is ``completed`` and it has a
    completed ``verify_bundle`` step (``bundle_verified``).  The latest such
    run per site wins, ordered by ``finished_at`` then ``created_at``.
    """
    best: dict[str, RunSummary] = {}
    for summary in _store(request).list():
        if summary.status != "completed":
            continue
        if summary.bundle_verified is not True:
            continue
        current = best.get(summary.site_id)
        if current is None:
            best[summary.site_id] = summary
            continue
        current_key = (
            current.finished_at or current.created_at,
            current.created_at,
        )
        new_key = (
            summary.finished_at or summary.created_at,
            summary.created_at,
        )
        if new_key > current_key:
            best[summary.site_id] = summary

    registry = _registry(request)
    entries: list[MonitoringEntry] = []
    for site_id, summary in sorted(best.items()):
        bundle = registry.load(site_id)
        display_name = None
        site_kind = "campa"
        if bundle is not None:
            display_name = bundle.display_name or bundle.site_name
            site_kind = bundle.site_kind
        entries.append(
            MonitoringEntry(
                site_id=site_id,
                display_name=display_name,
                site_kind=site_kind,
                run_id=summary.run_id,
                status=summary.status,
                created_at=summary.created_at,
                finished_at=summary.finished_at,
                bundle_id=summary.bundle_id,
                bundle_verified=summary.bundle_verified,
                verdict=summary.verdict,
            )
        )
    return entries


@router.get("/jobs/{run_id}", response_model=JobResponse, tags=["jobs"])
def get_job(run_id: str, request: Request) -> JobResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return JobResponse(
        run_id=run.job.run_id,
        status=run.job.status,
        steps=run.job.steps,
        created_at=run.job.created_at,
        updated_at=run.job.updated_at,
        started_at=run.job.started_at,
        finished_at=run.job.finished_at,
        error=run.job.error,
        source_cache_unchanged=run.job.source_cache_unchanged,
    )


@router.get("/jobs/{run_id}/log", response_model=LogResponse, tags=["jobs"])
def get_job_log(
    run_id: str,
    request: Request,
    stream: str = "stdout",
    offset: int = 0,
    limit: int = 2000,
) -> LogResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if stream not in {"stdout", "stderr"}:
        raise HTTPException(status_code=422, detail="stream must be stdout or stderr")
    offset = max(0, offset)
    limit = min(max(1, limit), 10000)
    lines, total, more_available = _store(request).read_log(
        run_id, stream, offset=offset, limit=limit
    )
    return LogResponse(lines=lines, total=total, offset=offset, more_available=more_available)


@router.post("/jobs/{run_id}/cancel", response_model=CancelResponse, tags=["jobs"])
def cancel_job(run_id: str, request: Request) -> CancelResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    cancelled = _queue(request).cancel(run_id)
    run = _store(request).get(run_id)
    return CancelResponse(
        run_id=run_id,
        status=run.job.status if run else "unknown",
        cancelled=cancelled,
    )


@router.get("/runs/{run_id}", response_model=RunDetailResponse, tags=["runs"])
def get_run(run_id: str, request: Request) -> RunDetailResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    site_dir = _site_dir(_registry(request), run.site_id)
    bundle_id: str | None = None
    bundle_verified: bool | None = None
    # A replay run derives its bundle/verification from the source run.
    source_run = run
    if run.request.mode == "replay" and run.request.replay_of:
        maybe = _store(request).get(run.request.replay_of)
        if maybe is not None:
            source_run = maybe
    # Phase 4 reports must key on (run_id, bundle_id), never bundle_id alone;
    # see geocam_api.reports.bundle_dir for the enforced helper.
    for step in source_run.job.steps:
        if step.bundle_id and step.stage == "run_audit":
            bundle_id = step.bundle_id
        if step.stage == "verify_bundle":
            bundle_verified = step.status == "completed"
    verdict = _read_verdict(run.workspace)
    summary = RunSummary(
        run_id=run.run_id,
        site_id=run.site_id,
        status=_store(request).rollup_status(run.job),
        created_at=run.job.created_at,
        finished_at=run.job.finished_at,
        bundle_id=bundle_id,
        verdict=verdict.state if verdict else None,
        is_fixture=bool((site_dir / ".geocam_fixture").is_file()),
        is_replay=run.request.mode == "replay",
        replay_of=run.request.replay_of,
    )
    index = run.artifact_index
    return RunDetailResponse(
        run=summary,
        request=run.request,
        job=run.job,
        artifacts=index.artifacts if index else [],
        inputs=index.inputs if index else [],
        verdict=verdict,
        bundle_id=bundle_id,
        bundle_verified=bundle_verified,
        workspace=run.workspace,
        is_replay=run.request.mode == "replay",
        replay_of=run.request.replay_of,
    )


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


@router.get("/runs/{run_id}/verdict", tags=["previews"])
def get_verdict(run_id: str, request: Request) -> dict[str, Any]:
    """Full pipeline verdict JSON for the assessment panel and raw drawer."""

    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    workspace = Path(run.workspace)
    analysis_root = workspace / "analysis"
    source_path: str | None = None
    payload: dict[str, Any] | None = None
    if analysis_root.is_dir():
        for verdict_path in sorted(analysis_root.glob("*/verdict/verdict.json")):
            try:
                candidate = json.loads(verdict_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(candidate, dict):
                payload = candidate
                source_path = verdict_path.relative_to(workspace).as_posix()
                break
    if payload is None:
        return {"run_id": run_id, "available": False, "reason": "this run produced no verdict.json"}
    return {
        "run_id": run_id,
        "available": True,
        "source_path": source_path,
        "source_artifact_id": (
            artifact_id_for(run_id, source_path) if source_path else None
        ),
        "verdict": payload,
    }


# ---------------------------------------------------------------------------
# Artifacts (run-scoped)
# ---------------------------------------------------------------------------


@router.get("/runs/{run_id}/artifacts", response_model=ArtifactListResponse, tags=["artifacts"])
def list_artifacts(run_id: str, request: Request) -> ArtifactListResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    index = run.artifact_index
    return ArtifactListResponse(
        run_id=run_id,
        artifacts=index.artifacts if index else [],
        inputs=index.inputs if index else [],
    )


def _find_artifact(run: Run, artifact_id: str) -> Artifact | None:
    for artifact in index_all_artifacts(run.artifact_index):
        if artifact.id == artifact_id:
            return artifact
    return None


@router.get("/runs/{run_id}/artifacts/{artifact_id}", tags=["artifacts"])
def get_artifact(run_id: str, artifact_id: str, request: Request) -> Response:
    """Return artifact bytes for this run; path traversal is rejected (404)."""

    if ".." in artifact_id or artifact_id.startswith("/") or "\\" in artifact_id:
        raise HTTPException(status_code=404, detail="artifact not found")
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    artifact = _find_artifact(run, artifact_id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    artifact_path = (Path(run.workspace) / artifact.path).resolve()
    try:
        artifact_path.relative_to(Path(run.workspace).resolve())
    except ValueError:
        raise HTTPException(status_code=404, detail="artifact not found")
    if not artifact_path.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    return Response(content=artifact_path.read_bytes(), media_type="application/octet-stream")


@router.get("/artifacts/{artifact_id}", tags=["artifacts"], deprecated=True)
def get_artifact_legacy(artifact_id: str, request: Request) -> Response:
    """Removed unscoped route: 410 with the run-scoped replacement."""

    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail={
            "message": "unscoped artifact downloads were removed in Phase 3",
            "new_route": "/api/v1/runs/{run_id}/artifacts/{artifact_id}",
        },
    )


# ---------------------------------------------------------------------------
# Previews and workspace data
# ---------------------------------------------------------------------------


@router.get("/runs/{run_id}/layers", response_model=LayersResponse, tags=["previews"])
def get_layers(run_id: str, request: Request) -> LayersResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return build_layers(run_id, _store(request).run_dir(_content_run_id(run)))


@router.get("/runs/{run_id}/previews/{preview_id}.png", tags=["previews"])
def get_preview_png(run_id: str, preview_id: str, request: Request) -> Response:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if ".." in preview_id or "/" in preview_id or "\\" in preview_id:
        raise HTTPException(status_code=404, detail="preview not found")
    path = _store(request).run_dir(_content_run_id(run)) / "previews" / ("%s.png" % preview_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="preview not found")
    return Response(content=path.read_bytes(), media_type="image/png")


@router.post("/runs/{run_id}/previews/rebuild", tags=["previews"])
def rebuild_previews(run_id: str, request: Request) -> dict[str, Any]:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if run.request.mode == "replay":
        raise HTTPException(status_code=409, detail="replay runs are read-only")
    registry = _registry(request)
    source_dir = _site_source_dir(registry, run.site_id)
    if source_dir is None:
        raise HTTPException(status_code=409, detail="site has no prepared source cache")
    index = build_previews(
        run_id=run_id,
        site_id=run.site_id,
        workspace=run.workspace,
        source_dir=source_dir,
        cache_root=_cache_root(request),
    )
    return {
        "run_id": run_id,
        "preview_count": len(index.previews),
        "warnings": index.warnings,
    }


@router.get("/runs/{run_id}/timeseries", response_model=TimeseriesResponse, tags=["previews"])
def get_timeseries(run_id: str, request: Request) -> TimeseriesResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return build_timeseries(run_id, run.workspace)


@router.get("/runs/{run_id}/candidates", response_model=CandidatesResponse, tags=["previews"])
def get_candidates(run_id: str, request: Request) -> CandidatesResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return build_candidates(run_id, run.workspace)


@router.get("/runs/{run_id}/charts", response_model=ChartsResponse, tags=["previews"])
def get_charts(run_id: str, request: Request) -> ChartsResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return build_charts(run_id, run.workspace)


@router.get("/runs/{run_id}/charts/{chart_id}.png", tags=["previews"])
def get_chart_png(run_id: str, chart_id: str, request: Request) -> Response:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if ".." in chart_id or "/" in chart_id or "\\" in chart_id:
        raise HTTPException(status_code=404, detail="chart not found")
    path = find_chart_path(run_id, run.workspace, chart_id)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="chart not found")
    return Response(content=path.read_bytes(), media_type="image/png")


@router.get(
    "/runs/{run_id}/layers/{artifact_id}/sample",
    response_model=SampleResponse,
    tags=["previews"],
)
def sample_layer(
    run_id: str,
    artifact_id: str,
    request: Request,
    lon: float,
    lat: float,
) -> SampleResponse:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    artifact = _find_artifact(run, artifact_id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    return sample_artifact(
        run_id=run_id, workspace=run.workspace, artifact=artifact, lon=lon, lat=lat
    )


# ---------------------------------------------------------------------------
# Provenance (Phase 4)
# ---------------------------------------------------------------------------


def _read_json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _provenance_payload(run: Run, request: Request) -> dict[str, Any]:
    bundle_id = _run_bundle_id(run, request)
    workspace = Path(run.workspace)
    provenance = None
    if bundle_id:
        provenance = _read_json_file(workspace / "bundles" / bundle_id / "provenance.json")
    environment = (
        run.request.environment.model_dump(mode="json") if run.request.environment else None
    )
    index = run.artifact_index
    site = _registry(request).load(run.site_id)
    boundary_sha = site.record.boundary_file.checksum if site and site.record else None
    reports = report_store.list_run_reports(
        run.run_id, _store(request).run_dir(run.run_id), _store(request).root
    )
    chain: list[dict[str, Any]] = [
        {
            "id": "boundary",
            "label": "Boundary file",
            "hash": boundary_sha,
            "covers": "the official boundary geometry used for this site",
        },
        {
            "id": "source_cache",
            "label": "Source cache",
            "hash": (provenance or {}).get("cache_key"),
            "covers": "the prepared satellite scenes and their manifests",
        },
        {
            "id": "config",
            "label": "Config",
            "hash": (provenance or {}).get("config_hash"),
            "covers": "the analysis configuration and thresholds",
        },
        {
            "id": "analysis",
            "label": "Analysis",
            "hash": (provenance or {}).get("analysis_fingerprint"),
            "covers": "the derived series, indices and change outputs",
        },
        {
            "id": "bundle",
            "label": "Bundle",
            "hash": (provenance or {}).get("bundle_sha256"),
            "covers": "the provenance bundle that ties the run together",
        },
    ]
    for report in reports:
        chain.append(
            {
                "id": "report:%s" % report.get("report_id"),
                "label": report.get("label") or "Report",
                "hash": report.get("sha256"),
                "covers": "a generated report package for this run",
                "report_id": report.get("report_id"),
            }
        )
    return {
        "run_id": run.run_id,
        "bundle_id": bundle_id,
        "available": provenance is not None,
        "provenance": provenance,
        "environment": environment,
        "chain": chain,
        "artifacts": [
            {
                "path": artifact.path,
                "sha256": artifact.sha256,
                "role": artifact.role,
                "kind": artifact.kind,
            }
            for artifact in (index.artifacts if index else [])
        ],
        "inputs": [
            {"path": artifact.path, "sha256": artifact.sha256}
            for artifact in (index.inputs if index else [])
        ],
    }


@router.get("/runs/{run_id}/provenance", tags=["provenance"])
def get_provenance(run_id: str, request: Request) -> dict[str, Any]:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return _provenance_payload(run, request)


@router.post("/runs/{run_id}/provenance/verify", tags=["provenance"])
def verify_provenance(run_id: str, request: Request) -> dict[str, Any]:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    bundle_id = _run_bundle_id(run, request)
    workspace = run.workspace
    results: list[dict[str, Any]] = []
    bundle_result: dict[str, Any] | None = None
    if bundle_id:
        bundle_result = report_store.verify_bundle_live(workspace, bundle_id)
        results.append({"node": "bundle", "bundle_id": bundle_id, **bundle_result})
        report_dir = Path(workspace) / "reports" / bundle_id
        if report_dir.is_dir() and (report_dir / "report.json").is_file():
            verification = report_store.verify_pipeline_report(workspace, bundle_id)
            results.append(
                {
                    "node": "report",
                    "report_id": "pipeline-%s" % bundle_id,
                    "status": verification["status"],
                    "problems": verification["problems"],
                    "verified_utc": verification["verified_utc"],
                }
            )
    else:
        results.append(
            {
                "node": "bundle",
                "status": "unavailable",
                "output": "this run produced no provenance bundle",
                "verified_utc": utc_now().isoformat(),
            }
        )
    return {
        "run_id": run_id,
        "bundle_id": bundle_id,
        "results": results,
        "verified_utc": utc_now().isoformat(),
    }


# ---------------------------------------------------------------------------
# Reports (Phase 4)
# ---------------------------------------------------------------------------


def _site_bundle(request: Request, site_id: str):
    bundle = _registry(request).load(site_id)
    if bundle is None or bundle.record is None:
        raise HTTPException(status_code=404, detail="CAMPA site not found")
    return bundle


def _run_bundle_id(run: Run, request: Request | None = None) -> str | None:
    source = run
    if run.request.mode == "replay" and run.request.replay_of and request is not None:
        maybe = _store(request).get(run.request.replay_of)
        if maybe is not None:
            source = maybe
    bundle_id: str | None = None
    for step in source.job.steps:
        if step.bundle_id and step.stage == "run_audit":
            bundle_id = step.bundle_id
    return bundle_id


@router.post("/runs/{run_id}/reports/pipeline", tags=["reports"])
def generate_pipeline_report(
    run_id: str, request: Request, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if run.request.mode == "replay":
        raise HTTPException(status_code=409, detail="replay runs are read-only")
    bundle_id = (payload or {}).get("bundle_id") or _run_bundle_id(run, request)
    if not bundle_id:
        raise HTTPException(
            status_code=409,
            detail="this run produced no bundle; a pipeline report needs an explicit bundle id",
        )
    try:
        return report_store.generate_pipeline_report(
            run_id=run_id,
            workspace=run.workspace,
            run_dir=_store(request).run_dir(run_id),
            bundle_id=str(bundle_id),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail="pipeline report failed: %s" % exc)


@router.post("/runs/{run_id}/reports/assessment", tags=["reports"])
def generate_assessment(run_id: str, request: Request) -> dict[str, Any]:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if run.request.mode == "replay":
        raise HTTPException(status_code=409, detail="replay runs are read-only")
    bundle = _site_bundle(request, run.site_id)
    environment = (
        run.request.environment.model_dump(mode="json") if run.request.environment else None
    )
    record = compose_assessment(
        run_id=run_id,
        site_id=run.site_id,
        workspace=run.workspace,
        run_dir=_store(request).run_dir(run_id),
        bundle_id=_run_bundle_id(run, request),
        site_record=bundle.record.model_dump(mode="json"),
        boundary_summary=bundle.boundary.model_dump(mode="json") if bundle.boundary else None,
        readiness=bundle.readiness.model_dump(mode="json") if bundle.readiness else None,
        environment=environment,
        artifact_index=run.artifact_index,
    )
    return report_store.register_report(
        run_id=run_id, run_dir=_store(request).run_dir(run_id), record=record
    )


@router.get("/runs/{run_id}/reports", tags=["reports"])
def list_reports(run_id: str, request: Request) -> dict[str, Any]:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    source_id, source_dir = _reports_backing(run, _store(request))
    records = report_store.list_run_reports(source_id, source_dir, _store(request).root)
    return {
        "run_id": run_id,
        "reports": records,
        "replay_of": run.request.replay_of if run.request.mode == "replay" else None,
    }


@router.get("/runs/{run_id}/reports/{report_id}", tags=["reports"])
def get_report(run_id: str, report_id: str, request: Request) -> Response:
    run = _store(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    source_id, source_dir = _reports_backing(run, _store(request))
    record = report_store.find_run_report(source_id, report_id, source_dir, _store(request).root)
    if record is None:
        raise HTTPException(status_code=404, detail="report not found")
    path = report_store.resolve_record_path(record, source_dir, _store(request).root)
    if path is None:
        raise HTTPException(status_code=404, detail="report file not found")
    media = "application/pdf" if path.suffix.lower() == ".pdf" else "text/html"
    return Response(
        content=path.read_bytes(),
        media_type=media,
        headers={"Content-Disposition": 'inline; filename="%s"' % path.name},
    )


@router.get("/reports/consolidated", tags=["reports"])
def list_consolidated(request: Request) -> dict[str, Any]:
    return {"reports": report_store.load_consolidated(_store(request).root)}


@router.post("/reports/consolidated", tags=["reports"])
def create_consolidated(request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = payload or {}
    run_ids = body.get("run_ids")
    if not isinstance(run_ids, list) or not run_ids:
        raise HTTPException(status_code=422, detail="run_ids must be a non-empty list")
    entries: list[dict[str, Any]] = []
    seen_sites: set[str] = set()
    for run_id in run_ids:
        if not isinstance(run_id, str):
            raise HTTPException(status_code=422, detail="run_ids must be strings")
        run = _store(request).get(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found: %s" % run_id)
        if _store(request).rollup_status(run.job) != "completed":
            raise HTTPException(
                status_code=409, detail="run is not completed: %s" % run_id
            )
        if run.site_id in seen_sites:
            raise HTTPException(
                status_code=422, detail="choose one run per site (duplicate %s)" % run.site_id
            )
        seen_sites.add(run.site_id)
        bundle = _site_bundle(request, run.site_id)
        entries.append(
            {
                "run_id": run_id,
                "workspace": run.workspace,
                "site_record": bundle.record.model_dump(mode="json"),
                "readiness": bundle.readiness.model_dump(mode="json") if bundle.readiness else None,
            }
        )
    try:
        record = compose_consolidated(
            runs=entries,
            runs_root=_store(request).root,
            run_dir_for=_store(request).run_dir,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail="consolidated report failed: %s" % exc)
    report_store.upsert_consolidated(_store(request).root, record)
    return record


# ---------------------------------------------------------------------------
# Preflight and fallback (Phase 4, F)
# ---------------------------------------------------------------------------


@router.get("/preflight", tags=["system"])
def preflight(request: Request) -> dict[str, Any]:
    return preflight_mod.build_preflight(
        _registry(request), _store(request), _cache_root(request)
    )


@router.get("/campa/sites/{site_id}/fallback", tags=["campa"])
def get_fallback(site_id: str, request: Request) -> dict[str, Any]:
    _site_dir(_registry(request), site_id)
    entry = fallback_store.get(_store(request).root, site_id)
    if entry is None:
        return {"site_id": site_id, "available": False, "reason": "no fallback run has been designated"}
    run = _store(request).get(str(entry.get("run_id")))
    if run is None:
        return {"site_id": site_id, "available": False, "reason": "the designated run no longer exists"}
    return {
        "site_id": site_id,
        "available": True,
        "run_id": entry.get("run_id"),
        "bundle_id": entry.get("bundle_id"),
        "designated_utc": entry.get("designated_utc"),
        "reports": entry.get("reports") or [],
    }


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


def create_app(
    *,
    sites_dir: str | Path | None = None,
    cors_origins: list[str] | None = None,
    runs_dir: str | Path | None = None,
    step_timeout_s: float | None = None,
    cache_root: str | Path | None = None,
    host: str | None = None,
    port: int | None = None,
    log_summary: bool = True,
):
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    settings.ensure_env_loaded()
    host = host or os.environ.get("GEOCAM_API_HOST", "127.0.0.1")
    try:
        port = int(port or os.environ.get("GEOCAM_API_PORT", "8000"))
    except ValueError:
        port = 8000

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        recovered = ensure_startup_recovery(app.state.store)
        if recovered:
            print("GeoCAM: recovered %d interrupted run(s) at startup" % recovered, file=sys.stderr)
        app.state.queue.start()
        if log_summary:
            settings.log_startup_summary(host=host, port=port)
        try:
            yield
        finally:
            app.state.queue.shutdown()

    app = FastAPI(
        title="GeoCAM API",
        description="CAMPA site registry, run orchestration, map previews and monitoring data.",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.registry = SiteRegistry(
        sites_dir if sites_dir is not None else settings.sites_dir()
    )
    app.state.store = RunStore(runs_dir if runs_dir is not None else settings.runs_dir())
    app.state.cache_root = Path(cache_root) if cache_root is not None else settings.cache_dir()
    app.state.cache_root.mkdir(parents=True, exist_ok=True)
    app.state.queue = RunQueue(
        app.state.store,
        app.state.registry.root,
        step_timeout_s=step_timeout_s,
        cache_root=app.state.cache_root,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins if cors_origins is not None else _cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS", "DELETE"],
        allow_headers=["*"],
    )
    app.include_router(router)

    @app.get("/health", response_model=HealthResponse, include_in_schema=False)
    def root_health(request: Request) -> HealthResponse:
        return _health_payload(request)

    # Phase 4 F3: serve the built frontend from the same process for the demo.
    dist = settings.FRONTEND_DIR / "dist"
    if dist.is_dir() and (dist / "index.html").is_file():
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles

        assets = dist / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str) -> Response:
            if full_path == "health" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="not found")
            candidate = (dist / full_path).resolve()
            try:
                candidate.relative_to(dist.resolve())
            except ValueError:
                raise HTTPException(status_code=404, detail="not found")
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


app = create_app()