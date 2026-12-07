"""Phase 5B summary contract builder.

``build_summary`` builds a frozen ``summary.json`` from a verified provenance
bundle directory (read only).  Missing source fields become ``null``; nothing
is invented.  ``validate_summary`` checks the structural contract and returns
a list of problem strings (empty = valid).

The summary is designed to be read by the UI; the one-page PDF renderer in
:mod:`src.audit.report.make_report` consumes the same dict.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from ..cache import read_json
from ..schemas import VERDICT_STATES

SCHEMA_VERSION = "1.0"
_RECENT_SEASONS = 3

_REQUIRED_TOP_KEYS = (
    "plot_id", "name", "synthetic", "injection", "source_note",
    "verdict", "phase_mode", "boundary", "key_metrics", "seasons",
    "hashes", "code", "files", "warnings", "limitations", "generated_utc",
)

_VERDICT_KEYS = (
    "state", "confidence", "confidence_label", "headline",
    "reasons", "data_sufficiency", "evidence_summary", "evidence",
)

_BOUNDARY_KEYS = (
    "area_ha", "centroid_lonlat", "bbox_lonlat", "reported_area_ha",
    "area_discrepancy_pct", "small_plot_flag",
)

_KEY_METRIC_KEYS = (
    "latest_season", "years_since_planting", "did", "ci_low", "ci_high",
    "placebo_p95", "observed_percentile_in_placebo", "positive_share",
    "recent_positive_share", "n_post_seasons", "control_quality",
    "matched_plot_fraction", "change_area_ha_by_class",
    "hansen_loss_after_planting_ha", "baseline_reliability",
)

_SEASON_KEYS = (
    "year", "did", "ci_low", "ci_high", "plot_ndvi", "control_ndvi",
    "rain_confounded",
)

_HASH_KEYS = (
    "bundle_sha256", "result_core_sha256", "boundary_sha256",
    "entry_sha256", "config_hash",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _number(value: Any) -> float | None:
    """Return a finite float, or ``None`` for missing/NaN/infinite values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if float(value) != float(number):
        return None
    return number


def _clean_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(v) for v in values]


def _post_seasons(inference: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Complete post-planting inference seasons (mirrors the verdict gate)."""
    seasons = inference.get("seasons") or []
    result: list[dict[str, Any]] = []
    for season in seasons:
        if not isinstance(season, Mapping):
            continue
        if season.get("complete") is False:
            continue
        if season.get("is_baseline") is True:
            continue
        ysp = season.get("years_since_planting")
        if ysp is not None:
            try:
                if float(ysp) <= 0.0:
                    continue
            except (TypeError, ValueError):
                pass
        result.append(season)
    return result


def _read_optional(path: Path) -> Any:
    try:
        if path.is_file():
            return read_json(path)
    except Exception:
        pass
    return None


def build_summary(bundle_dir: str | Path) -> dict[str, Any]:
    """Build a ``summary.json`` dict from a verified bundle directory.

    The bundle directory is read only.  Every field is taken from
    ``provenance.json``, ``audit_result.json``, ``verdict.json`` and
    ``plot.json`` inside the bundle; a missing source field becomes ``null``.
    """
    bdir = Path(bundle_dir)
    provenance = _read_optional(bdir / "provenance.json") or {}
    audit_result = _read_optional(bdir / "audit_result.json") or {}
    plot = _read_optional(bdir / "plot.json") or {}
    verdict = _read_optional(bdir / "verdict.json") or {}

    boundary = audit_result.get("boundary") or {}
    baseline = audit_result.get("baseline") or {}
    control = audit_result.get("control") or {}
    inference = audit_result.get("inference") or {}
    persistence = audit_result.get("persistence") or {}
    encroachment = audit_result.get("encroachment") or {}
    trajectory = audit_result.get("trajectory") or {}

    plot_id = provenance.get("plot_id") or plot.get("plot_id")
    name = plot.get("name")
    synthetic_value = plot.get("synthetic")
    synthetic = bool(synthetic_value) if synthetic_value is not None else None
    source_note = plot.get("source_note")

    # Injection truth summary: only meaningful for synthetic plots, taken from
    # the plot metadata the injection harness wrote into plot.json.
    injection: dict[str, Any] | None = None
    if synthetic:
        metadata = plot.get("metadata")
        if isinstance(metadata, Mapping):
            candidate = metadata.get("injection")
            if isinstance(candidate, Mapping):
                injection = {
                    "name": candidate.get("name"),
                    "seed": candidate.get("seed"),
                    "parameters": dict(candidate.get("parameters") or {}),
                }

    # --- Verdict section -------------------------------------------------
    verdict_state = verdict.get("state") if isinstance(verdict, Mapping) else None
    verdict_confidence = verdict.get("confidence") if isinstance(verdict, Mapping) else None
    verdict_confidence_label = (
        verdict.get("confidence_label") if isinstance(verdict, Mapping) else None
    )
    verdict_headline = verdict.get("headline") if isinstance(verdict, Mapping) else None
    verdict_reasons = _clean_list(
        verdict.get("reasons") if isinstance(verdict, Mapping) else None
    ) or None
    verdict_data_sufficiency = verdict.get("data_sufficiency") if isinstance(verdict, Mapping) else None
    verdict_evidence_summary = verdict.get("evidence_summary") if isinstance(verdict, Mapping) else None
    verdict_evidence = verdict.get("evidence") if isinstance(verdict, Mapping) else None
    if not isinstance(verdict_evidence, list):
        verdict_evidence = None

    verdict_section: dict[str, Any] = {
        "state": verdict_state,
        "confidence": verdict_confidence,
        "confidence_label": verdict_confidence_label,
        "headline": verdict_headline,
        "reasons": verdict_reasons,
        "data_sufficiency": verdict_data_sufficiency,
        "evidence_summary": verdict_evidence_summary,
        "evidence": verdict_evidence,
    }

    phase_mode = verdict.get("phase_mode") if isinstance(verdict, Mapping) else None

    # --- Boundary section ------------------------------------------------
    boundary_section = {
        "area_ha": _number(boundary.get("area_ha")),
        "centroid_lonlat": boundary.get("centroid_lonlat"),
        "bbox_lonlat": boundary.get("bbox_lonlat"),
        "reported_area_ha": _number(boundary.get("reported_area_ha")),
        "area_discrepancy_pct": _number(boundary.get("area_discrepancy_pct")),
        "small_plot_flag": boundary.get("small_plot_flag"),
    }

    # --- Key metrics -----------------------------------------------------
    post = _post_seasons(inference)
    latest = post[-1] if post else None

    trajectory_seasons = trajectory.get("seasons") or []
    trajectory_by_year: dict[Any, dict[str, Any]] = {}
    for season in trajectory_seasons:
        if isinstance(season, Mapping):
            trajectory_by_year[season.get("year")] = season

    latest_year = _as_int(latest.get("season_year")) if latest else None
    traj_latest = trajectory_by_year.get(latest_year) if latest_year is not None else None

    placebo_p95: float | None = None
    if latest_year is not None:
        placebo = inference.get("placebo") or {}
        p_seasons = placebo.get("seasons") or {}
        if isinstance(p_seasons, Mapping):
            p_stats = p_seasons.get(str(latest_year)) or {}
            if isinstance(p_stats, Mapping):
                robust = p_stats.get("robust") or {}
                if isinstance(robust, Mapping):
                    placebo_p95 = _number(robust.get("p95"))

    observed_percentile = None
    calibration = encroachment.get("calibration") or {}
    if isinstance(calibration, Mapping):
        observed_percentile = _number(calibration.get("observed_percentile_in_placebo"))

    positive_share = _number(persistence.get("positive_share")) if isinstance(persistence, Mapping) else None

    recent_positive_share: float | None = None
    recent = post[-_RECENT_SEASONS:] if post else []
    if recent:
        positives = 0
        for season in recent:
            if _number(season.get("did")) is not None and _number(season.get("did")) > 0.0:
                positives += 1
        recent_positive_share = positives / float(len(recent))

    class_area_ha = None
    enc_summary = encroachment.get("summary") or {}
    if isinstance(enc_summary, Mapping):
        totals = enc_summary.get("totals") or {}
        if isinstance(totals, Mapping):
            raw_class_area = totals.get("class_area_ha")
            if isinstance(raw_class_area, Mapping):
                class_area_ha = {
                    str(k): _number(v) for k, v in raw_class_area.items()
                }

    hansen_loss_ha = None
    persistence_map = persistence if isinstance(persistence, Mapping) else {}
    hansen = persistence_map.get("hansen") or {}
    if isinstance(hansen, Mapping):
        hansen_loss_ha = _number(hansen.get("area_ha"))

    key_metrics: dict[str, Any] = {
        "latest_season": latest_year,
        "years_since_planting": _number(latest.get("years_since_planting")) if latest else None,
        "did": _number(latest.get("did")) if latest else None,
        "ci_low": _number(latest.get("ci_low")) if latest else None,
        "ci_high": _number(latest.get("ci_high")) if latest else None,
        "placebo_p95": placebo_p95,
        "observed_percentile_in_placebo": observed_percentile,
        "positive_share": positive_share,
        "recent_positive_share": recent_positive_share,
        "n_post_seasons": len(post),
        "control_quality": control.get("quality") if isinstance(control, Mapping) else None,
        "matched_plot_fraction": _number(
            control.get("matched_plot_fraction")
        ) if isinstance(control, Mapping) else None,
        "change_area_ha_by_class": class_area_ha,
        "hansen_loss_after_planting_ha": hansen_loss_ha,
        "baseline_reliability": baseline.get("reliability") if isinstance(baseline, Mapping) else None,
    }

    # --- Seasons table ---------------------------------------------------
    seasons_out: list[dict[str, Any]] = []
    for season in post:
        year = season.get("season_year")
        traj = trajectory_by_year.get(year) if isinstance(year, (int, str)) else None
        plot_ndvi = None
        control_ndvi = None
        if isinstance(traj, Mapping):
            plot_block = traj.get("plot") or {}
            control_block = traj.get("control") or {}
            plot_ndvi = _number(plot_block.get("ndvi_mean")) if isinstance(plot_block, Mapping) else None
            control_ndvi = _number(control_block.get("ndvi_mean")) if isinstance(control_block, Mapping) else None
        rain = season.get("rain_confounded")
        if rain is None and isinstance(season.get("rain"), Mapping):
            rain = season.get("rain").get("confounded")
        seasons_out.append({
            "year": _as_int(year),
            "did": _number(season.get("did")),
            "ci_low": _number(season.get("ci_low")),
            "ci_high": _number(season.get("ci_high")),
            "plot_ndvi": plot_ndvi,
            "control_ndvi": control_ndvi,
            "rain_confounded": bool(rain) if rain is not None else None,
        })

    # --- Hashes and code -------------------------------------------------
    hashes = {
        "bundle_sha256": provenance.get("bundle_sha256"),
        "result_core_sha256": provenance.get("result_core_sha256"),
        "boundary_sha256": provenance.get("boundary_sha256"),
        "entry_sha256": provenance.get("entry_sha256"),
        "config_hash": provenance.get("config_hash"),
    }

    code = {
        "commit": provenance.get("code_commit"),
        "dirty": provenance.get("code_dirty"),
    }

    # --- Files -----------------------------------------------------------
    bundled_files: list[str] = []
    file_records = provenance.get("files") or []
    if isinstance(file_records, list):
        for record in file_records:
            if isinstance(record, Mapping) and record.get("path") is not None:
                bundled_files.append(str(record["path"]))

    # --- Warnings / limitations ------------------------------------------
    warnings: list[str] = []
    dirty_warning = provenance.get("dirty_warning")
    if dirty_warning:
        warnings.append(str(dirty_warning))
    for section in (control, inference, persistence, encroachment):
        if isinstance(section, Mapping):
            for warning in section.get("warnings") or []:
                warnings.append(str(warning))

    limitations = audit_result.get("limitations")
    if limitations is not None and not isinstance(limitations, list):
        limitations = None
    elif isinstance(limitations, list):
        limitations = [str(item) for item in limitations]

    return {
        "schema_version": SCHEMA_VERSION,
        "plot_id": plot_id,
        "name": name,
        "synthetic": synthetic,
        "injection": injection,
        "source_note": source_note,
        "verdict": verdict_section,
        "phase_mode": phase_mode,
        "boundary": boundary_section,
        "key_metrics": key_metrics,
        "seasons": seasons_out,
        "hashes": hashes,
        "code": code,
        "files": bundled_files,
        "warnings": warnings,
        "limitations": limitations,
        "generated_utc": _utc_now(),
    }


def validate_summary(summary: Any) -> list[str]:
    """Return structural problems with a summary dict (empty = valid)."""
    problems: list[str] = []

    if not isinstance(summary, Mapping):
        return ["summary is not a JSON object"]

    for key in _REQUIRED_TOP_KEYS:
        if key not in summary:
            problems.append("missing top-level key: %s" % key)

    plot_id = summary.get("plot_id")
    if plot_id is not None and not isinstance(plot_id, str):
        problems.append("plot_id must be a string")
    name = summary.get("name")
    if name is not None and not isinstance(name, str):
        problems.append("name must be a string")
    synthetic = summary.get("synthetic")
    if synthetic is not None and not isinstance(synthetic, bool):
        problems.append("synthetic must be a boolean")
    injection = summary.get("injection")
    if injection is not None and not isinstance(injection, Mapping):
        problems.append("injection must be an object or null")
    source_note = summary.get("source_note")
    if source_note is not None and not isinstance(source_note, str):
        problems.append("source_note must be a string")

    verdict = summary.get("verdict")
    if not isinstance(verdict, Mapping):
        problems.append("verdict must be an object")
    else:
        for key in _VERDICT_KEYS:
            if key not in verdict:
                problems.append("verdict missing key: %s" % key)
        state = verdict.get("state")
        if state is not None and state not in VERDICT_STATES:
            problems.append("verdict.state must be one of %s" % (VERDICT_STATES,))
        confidence = verdict.get("confidence")
        if confidence is not None:
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
                problems.append("verdict.confidence must be a number or null")
            elif confidence != confidence or confidence < 0.0 or confidence > 1.0:
                problems.append("verdict.confidence must be in [0, 1]")
        if verdict.get("confidence_label") is not None and not isinstance(verdict.get("confidence_label"), str):
            problems.append("verdict.confidence_label must be a string")
        if verdict.get("headline") is not None and not isinstance(verdict.get("headline"), str):
            problems.append("verdict.headline must be a string")
        reasons = verdict.get("reasons")
        if reasons is not None:
            if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
                problems.append("verdict.reasons must be a list of strings")
        if verdict.get("data_sufficiency") is not None and not isinstance(verdict.get("data_sufficiency"), Mapping):
            problems.append("verdict.data_sufficiency must be an object or null")
        if verdict.get("evidence_summary") is not None and not isinstance(verdict.get("evidence_summary"), Mapping):
            problems.append("verdict.evidence_summary must be an object or null")
        evidence = verdict.get("evidence")
        if evidence is not None:
            if not isinstance(evidence, list) or not all(
                isinstance(item, Mapping) for item in evidence
            ):
                problems.append("verdict.evidence must be a list of objects or null")

    phase_mode = summary.get("phase_mode")
    if phase_mode is not None and not isinstance(phase_mode, str):
        problems.append("phase_mode must be a string")

    boundary = summary.get("boundary")
    if not isinstance(boundary, Mapping):
        problems.append("boundary must be an object")
    else:
        for key in _BOUNDARY_KEYS:
            if key not in boundary:
                problems.append("boundary missing key: %s" % key)
        for key in ("area_ha", "reported_area_ha", "area_discrepancy_pct"):
            value = boundary.get(key)
            if value is not None and not isinstance(value, (int, float)):
                problems.append("boundary.%s must be a number or null" % key)
        centroid = boundary.get("centroid_lonlat")
        if centroid is not None and not (isinstance(centroid, list) and len(centroid) == 2):
            problems.append("boundary.centroid_lonlat must be [lon, lat] or null")
        bbox = boundary.get("bbox_lonlat")
        if bbox is not None and not (isinstance(bbox, list) and len(bbox) == 4):
            problems.append("boundary.bbox_lonlat must be [west, south, east, north] or null")
        small_plot = boundary.get("small_plot_flag")
        if small_plot is not None and not isinstance(small_plot, bool):
            problems.append("boundary.small_plot_flag must be a boolean")

    key_metrics = summary.get("key_metrics")
    if not isinstance(key_metrics, Mapping):
        problems.append("key_metrics must be an object")
    else:
        for key in _KEY_METRIC_KEYS:
            if key not in key_metrics:
                problems.append("key_metrics missing key: %s" % key)
        for key in ("latest_season", "years_since_planting", "did", "ci_low", "ci_high",
                    "placebo_p95", "observed_percentile_in_placebo", "positive_share",
                    "recent_positive_share", "matched_plot_fraction",
                    "hansen_loss_after_planting_ha"):
            value = key_metrics.get(key)
            if value is not None and not isinstance(value, (int, float)):
                problems.append("key_metrics.%s must be a number or null" % key)
        if key_metrics.get("n_post_seasons") is not None and not isinstance(key_metrics.get("n_post_seasons"), int):
            problems.append("key_metrics.n_post_seasons must be an integer or null")
        if key_metrics.get("control_quality") is not None and not isinstance(key_metrics.get("control_quality"), str):
            problems.append("key_metrics.control_quality must be a string or null")
        class_area = key_metrics.get("change_area_ha_by_class")
        if class_area is not None and not isinstance(class_area, Mapping):
            problems.append("key_metrics.change_area_ha_by_class must be an object or null")
        if key_metrics.get("baseline_reliability") is not None and not isinstance(key_metrics.get("baseline_reliability"), str):
            problems.append("key_metrics.baseline_reliability must be a string or null")

    seasons = summary.get("seasons")
    if not isinstance(seasons, list):
        problems.append("seasons must be a list")
    else:
        for index, season in enumerate(seasons):
            if not isinstance(season, Mapping):
                problems.append("seasons[%d] must be an object" % index)
                continue
            for key in _SEASON_KEYS:
                if key not in season:
                    problems.append("seasons[%d] missing key: %s" % (index, key))
            if season.get("rain_confounded") is not None and not isinstance(season.get("rain_confounded"), bool):
                problems.append("seasons[%d].rain_confounded must be a boolean" % index)

    hashes = summary.get("hashes")
    if not isinstance(hashes, Mapping):
        problems.append("hashes must be an object")
    else:
        for key in _HASH_KEYS:
            if key not in hashes:
                problems.append("hashes missing key: %s" % key)
        for key in _HASH_KEYS:
            value = hashes.get(key)
            if value is not None and not _is_sha256(value):
                problems.append("hashes.%s must be 64 hex chars or null" % key)

    code = summary.get("code")
    if not isinstance(code, Mapping):
        problems.append("code must be an object")
    else:
        if code.get("commit") is not None and not isinstance(code.get("commit"), str):
            problems.append("code.commit must be a string")
        dirty = code.get("dirty")
        if dirty is not None and not isinstance(dirty, bool):
            problems.append("code.dirty must be a boolean")

    files = summary.get("files")
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        problems.append("files must be a list of strings")

    warnings_list = summary.get("warnings")
    if not isinstance(warnings_list, list) or not all(isinstance(w, str) for w in warnings_list):
        problems.append("warnings must be a list of strings")

    limitations = summary.get("limitations")
    if limitations is not None and not isinstance(limitations, list):
        problems.append("limitations must be a list of strings or null")

    generated_utc = summary.get("generated_utc")
    if generated_utc is not None and not isinstance(generated_utc, str):
        problems.append("generated_utc must be a string")

    return problems


def _is_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    return all(c in "0123456789abcdef" for c in value)


__all__ = [
    "SCHEMA_VERSION",
    "build_summary",
    "validate_summary",
]
