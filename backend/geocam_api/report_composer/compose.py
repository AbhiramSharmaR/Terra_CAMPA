"""Compose the GeoCAM Monitoring Assessment (blueprint section 8).

Presentation only: every value is read from the run's own artifacts, previews,
verdict mapping, site record and provenance.  No scientific computation is
performed here.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..analysis_selection import select_newest_analysis
from ..jobs.artifact_index import all_artifacts
from ..previews import (
    build_candidates,
    build_charts,
    build_layers,
    build_timeseries,
    find_chart_path,
)
from ..verdict_mapping import field_notice, map_verdict, state_label
from .figures import trajectory_chart
from .render import html_to_pdf

_TEMPLATES = Path(__file__).resolve().parent / "templates"
_CAVEAT = (
    "This is a satellite-based monitoring assessment. It supports prioritisation for "
    "field verification and does not certify planting completion or determine legal status. "
    "Monitoring assessment — not an official CAMPA audit or certificate."
)
_FOOTER = "Monitoring assessment — not an official CAMPA audit or certificate"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _data_url(path: Path) -> str | None:
    if not path.is_file():
        return None
    payload = base64.b64encode(path.read_bytes()).decode("ascii")
    return "data:image/png;base64,%s" % payload


def _find_verdict(workspace: Path) -> dict[str, Any] | None:
    analysis = select_newest_analysis(workspace)
    if analysis is not None:
        payload = _read_json(analysis / "verdict" / "verdict.json")
        if isinstance(payload, dict):
            return payload
    audit = _read_json(workspace / "audit_result.json")
    if isinstance(audit, dict) and isinstance(audit.get("verdict"), dict):
        return audit["verdict"]
    return None


def _find_provenance(workspace: Path, bundle_id: str | None) -> dict[str, Any] | None:
    if not bundle_id:
        return None
    payload = _read_json(workspace / "bundles" / bundle_id / "provenance.json")
    return payload if isinstance(payload, dict) else None


def _ring_geometry(geometry: dict[str, Any] | None) -> list[list[tuple[float, float]]]:
    """Extract polygon rings (lon/lat) from a GeoJSON geometry."""

    if not isinstance(geometry, dict):
        return []
    kind = geometry.get("type")
    if kind == "Polygon":
        return [[tuple(point) for point in ring] for ring in geometry.get("coordinates") or []]
    if kind == "MultiPolygon":
        rings: list[list[tuple[float, float]]] = []
        for polygon in geometry.get("coordinates") or []:
            for ring in polygon:
                rings.append([tuple(point) for point in ring])
        return rings
    return []


def _boundary_svg(preview: dict[str, Any], geometry: dict[str, Any] | None) -> str | None:
    """Map the boundary into the preview image space as an inline SVG overlay."""

    corners = preview.get("corners")
    if not corners or len(corners) != 4 or not geometry:
        return None
    (lon_tl, lat_tl), (lon_tr, _), (_, _lat_br), (_, lat_bl) = (
        corners[0],
        corners[1],
        corners[2],
        corners[3],
    )
    span_lon = (lon_tr - lon_tl) or 1.0
    span_lat = (lat_tl - lat_bl) or 1.0
    paths: list[str] = []
    for ring in _ring_geometry(geometry):
        points = []
        for lon, lat in ring:
            x = (lon - lon_tl) / span_lon * 100.0
            y = (lat_tl - lat) / span_lat * 100.0
            points.append("%.2f,%.2f" % (x, y))
        if points:
            paths.append("M " + " L ".join(points) + " Z")
    if not paths:
        return None
    return (
        '<svg class="boundary-overlay" viewBox="0 0 100 100" preserveAspectRatio="none" '
        'aria-hidden="true"><path d="%s" vector-effect="non-scaling-stroke" /></svg>' % " ".join(paths)
    )


def _true_colour(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    dated = [item for item in items if item.get("kind") == "true_colour" and item.get("date")]
    return sorted(dated, key=lambda item: item["date"])


def _finding(statement: str, source: str) -> dict[str, str]:
    return {"statement": statement, "source": source}


def _build_findings(
    *,
    timeseries: dict[str, Any],
    boundary: dict[str, Any] | None,
    candidates: dict[str, Any],
    verdict: dict[str, Any] | None,
    changes_summary: dict[str, Any] | None,
) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    series = timeseries.get("series") or []
    seasons = [point for point in series if not point.get("missing")]
    if seasons:
        years = ", ".join(str(point.get("season_year")) for point in seasons)
        findings.append(
            _finding(
                "%d season(s) of observations were available (%s)." % (len(seasons), years),
                "series/annual_summary.csv",
            )
        )
    if boundary:
        reported = boundary.get("reported_area_ha")
        mapped = boundary.get("area_ha_projected")
        if mapped is not None:
            findings.append(
                _finding(
                    "The mapped boundary area is %.4f ha%s."
                    % (
                        mapped,
                        (
                            " against a reported %.4f ha" % reported
                            if isinstance(reported, (int, float))
                            else " (no reported area in the source record)"
                        ),
                    ),
                    "boundary_report.json",
                )
            )
    feature_count = candidates.get("feature_count")
    findings.append(
        _finding(
            "The configured change method returned %s candidate polygon(s); %s."
            % (feature_count, candidates.get("note") or "see the spatial evidence section"),
            "changes/changes.geojson",
        )
    )
    if isinstance(changes_summary, dict):
        totals = changes_summary.get("totals")
        if isinstance(totals, dict):
            area_keys = {k: v for k, v in totals.items() if "area" in k.lower()}
            if area_keys:
                first_key = sorted(area_keys)[0]
                findings.append(
                    _finding(
                        "Change statistics report %s=%s ha." % (first_key, area_keys[first_key]),
                        "changes/changes_summary.json",
                    )
                )
    if verdict:
        gates = {gate.get("check"): gate for gate in verdict.get("decision_trace") or []}
        did_gate = gates.get("P1_latest_did") or gates.get("P1_above_placebo_q95")
        if isinstance(did_gate, dict):
            findings.append(
                _finding(
                    "Difference-in-differences check: %s." % (did_gate.get("reason") or "see gates"),
                    "verdict/verdict.json",
                )
            )
        rain = gates.get("P1_no_rain_confounding")
        if isinstance(rain, dict) and rain.get("passed") is False:
            findings.append(
                _finding("Rainfall confounding was flagged for at least one season.", "verdict/verdict.json")
            )
    return findings[:5]


def _not_produced(
    *,
    candidates: dict[str, Any],
    site_record: dict[str, Any],
    verdict: dict[str, Any] | None,
) -> list[dict[str, str]]:
    items = [
        {
            "element": "NDVI difference / change raster",
            "reason": "the pipeline writes a categorical change class, not a zero-centred difference raster",
        },
        {
            "element": "Standalone cloud / valid-observation mask raster",
            "reason": "valid coverage exists only as per-scene valid_fraction and the n_obs band",
        },
    ]
    if not site_record.get("plantation_date"):
        items.append(
            {"element": "Official plantation date marker", "reason": "no date in the source record"}
        )
    progress = site_record.get("progress_status") or {}
    if not (isinstance(progress, dict) and progress.get("status")):
        items.append(
            {"element": "Administrative progress", "reason": "not available in the source record"}
        )
    if not candidates.get("feature_count"):
        items.append(
            {
                "element": "Candidate change polygons",
                "reason": "no qualifying change was detected by the configured method",
            }
        )
    gates = {gate.get("check"): gate for gate in (verdict or {}).get("decision_trace") or []}
    did_gate = gates.get("P1_latest_did")
    if isinstance(did_gate, dict) and did_gate.get("passed") is False:
        items.append(
            {
                "element": "Difference-in-differences estimate shown in the narrative",
                "reason": "the effect gate did not pass; the gate and reason are shown instead",
            }
        )
    return items


def build_context(
    *,
    run_id: str,
    site_id: str,
    workspace: str | Path,
    run_dir: str | Path,
    bundle_id: str | None,
    site_record: dict[str, Any],
    boundary_summary: dict[str, Any] | None,
    readiness: dict[str, Any] | None,
    environment: dict[str, Any] | None,
    artifact_index: Any,
) -> dict[str, Any]:
    workspace_path = Path(workspace).resolve()
    run_dir_path = Path(run_dir).resolve()

    timeseries = build_timeseries(run_id, str(workspace_path)).model_dump(mode="json")
    layers = build_layers(run_id, str(run_dir_path)).model_dump(mode="json")
    candidates = build_candidates(run_id, str(workspace_path)).model_dump(mode="json")
    charts = build_charts(run_id, str(workspace_path)).model_dump(mode="json")
    verdict = _find_verdict(workspace_path) or {}
    mapping = map_verdict(verdict)
    notice = field_notice(verdict)
    provenance = _find_provenance(workspace_path, bundle_id) or {}

    inputs = [item for group in layers.get("groups") or [] if group.get("role") == "input" for item in group.get("items") or []]
    true_colour = _true_colour(inputs)
    before = true_colour[0] if true_colour else None
    after = true_colour[-1] if len(true_colour) > 1 else (true_colour[0] if true_colour else None)

    changes_summary = None
    for artifact in all_artifacts(artifact_index):
        if artifact.path.endswith("changes/changes_summary.json"):
            changes_summary = _read_json(workspace_path / artifact.path)
            break

    def preview_png(item: dict[str, Any] | None) -> str | None:
        if not item:
            return None
        return _data_url(run_dir_path / item["relative_path"])

    study_image = preview_png(true_colour[-1] if true_colour else None)
    study_overlay = _boundary_svg(true_colour[-1] if true_colour else {}, boundary_summary.get("geometry") if boundary_summary else None)

    featured_ndvi = next(
        (
            item
            for group in layers.get("groups") or []
            if group.get("role") == "output"
            for item in group.get("items") or []
            if item.get("kind") == "ndvi"
        ),
        None,
    )
    change_item = next(
        (
            item
            for group in layers.get("groups") or []
            if group.get("role") == "output"
            for item in group.get("items") or []
            if item.get("kind") in {"change_class", "persistence_mask"}
        ),
        None,
    )

    trajectory_png = trajectory_chart(
        timeseries, run_dir_path / "reports" / "_figures" / "trajectory.png"
    )
    pipeline_chart = next(
        (chart for chart in charts.get("charts") or [] if chart.get("name") == "trajectory.png"),
        None,
    )
    pipeline_chart_png = None
    if pipeline_chart:
        chart_path = find_chart_path(run_id, str(workspace_path), pipeline_chart.get("chart_id"))
        if chart_path is not None:
            pipeline_chart_png = _data_url(chart_path)

    input_artifact_count = sum(1 for artifact in all_artifacts(artifact_index) if artifact.role == "input")

    thumbnail = before or after
    return {
        "generated_utc": _now(),
        "run_id": run_id,
        "site_id": site_id,
        "bundle_id": bundle_id,
        "footer": _FOOTER,
        "caveat": _CAVEAT,
        "report_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "site": site_record,
        "readiness": readiness or {},
        "boundary": boundary_summary or {},
        "period": {
            "start": (site_record.get("satellite_period") or {}).get("start"),
            "end": (site_record.get("satellite_period") or {}).get("end"),
        },
        "thumbnail": {
            "image": preview_png(thumbnail),
            "caption": (thumbnail or {}).get("subtitle"),
        },
        "executive": {
            "label": state_label(mapping.state),
            "justification": mapping.justification,
            "notice_label": notice.label if notice else None,
            "notice_detail": notice.detail if notice else None,
            "notice_kind": notice.kind if notice else None,
            "verdict_headline": verdict.get("headline"),
            "findings": _build_findings(
                timeseries=timeseries,
                boundary=boundary_summary,
                candidates=candidates,
                verdict=verdict,
                changes_summary=changes_summary,
            ),
        },
        "study": {
            "image": study_image,
            "overlay": study_overlay,
            "reported_area_ha": (boundary_summary or {}).get("reported_area_ha"),
            "mapped_area_ha": (boundary_summary or {}).get("area_ha_projected"),
            "discrepancy_pct": (boundary_summary or {}).get("area_discrepancy_pct"),
            "geometry_valid": (boundary_summary or {}).get("geometry_valid"),
            "validity_reason": (boundary_summary or {}).get("validity_reason"),
            "crs_projected": (boundary_summary or {}).get("crs_projected"),
            "checksum": (boundary_summary or {}).get("checksum"),
        },
        "inventory": {
            "input_count": len(inputs),
            "input_raster_count": input_artifact_count,
            "dates": layers.get("dates") or [],
            "date_count": len(layers.get("dates") or []),
            "external": [
                "ESA WorldCover (external reference; not a GeoSpectra model prediction)",
                "Hansen Global Forest Change (external reference)",
            ],
        },
        "methodology": {
            "phase_mode": verdict.get("phase_mode"),
            "thresholds": verdict.get("thresholds_used") or {},
            "gates": verdict.get("decision_trace") or [],
            "limitations": verdict.get("limitations") or [],
        },
        "before_after": {
            "before_image": preview_png(before),
            "after_image": preview_png(after),
            "before_date": (before or {}).get("date"),
            "after_date": (after or {}).get("date"),
            "subtitle": (after or {}).get("subtitle"),
        },
        "trajectory": {
            "chart": _data_url(trajectory_png) if trajectory_png else None,
            "pipeline_chart": pipeline_chart_png,
            "pipeline_caption": (
                (pipeline_chart or {}).get("description") or "pipeline trajectory chart"
            ),
        },
        "spatial": {
            "image": preview_png(change_item),
            "feature_count": candidates.get("feature_count"),
            "note": candidates.get("note"),
            "method": candidates.get("method"),
            "summary": changes_summary,
        },
        "assessment": {
            "label": state_label(mapping.state),
            "justification": mapping.justification,
            "notice_label": notice.label if notice else None,
            "notice_detail": notice.detail if notice else None,
            "notice_kind": notice.kind if notice else None,
            "gates": verdict.get("decision_trace") or [],
            "confidence": verdict.get("confidence"),
            "confidence_label": verdict.get("confidence_label"),
        },
        "limitations": {"not_produced": _not_produced(candidates=candidates, site_record=site_record, verdict=verdict)},
        "appendix": {
            "provenance": provenance,
            "environment": environment or {},
            "artifacts": [
                {"path": artifact.path, "sha256": artifact.sha256, "role": artifact.role}
                for artifact in all_artifacts(artifact_index)
            ],
            "inputs": [
                {"path": artifact.path, "sha256": artifact.sha256}
                for artifact in (getattr(artifact_index, "inputs", None) or [])
            ],
        },
    }


def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(_TEMPLATES)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def compose_assessment(
    *,
    run_id: str,
    site_id: str,
    workspace: str | Path,
    run_dir: str | Path,
    bundle_id: str | None,
    site_record: dict[str, Any],
    boundary_summary: dict[str, Any] | None,
    readiness: dict[str, Any] | None,
    environment: dict[str, Any] | None,
    artifact_index: Any,
) -> dict[str, Any]:
    """Render the assessment to HTML (and PDF when Chromium is available)."""

    context = build_context(
        run_id=run_id,
        site_id=site_id,
        workspace=workspace,
        run_dir=run_dir,
        bundle_id=bundle_id,
        site_record=site_record,
        boundary_summary=boundary_summary,
        readiness=readiness,
        environment=environment,
        artifact_index=artifact_index,
    )
    template = _environment().get_template("assessment.html.j2")
    html = template.render(**context)

    reports_dir = Path(run_dir).resolve() / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    html_path = reports_dir / "geocam_assessment.html"
    html_path.write_text(html, encoding="utf-8")
    pdf_path = reports_dir / "geocam_assessment.pdf"
    ok, reason = html_to_pdf(html, pdf_path, run_id=run_id)

    report_id = "geocam-assessment"
    if ok and pdf_path.is_file():
        return {
            "report_id": report_id,
            "type": "assessment",
            "label": "GeoCAM Monitoring Assessment",
            "status": "generated",
            "path": pdf_path.relative_to(Path(run_dir).resolve()).as_posix(),
            "sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
            "size": pdf_path.stat().st_size,
            "generated_utc": _now(),
            "verification": {"status": "not_applicable", "problems": [], "verified_utc": None},
            "run_ids": [run_id],
        }
    return {
        "report_id": report_id,
        "type": "assessment",
        "label": "GeoCAM Monitoring Assessment",
        "status": "html_only",
        "reason": reason,
        "path": html_path.relative_to(Path(run_dir).resolve()).as_posix(),
        "sha256": hashlib.sha256(html_path.read_bytes()).hexdigest(),
        "size": html_path.stat().st_size,
        "generated_utc": _now(),
        "verification": {"status": "not_applicable", "problems": [], "verified_utc": None},
        "run_ids": [run_id],
    }
