"""Blueprint 3.2 readiness assessment for a CAMPA site record."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from ..models import (
    BoundarySummary,
    CacheManifest,
    ReadinessAssessment,
    ReadinessCheck,
    SiteRecord,
)

_READY_CACHE_STATES = {"ready", "complete", "ok", "up_to_date", "up-to-date"}
_NON_EVIDENCE_STATUSES = {"", "not reported", "unclear", "unknown", "none", "null"}


def _admin_record_present(record: SiteRecord) -> bool:
    status = (record.progress_status.status or "").strip().lower() if record.progress_status else ""
    if status and status not in _NON_EVIDENCE_STATUSES:
        return True
    return any(
        (document.title or document.url or document.document_type)
        for document in record.supporting_documents
    )


def _complete_post_seasons(plantation: date, end: date) -> int:
    if end <= plantation:
        return 0
    # Conservative full-year count.  The pipeline's own seasonal gate remains
    # authoritative once a run exists; this is a registry-level readiness test.
    return max(0, int((end - plantation).days // 365.25))


def assess_readiness(
    record: SiteRecord,
    boundary: BoundarySummary | None,
    cache: CacheManifest | None,
    *,
    config_present: bool,
) -> ReadinessAssessment:
    period = (cache.date_range if cache else None) or record.satellite_period
    cache_ready = bool(cache and str(cache.status).strip().lower() in _READY_CACHE_STATES)
    boundary_ok = bool(
        boundary
        and boundary.geometry_valid
        and boundary.area_ha_projected is not None
        and boundary.area_ha_projected > 0
    )
    identity_ok = bool(record.site_id and record.site_name and (record.source_url or record.state))
    date_ok = record.plantation_date is not None
    admin_ok = _admin_record_present(record)
    area_ok = record.reported_area_ha is not None
    period_ok = period is not None

    pre_ok = False
    post_count = 0
    if period and record.plantation_date:
        pre_ok = period.start <= (record.plantation_date - timedelta(days=180))
        post_count = _complete_post_seasons(record.plantation_date, period.end)
    two_post_ok = post_count >= 2

    checks = [
        ReadinessCheck(
            key="official_identity",
            label="Official site identity",
            passed=identity_ok,
            detail=(
                "Official identifier, name and source context are recorded."
                if identity_ok
                else "Official identifier, name or source context is missing."
            ),
        ),
        ReadinessCheck(
            key="usable_boundary",
            label="Usable boundary",
            passed=boundary_ok,
            detail=(
                "Boundary exists, checksum matches and geometry is valid."
                if boundary_ok
                else "Boundary is missing, checksum-mismatched or geometrically invalid."
            ),
        ),
        ReadinessCheck(
            key="activity_date",
            label="Reported activity date",
            passed=date_ok,
            detail=(
                "A plantation date is recorded."
                if date_ok
                else "No plantation date is recorded; the activity date is ambiguous."
            ),
        ),
        ReadinessCheck(
            key="reported_area",
            label="Reported area",
            passed=area_ok,
            detail=(
                "A reported area is recorded."
                if area_ok
                else "No reported area is recorded."
            ),
        ),
        ReadinessCheck(
            key="satellite_cache",
            label="Satellite cache and period",
            passed=bool(period_ok and cache_ready),
            detail=(
                "A prepared cache with a date range is recorded."
                if period_ok and cache_ready
                else "The prepared cache or its date range is missing or incomplete."
            ),
        ),
        ReadinessCheck(
            key="pre_activity_observations",
            label="Useful pre-activity observations",
            passed=pre_ok,
            detail=(
                "The satellite period begins at least six months before the recorded activity."
                if pre_ok
                else "The satellite period does not provide a clear pre-activity baseline."
            ),
        ),
        ReadinessCheck(
            key="two_post_activity_seasons",
            label="At least two complete post-activity seasons",
            passed=two_post_ok,
            detail=(
                "%d complete post-activity year(s) available." % post_count
                if two_post_ok
                else "Only %d complete post-activity year(s) available; two are required."
                % post_count
            ),
        ),
        ReadinessCheck(
            key="administrative_record",
            label="Supporting administrative record",
            passed=admin_ok,
            detail=(
                "A progress status or supporting document is recorded."
                if admin_ok
                else "No progress status or supporting document is recorded."
            ),
        ),
        ReadinessCheck(
            key="config",
            label="Site configuration",
            passed=config_present,
            detail=(
                "config.yaml is present and readable."
                if config_present
                else "config.yaml is missing or unreadable."
            ),
        ),
    ]

    critical = identity_ok and boundary_ok and date_ok and period_ok
    if not critical or cache is None:
        grade: Literal["A", "B", "C"] = "C"
        summary = (
            "C — Reject for flagship demonstration: identity, usable boundary, "
            "activity date or prepared imagery is missing or ambiguous."
        )
    elif not cache_ready or not two_post_ok:
        grade = "B"
        summary = (
            "B — Limited evidence: the site record and boundary exist, but cache "
            "readiness, temporal coverage or supporting material is incomplete."
        )
    elif pre_ok and admin_ok and area_ok and config_present:
        grade = "A"
        summary = (
            "A — Demonstration-ready: official record, usable boundary, activity "
            "date, pre-activity observations, at least two post-activity seasons, "
            "and an administrative record are present."
        )
    else:
        grade = "B"
        summary = (
            "B — Limited evidence: the site record and boundary exist, but one or "
            "more supporting readiness checks are incomplete."
        )

    reasons = [check.detail for check in checks if not check.passed]
    if grade == "A":
        reasons = [
            "All registry-level readiness checks pass; the pipeline's own evidence "
            "gates still apply to any future run."
        ]

    return ReadinessAssessment(
        grade=grade,
        reported_grade=record.readiness_grade,
        summary=summary,
        reasons=reasons,
        checks=checks,
        complete_post_seasons=post_count if period and record.plantation_date else None,
    )
