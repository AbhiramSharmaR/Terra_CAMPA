"""Candidate change polygons, passed through from the run's own GeoJSON."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import CandidatesResponse
from .timeseries import analysis_dir


def build_candidates(run_id: str, workspace: str | Path) -> CandidatesResponse:
    analysis = analysis_dir(workspace)
    if analysis is None:
        return CandidatesResponse(
            run_id=run_id, status="not_produced", reason="no analysis directory in this run"
        )
    geojson_path = analysis / "changes" / "changes.geojson"
    summary_path = analysis / "changes" / "changes_summary.json"
    summary: dict[str, Any] = {}
    if summary_path.is_file():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            summary = {}
    if not geojson_path.is_file():
        reason = summary.get("reason") or "the configured method did not produce change polygons"
        return CandidatesResponse(run_id=run_id, status="not_produced", reason=str(reason))
    if summary and summary.get("available") is False:
        return CandidatesResponse(
            run_id=run_id,
            status="not_produced",
            reason=str(summary.get("reason") or "change analysis unavailable"),
            method=summary.get("method"),
        )
    try:
        payload = json.loads(geojson_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return CandidatesResponse(
            run_id=run_id, status="not_produced", reason="change GeoJSON did not parse: %s" % exc
        )
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        features = []
    note = None
    if not features:
        note = (
            "No candidate areas met the configured persistence and area thresholds. "
            "This does not establish that no change occurred."
        )
    return CandidatesResponse(
        run_id=run_id,
        status="ok",
        method=summary.get("method"),
        crs="EPSG:4326",
        feature_count=len(features),
        features=features,
        note=note,
    )