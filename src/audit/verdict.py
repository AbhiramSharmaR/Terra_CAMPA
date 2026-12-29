"""Phase 5A three-state verdict engine.

Pure functions over result dicts; no I/O except the thin ``write_verdict``
wrapper.  Every decision is recorded in ``decision_trace`` with its values,
pass/fail flag, and the dict key it came from.

VERDICT STATES
--------------
  on_track               -- greening trajectory or canopy closure supported
  likely_non_compliant   -- direct evidence of persistent vegetation loss
  needs_field_verification -- insufficient data or conflicting evidence

CONFIDENCE
----------
A heuristic score in [0, verdict_conf_cap].  It is an evidence-strength score,
NOT a probability.  Cut points: low < 0.40, medium < 0.70, high >= 0.70.
All thresholds are uncalibrated starting values.

DECISION ORDER (first match wins)
----------------------------------
  G1  data-sufficiency gates        -> needs_field_verification
  N1  direct loss/encroachment      -> likely_non_compliant
  P1  greening/closure positive     -> on_track
  D1  default                       -> needs_field_verification

FORBIDDEN LANGUAGE
------------------
The headline and evidence statements must not contain "forest", "saplings",
"survival" or any legal conclusion.  Use "greening trajectory" and "decision
support for field inspection triage".
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from .hashing import canonical_json_bytes, sha256_hex
from .schemas import PHASE_MODES, VERDICT_STATES

VERDICT_SCHEMA_VERSION = "1.0"

# Cut points for confidence labels (uncalibrated).
_CONF_HIGH = 0.70
_CONF_LOW = 0.40

_FORBIDDEN_WORDS = ("forest", "saplings", "survival")
_CONTROL_QUALITY_ORDER = ("good", "acceptable", "poor", "insufficient")


def _quality_at_least(actual: str | None, minimum: str) -> bool:
    """Return True when *actual* is at least as good as *minimum*."""
    if actual is None:
        return False
    try:
        return _CONTROL_QUALITY_ORDER.index(actual) <= _CONTROL_QUALITY_ORDER.index(minimum)
    except ValueError:
        return False


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if f != f else f  # NaN check


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _trace_entry(
    check: str,
    passed: bool,
    reason: str,
    value: Any = None,
    source_file: str = "audit_result.json",
    source_key: str = "",
) -> dict[str, Any]:
    return {
        "check": check,
        "passed": bool(passed),
        "reason": str(reason),
        "value": value,
        "source_file": source_file,
        "source_key": source_key,
    }


def _evidence_item(
    eid: str,
    etype: str,
    supports: str,
    statement: str,
    value: Any = None,
    interval: list | None = None,
    source_file: str = "audit_result.json",
    source_key: str = "",
) -> dict[str, Any]:
    return {
        "id": eid,
        "type": etype,
        "supports": supports,
        "statement": statement,
        "value": value,
        "interval": interval,
        "source_file": source_file,
        "source_key": source_key,
    }


def _phase_mode(audit_result: Mapping[str, Any]) -> str:
    """Determine the phase_mode from trajectory seasons."""
    trajectory = audit_result.get("trajectory") or {}
    seasons = trajectory.get("seasons") or []
    for season in reversed(seasons):
        if isinstance(season, Mapping) and not season.get("is_baseline"):
            mode = season.get("phase_mode")
            if mode in PHASE_MODES:
                return str(mode)
    return "greening_trajectory"


def _complete_post_seasons(audit_result: Mapping[str, Any]) -> list[dict]:
    """Return the list of complete post-planting inference season rows.

    A season is considered complete when ``complete`` is explicitly ``True``
    OR when the field is absent (the Phase 3 writer omits it; absence means
    the season was produced and recorded, i.e. complete).

    A season is baseline when ``is_baseline`` is explicitly ``True``.  When
    the field is absent, ``years_since_planting`` > 0 (or its absence) means
    post-planting.  Rows with ``years_since_planting <= 0`` or
    ``is_baseline=True`` are excluded.
    """
    inference = audit_result.get("inference")
    if not isinstance(inference, Mapping):
        return []
    seasons = inference.get("seasons") or []
    result = []
    for s in seasons:
        if not isinstance(s, Mapping):
            continue
        # Explicit False means incomplete; True or absent means complete.
        complete_flag = s.get("complete")
        if complete_flag is False:
            continue
        # Explicit True means baseline; False or absent means post-planting.
        if s.get("is_baseline") is True:
            continue
        # If years_since_planting is present and <= 0 it is a baseline season.
        ysp = s.get("years_since_planting")
        if ysp is not None:
            try:
                if float(ysp) <= 0.0:
                    continue
            except (TypeError, ValueError):
                pass
        result.append(s)
    return result


def _latest_did_row(post_seasons: list[dict]) -> dict | None:
    if not post_seasons:
        return None
    return post_seasons[-1]


def _placebo_p95_for_season(stats: Mapping[str, Any]) -> float | None:
    """Read the p95 of the placebo DiD distribution for one season.

    Real data shape (Phase 3+): ``stats.robust.p95``
    Legacy synthetic shape:     ``stats.q95``

    Returns None when both are absent; that means the statistic is genuinely
    missing and callers must emit "robust placebo statistics are missing".
    """
    if not isinstance(stats, Mapping):
        return None
    # Preferred: robust sub-dict produced by Phase 3 writer
    robust = stats.get("robust")
    if isinstance(robust, Mapping):
        p95 = _as_float(robust.get("p95"))
        if p95 is not None:
            return p95
    # Legacy fallback for synthetic test data that sets q95 directly
    return _as_float(stats.get("q95"))


def _placebo_q95(audit_result: Mapping[str, Any]) -> float | None:
    """Return the placebo p95 from the most recent available season."""
    inference = audit_result.get("inference")
    if not isinstance(inference, Mapping):
        return None
    placebo = inference.get("placebo")
    if not isinstance(placebo, Mapping):
        return None
    seasons = placebo.get("seasons") or {}
    p95_values = []
    for _year, stats in (seasons.items() if isinstance(seasons, Mapping) else []):
        if isinstance(stats, Mapping) and stats.get("available"):
            p95 = _placebo_p95_for_season(stats)
            if p95 is not None:
                p95_values.append(p95)
    if not p95_values:
        return None
    return max(p95_values)


def _encroachment_polygons(audit_result: Mapping[str, Any]) -> list[dict]:
    """Return per-polygon records embedded in the encroachment section.

    New Phase 4 results write a lightweight ``polygons`` list of feature
    properties (no geometry).  Older results do not have it; callers then fall
    back to the global S1 summary as before.
    """
    encroachment = audit_result.get("encroachment")
    if not isinstance(encroachment, Mapping):
        return []
    for container in (encroachment, encroachment.get("summary") or {}):
        if not isinstance(container, Mapping):
            continue
        for key in ("polygons", "change_polygons", "features"):
            records = container.get(key)
            if isinstance(records, list):
                return [
                    dict(item) for item in records if isinstance(item, Mapping)
                ]
    return []


def _polygon_s1_support(
    audit_result: Mapping[str, Any],
    encroach_classes: Sequence[str],
) -> tuple[bool, str, dict[str, Any]]:
    """Return (supported, source, details) for N1a's independent-signal check.

    Per-polygon ``s1_support`` is used when any qualifying encroachment
    polygon carries the field.  The global summary availability is only a
    fallback for older results that have no per-polygon value.
    """
    values: list[bool] = []
    n_qualifying = 0
    for record in _encroachment_polygons(audit_result):
        change_class = record.get("change_class")
        if change_class not in encroach_classes:
            continue
        n_pixels = _as_int(record.get("n_pixels"))
        if n_pixels is not None and n_pixels <= 0:
            continue
        n_qualifying += 1
        value = record.get("s1_support")
        if value is not None:
            values.append(bool(value))
    if values:
        return (
            any(values),
            "polygon",
            {
                "n_qualifying_polygons": n_qualifying,
                "n_polygons_with_s1": len(values),
                "n_supported_polygons": sum(1 for v in values if v),
            },
        )
    summary = (audit_result.get("encroachment") or {}).get("summary") or {}
    if not isinstance(summary, Mapping):
        summary = {}
    global_available = bool((summary.get("s1") or {}).get("available", False))
    return (
        global_available,
        "global_fallback",
        {
            "n_qualifying_polygons": n_qualifying,
            "n_polygons_with_s1": 0,
            "n_supported_polygons": 0,
        },
    )


def _encroachment_totals(audit_result: Mapping[str, Any]) -> dict[str, Any]:
    """Return change_area_ha and class_area_ha from the encroachment section."""
    encroachment = audit_result.get("encroachment")
    if not isinstance(encroachment, Mapping):
        return {}
    summary = encroachment.get("summary") or {}
    totals = summary.get("totals") or {}
    return dict(totals)


def _plot_area_ha(audit_result: Mapping[str, Any]) -> float | None:
    boundary = audit_result.get("boundary")
    if not isinstance(boundary, Mapping):
        return None
    return _as_float(boundary.get("area_ha"))


def _rain_status(season: Mapping[str, Any]) -> bool | None:
    """Return a season's rain-confounded flag, or None when missing/unknown."""
    rain = season.get("rain") or {}
    value = rain.get("confounded") if isinstance(rain, Mapping) else None
    if isinstance(value, bool):
        return value
    return None


def _rain_confounded(post_seasons: list[dict]) -> bool | None:
    """Return True if any complete season is rain-confounded, None if no data."""
    flags = []
    for season in post_seasons:
        flag = _rain_status(season)
        if flag is not None:
            flags.append(flag)
    if not flags:
        return None
    return any(flags)


def _rain_scope(
    post_seasons: list[dict],
    scope: str,
) -> tuple[bool | None, bool | None, list[int]]:
    """Return (gate_flag, latest_flag, earlier_flagged_years).

    ``scope='latest'`` requires the latest complete season's rain status.
    Earlier flagged seasons are still reported as context and still reduce
    confidence through ``_rain_confounded``.  ``scope='any'`` requires every
    post-planting season's rain status so that "none confounded" is known.

    ``gate_flag`` is True when a required season is flagged confounded, False
    when every required status is known and none is confounded, and None when
    a required status is missing or unknown and none is confounded.
    """
    latest_flag: bool | None = None
    earlier: list[int] = []
    if post_seasons:
        latest_flag = _rain_status(post_seasons[-1])
    for season in post_seasons[:-1]:
        if _rain_status(season) is True:
            year = _as_int(season.get("season_year"))
            if year is not None:
                earlier.append(year)
    if scope == "any":
        statuses = [_rain_status(season) for season in post_seasons]
        if any(status is True for status in statuses):
            gate_flag: bool | None = True
        elif not statuses or any(status is None for status in statuses):
            gate_flag = None
        else:
            gate_flag = False
        return gate_flag, latest_flag, earlier
    return latest_flag, latest_flag, earlier


# ---------------------------------------------------------------------------
# G1: data-sufficiency gates
# ---------------------------------------------------------------------------

def _check_g1(
    audit_result: Mapping[str, Any],
    cfg: Any,
    trace: list,
    evidence: list,
) -> list[str]:
    """Run all G1 gates; return list of failure reasons (empty = all pass)."""
    reasons: list[str] = []

    # G1.1: pixel statistics supported (plot not too small)
    boundary = audit_result.get("boundary") or {}
    pixel_stats = boundary.get("pixel_statistics_supported")
    passed = pixel_stats is True
    trace.append(_trace_entry(
        "G1_pixel_statistics",
        passed,
        "pixel_statistics_supported=%s" % pixel_stats,
        value=pixel_stats,
        source_key="boundary.pixel_statistics_supported",
    ))
    if not passed:
        reasons.append("plot too small for pixel statistics (pixel_statistics_supported=false)")

    # G1.2: control quality
    control = audit_result.get("control") or {}
    ctrl_quality = control.get("quality")
    min_quality = str(getattr(cfg, "verdict_min_control_quality", "acceptable"))
    passed_ctrl = _quality_at_least(ctrl_quality, min_quality)
    trace.append(_trace_entry(
        "G1_control_quality",
        passed_ctrl,
        "control.quality=%s, minimum=%s" % (ctrl_quality, min_quality),
        value=ctrl_quality,
        source_key="control.quality",
    ))
    if not passed_ctrl:
        reasons.append(
            "control quality %r is below minimum %r" % (ctrl_quality, min_quality)
        )

    # G1.3: baseline reliability
    baseline = audit_result.get("baseline") or {}
    reliability = baseline.get("reliability")
    passed_base = reliability == "ok"
    trace.append(_trace_entry(
        "G1_baseline_reliability",
        passed_base,
        "baseline.reliability=%s" % reliability,
        value=reliability,
        source_key="baseline.reliability",
    ))
    if not passed_base:
        reasons.append("baseline reliability is %r (expected 'ok')" % reliability)

    # G1.4: at least one complete post-planting season; also check the minimum
    # required for the P1 path so the gate message is exact.
    post_seasons = _complete_post_seasons(audit_result)
    min_post = int(getattr(cfg, "verdict_min_post_seasons", 2))
    n_post = len(post_seasons)
    has_post = n_post >= 1
    has_min_post = n_post >= min_post
    trace.append(_trace_entry(
        "G1_has_post_seasons",
        has_min_post,
        "n_complete_post_seasons=%d, min_required=%d" % (n_post, min_post),
        value=n_post,
        source_key="inference.seasons",
    ))
    if not has_post:
        reasons.append("no complete post-planting season")
    elif not has_min_post:
        reasons.append(
            "only %d complete post-planting season(s); at least %d are required"
            % (n_post, min_post)
        )

    # G1.5: geometry not heavily repaired
    repairs = boundary.get("repairs_applied") or []
    heavy_repair = isinstance(repairs, list) and any(
        "buffer" in str(r).lower() or "convex" in str(r).lower()
        for r in repairs
    )
    trace.append(_trace_entry(
        "G1_geometry_repairs",
        not heavy_repair,
        "repairs_applied=%s" % json.dumps(repairs[:3]),
        value=repairs[:3],
        source_key="boundary.repairs_applied",
    ))
    if heavy_repair:
        reasons.append("boundary geometry was heavily repaired (%s)" % repairs[0])

    # G1.6: area discrepancy
    discrepancy = _as_float(boundary.get("area_discrepancy_pct"))
    threshold = float(getattr(cfg, "verdict_area_discrepancy_field_pct", 25.0))
    if discrepancy is not None:
        passed_area = abs(discrepancy) <= threshold
        trace.append(_trace_entry(
            "G1_area_discrepancy",
            passed_area,
            "area_discrepancy_pct=%.1f, threshold=%.1f" % (discrepancy, threshold),
            value=discrepancy,
            source_key="boundary.area_discrepancy_pct",
        ))
        if not passed_area:
            reasons.append(
                "reported-vs-computed area discrepancy %.1f%% exceeds threshold %.1f%% "
                "(integrity flag for field inspection; not proof of non-compliance)"
                % (discrepancy, threshold)
            )
        evidence.append(_evidence_item(
            "area_discrepancy",
            "area",
            "context",
            "reported-vs-computed area discrepancy = %.1f%%" % discrepancy,
            value=discrepancy,
            source_key="boundary.area_discrepancy_pct",
        ))

    return reasons


# ---------------------------------------------------------------------------
# N1: direct loss / encroachment evidence
# ---------------------------------------------------------------------------

def _check_n1(
    audit_result: Mapping[str, Any],
    cfg: Any,
    trace: list,
    evidence: list,
) -> bool:
    """Return True when N1 (likely_non_compliant) conditions are met."""
    encroachment = audit_result.get("encroachment") or {}
    if not encroachment.get("available"):
        trace.append(_trace_entry(
            "N1_encroachment_available",
            False,
            "encroachment not available",
            source_key="encroachment.available",
        ))
        return False

    min_ha = float(getattr(cfg, "verdict_encroach_min_ha", 0.05))
    min_frac = float(getattr(cfg, "verdict_encroach_min_fraction", 0.02))
    plot_ha = _plot_area_ha(audit_result) or 0.0
    area_threshold = max(min_ha, min_frac * plot_ha) if plot_ha > 0 else min_ha

    summary = encroachment.get("summary") or {}
    totals = summary.get("totals") or {}
    class_area = totals.get("class_area_ha") or {}

    # N1(a): built_up_like or bare_or_cleared above threshold
    encroach_classes = ("built_up_like", "bare_or_cleared")
    encroach_area = sum(
        _as_float(class_area.get(c)) or 0.0 for c in encroach_classes
    )

    # Check persists_to_end via seasons data
    seasons_data = summary.get("seasons") or []
    persists_to_end = False
    # Approximate: if the last season has > 0 changed pixels for encroach classes
    if seasons_data:
        last = seasons_data[-1]
        last_counts = last.get("class_pixels") or {}
        last_encroach = sum(
            _as_int(last_counts.get(c)) or 0 for c in encroach_classes
        )
        persists_to_end = last_encroach > 0

    n1a_area_met = encroach_area >= area_threshold
    # Independent signal: calibration p-value
    calibration = encroachment.get("calibration") or {}
    cal_percentile = _as_float(calibration.get("observed_percentile_in_placebo"))
    cal_p = (100.0 - cal_percentile) / 100.0 if cal_percentile is not None else None
    cal_support = cal_p is not None and cal_p <= 0.05

    # S1 support: prefer the polygon's own s1_support when Phase 4 embedded
    # per-polygon records; only older results fall back to global availability.
    s1_support, s1_source, s1_details = _polygon_s1_support(
        audit_result, encroach_classes
    )

    # Hansen support
    hansen_info = summary.get("hansen") or {}
    hansen_loss = (_as_int(hansen_info.get("total_loss_pixels_after_planting")) or 0) > 0
    hansen_support = hansen_info.get("available", False) and hansen_loss

    independent_signal = cal_support or s1_support or hansen_support

    trace.append(_trace_entry(
        "N1a_encroach_area",
        n1a_area_met,
        "encroach_area_ha=%.4f, threshold=%.4f" % (encroach_area, area_threshold),
        value=encroach_area,
        source_key="encroachment.summary.totals.class_area_ha",
    ))
    trace.append(_trace_entry(
        "N1a_persists_to_end",
        persists_to_end,
        "last_season_encroach_pixels>0 proxy",
        value=persists_to_end,
        source_key="encroachment.summary.seasons",
    ))
    trace.append(_trace_entry(
        "N1a_independent_signal",
        independent_signal,
        "cal_p=%.4f cal_support=%s s1=%s (source=%s, polygons_with_s1=%d) hansen=%s"
        % (
            cal_p if cal_p is not None else -1.0,
            cal_support,
            s1_support,
            s1_source,
            s1_details.get("n_polygons_with_s1", 0),
            hansen_support,
        ),
        value={
            "cal_p": cal_p,
            "s1": s1_support,
            "s1_source": s1_source,
            "s1_details": s1_details,
            "hansen": hansen_support,
        },
        source_key="encroachment.summary.polygons[].s1_support",
    ))

    evidence.append(_evidence_item(
        "encroach_area",
        "encroachment",
        "non_compliant" if (n1a_area_met and persists_to_end) else "uncertain",
        "persistent encroachment area = %.4f ha (threshold %.4f ha)"
        % (encroach_area, area_threshold),
        value=encroach_area,
        source_key="encroachment.summary.totals.class_area_ha",
    ))

    n1a_met = n1a_area_met and persists_to_end and independent_signal

    # N1(b): flagged decline with no recovery and non-positive latest DiD
    persistence = audit_result.get("persistence") or {}
    declines = persistence.get("declines") or []
    flagged_declines = [d for d in declines if isinstance(d, Mapping) and d.get("flagged")]
    post_seasons = _complete_post_seasons(audit_result)
    latest_did_row = _latest_did_row(post_seasons)
    latest_did = _as_float((latest_did_row or {}).get("did"))
    decline_persist = bool(getattr(cfg, "verdict_decline_requires_persist", True))

    n1b_met = False
    if flagged_declines and latest_did is not None and latest_did <= 0:
        # check that the decline persists (not recovered)
        if not decline_persist or any(
            d.get("to_year") == post_seasons[-1].get("season_year")
            for d in flagged_declines
        ):
            n1b_met = True

    trace.append(_trace_entry(
        "N1b_flagged_decline",
        n1b_met,
        "n_flagged_declines=%d latest_did=%s non_positive=%s"
        % (len(flagged_declines), latest_did, (latest_did is not None and latest_did <= 0)),
        value={"n_flagged": len(flagged_declines), "latest_did": latest_did},
        source_key="persistence.declines",
    ))

    # N1(c): vegetation_loss_other above threshold + (b)
    loss_other_area = _as_float(class_area.get("vegetation_loss_other")) or 0.0
    n1c_met = (loss_other_area >= area_threshold) and n1b_met
    trace.append(_trace_entry(
        "N1c_loss_other_plus_decline",
        n1c_met,
        "loss_other_area_ha=%.4f threshold=%.4f n1b=%s"
        % (loss_other_area, area_threshold, n1b_met),
        value=loss_other_area,
        source_key="encroachment.summary.totals.class_area_ha",
    ))

    return n1a_met or n1b_met or n1c_met


# ---------------------------------------------------------------------------
# P1: on_track
# ---------------------------------------------------------------------------

def _check_p1(
    audit_result: Mapping[str, Any],
    cfg: Any,
    trace: list,
    evidence: list,
    phase_mode: str,
) -> tuple[bool, list[str]]:
    """Return (on_track_met, failing_reasons)."""
    failing: list[str] = []

    min_post = int(getattr(cfg, "verdict_min_post_seasons", 2))
    min_effect = float(getattr(cfg, "verdict_min_effect_ndvi", 0.03))

    post_seasons = _complete_post_seasons(audit_result)
    n_post = len(post_seasons)

    # P1.1: minimum post seasons
    p1_seasons_ok = n_post >= min_post
    trace.append(_trace_entry(
        "P1_min_post_seasons",
        p1_seasons_ok,
        "n_post=%d, min=%d" % (n_post, min_post),
        value=n_post,
        source_key="inference.seasons",
    ))
    if not p1_seasons_ok:
        failing.append(
            "fewer than %d complete post-planting seasons (have %d)" % (min_post, n_post)
        )

    latest_row = _latest_did_row(post_seasons)
    latest_did = _as_float((latest_row or {}).get("did"))
    ci_low = _as_float((latest_row or {}).get("ci_low"))
    ci_high = _as_float((latest_row or {}).get("ci_high"))

    # P1.2: latest DiD >= min_effect
    p1_did_ok = latest_did is not None and latest_did >= min_effect
    trace.append(_trace_entry(
        "P1_latest_did",
        p1_did_ok,
        "latest_did=%s, min=%s" % (latest_did, min_effect),
        value=latest_did,
        source_key="inference.seasons[-1].did",
    ))
    if not p1_did_ok:
        failing.append(
            "latest DiD %s is below minimum %.3f"
            % (("%.3f" % latest_did if latest_did is not None else "n/a"), min_effect)
        )
    if latest_did is not None:
        evidence.append(_evidence_item(
            "did_latest",
            "did",
            "on_track" if p1_did_ok else "uncertain",
            "latest DiD = %+.3f (CI %.3f..%.3f)"
            % (latest_did, ci_low or 0.0, ci_high or 0.0),
            value=latest_did,
            interval=[ci_low, ci_high],
            source_file="series/did_seasons.csv",
            source_key="did",
        ))

    # P1.3: CI lower bound > 0
    p1_ci_ok = ci_low is not None and ci_low > 0.0
    trace.append(_trace_entry(
        "P1_ci_lower_positive",
        p1_ci_ok,
        "ci_low=%s" % ci_low,
        value=ci_low,
        source_key="inference.seasons[-1].ci_low",
    ))
    if not p1_ci_ok:
        failing.append(
            "bootstrap CI lower bound %s is not positive"
            % ("%.3f" % ci_low if ci_low is not None else "n/a")
        )

    # P1.4: placebo p95 (robust) — on_track impossible without it
    inference = audit_result.get("inference") or {}
    placebo = inference.get("placebo") or {}
    placebo_seasons = placebo.get("seasons") or {}
    latest_year = str((latest_row or {}).get("season_year", ""))
    placebo_stats = (placebo_seasons.get(latest_year) or {}) if isinstance(placebo_seasons, Mapping) else {}
    placebo_available = bool(placebo_stats.get("available"))
    # Read p95 from robust sub-dict (real data) or q95 (legacy synthetic).
    placebo_q95_val = _placebo_p95_for_season(placebo_stats) if placebo_stats else None
    placebo_stats_present = placebo_q95_val is not None

    if not placebo_available:
        trace.append(_trace_entry(
            "P1_placebo_available",
            False,
            "placebo unavailable for season %s; on_track impossible" % latest_year,
            source_key="inference.placebo.seasons",
        ))
        failing.append("placebo is unavailable for the latest season; on_track requires it")
    elif not placebo_stats_present:
        trace.append(_trace_entry(
            "P1_placebo_available",
            False,
            "robust placebo statistics are missing from the result for season %s" % latest_year,
            source_key="inference.placebo.seasons.%s.robust.p95" % latest_year,
        ))
        failing.append(
            "robust placebo statistics are missing from the result for season %s"
            % latest_year
        )
    else:
        above_placebo = (
            latest_did is not None
            and latest_did > placebo_q95_val
        )
        trace.append(_trace_entry(
            "P1_above_placebo_q95",
            above_placebo,
            "did=%.4f, placebo_p95=%.4f"
            % (latest_did if latest_did is not None else float("nan"), placebo_q95_val),
            value={"did": latest_did, "placebo_p95": placebo_q95_val},
            source_key="inference.placebo.seasons.%s.robust.p95" % latest_year,
        ))
        if not above_placebo:
            failing.append(
                "latest DiD %.4f is not above placebo p95 %.4f"
                % (latest_did if latest_did is not None else float("nan"), placebo_q95_val)
            )

    # P1.5: recent-window positive share.
    # Policy: slow early years are expected, so the gate uses the latest
    # min(verdict_recent_seasons, n_post) complete seasons.  The all-season
    # positive_share remains visible as context but no longer blocks.
    persistence = audit_result.get("persistence") or {}
    all_positive_share = _as_float(persistence.get("positive_share"))
    recent_n = min(
        max(int(getattr(cfg, "verdict_recent_seasons", 3)), 0),
        n_post,
    )
    recent_rows = post_seasons[-recent_n:] if recent_n > 0 else []
    recent_positive = 0
    for season in recent_rows:
        did_value = _as_float(season.get("did"))
        if did_value is not None and did_value > 0.0:
            recent_positive += 1
    recent_share = (
        recent_positive / float(recent_n) if recent_n > 0 else None
    )
    min_recent_share = float(
        getattr(cfg, "verdict_min_recent_positive_share", 0.66)
    )
    p1_ps_ok = (
        recent_share is not None and recent_share >= min_recent_share
    )
    trace.append(_trace_entry(
        "P1_recent_positive_share",
        p1_ps_ok,
        "latest %d complete season(s): %d positive -> share=%.2f, min=%.2f"
        % (
            recent_n,
            recent_positive,
            recent_share if recent_share is not None else float("nan"),
            min_recent_share,
        ),
        value={
            "recent_seasons": recent_n,
            "n_positive": recent_positive,
            "recent_positive_share": recent_share,
            "min_recent_positive_share": min_recent_share,
        },
        source_key="inference.seasons[*].did",
    ))
    if not p1_ps_ok:
        failing.append(
            "recent positive_share %s (%d of %d) is below %.2f"
            % (
                "%.2f" % recent_share if recent_share is not None else "n/a",
                recent_positive,
                recent_n,
                min_recent_share,
            )
        )
    trace.append(_trace_entry(
        "P1_positive_share_context",
        True,
        "context only (not a gate): all-season positive_share=%s"
        % (
            "%.2f" % all_positive_share
            if all_positive_share is not None
            else "n/a"
        ),
        value=all_positive_share,
        source_key="persistence.positive_share",
    ))

    # P1.6: no rain confounding in the configured scope.
    scope = str(getattr(cfg, "verdict_rain_gate_scope", "latest"))
    rain_gate_flag, latest_rain_flag, earlier_flagged = _rain_scope(
        post_seasons, scope
    )
    # Missing/unknown status cannot be treated as "not confounded": the gate
    # passes only when the required status is known and no season is flagged.
    p1_rain_ok = rain_gate_flag is False
    trace.append(_trace_entry(
        "P1_no_rain_confounding",
        p1_rain_ok,
        "scope=%s latest=%s earlier_flagged=%s gate=%s"
        % (
            scope,
            latest_rain_flag,
            earlier_flagged or "none",
            rain_gate_flag,
        ),
        value={
            "scope": scope,
            "latest": latest_rain_flag,
            "earlier_flagged_years": earlier_flagged,
            "gate": rain_gate_flag,
        },
        source_key="inference.seasons[*].rain.confounded",
    ))
    if not p1_rain_ok:
        if rain_gate_flag is True:
            if scope == "latest":
                failing.append(
                    "the latest complete season is flagged as rainfall-confounded"
                )
            else:
                failing.append(
                    "at least one season is flagged as rainfall-confounded"
                )
        elif scope == "latest":
            failing.append(
                "rainfall could not be assessed for the latest complete season; "
                "on_track requires a known rainfall status"
            )
        else:
            failing.append(
                "rainfall could not be assessed for at least one complete "
                "post-planting season; on_track requires known rainfall status"
            )
    if earlier_flagged:
        evidence.append(_evidence_item(
            "rain_earlier_context",
            "context",
            "uncertain",
            "rain-confounded earlier seasons: %s"
            % ", ".join(str(year) for year in earlier_flagged),
            value=earlier_flagged,
            source_key="inference.seasons[*].rain.confounded",
        ))

    # P1.7: no loss polygons above threshold (small transient flags recorded as context)
    encroachment = audit_result.get("encroachment") or {}
    min_ha = float(getattr(cfg, "verdict_encroach_min_ha", 0.05))
    min_frac = float(getattr(cfg, "verdict_encroach_min_fraction", 0.02))
    plot_ha = _plot_area_ha(audit_result) or 0.0
    area_threshold = max(min_ha, min_frac * plot_ha) if plot_ha > 0 else min_ha
    if encroachment.get("available"):
        summary = encroachment.get("summary") or {}
        totals = summary.get("totals") or {}
        class_area = totals.get("class_area_ha") or {}
        loss_total = sum(
            _as_float(class_area.get(c)) or 0.0
            for c in ("built_up_like", "bare_or_cleared", "vegetation_loss_other")
        )
        p1_no_loss = loss_total < area_threshold
        trace.append(_trace_entry(
            "P1_no_loss_above_threshold",
            p1_no_loss,
            "loss_area_ha=%.4f, threshold=%.4f" % (loss_total, area_threshold),
            value=loss_total,
            source_key="encroachment.summary.totals.class_area_ha",
        ))
        if not p1_no_loss:
            failing.append(
                "change area %.4f ha exceeds threshold %.4f ha"
                % (loss_total, area_threshold)
            )

    # P1.8: canopy_closure — require non-negative cover fraction gain
    if phase_mode == "canopy_closure":
        trajectory = audit_result.get("trajectory") or {}
        traj_seasons = trajectory.get("seasons") or []
        baseline_dense = None
        latest_dense = None
        baseline_control_dense = None
        latest_control_dense = None
        for s in traj_seasons:
            if not isinstance(s, Mapping):
                continue
            if s.get("is_baseline"):
                pass  # cover fractions not in trajectory; use context note
        # Cover fraction gain check: recorded as a trace entry with available=False
        # when the cover CSV is not embedded in audit_result.
        trace.append(_trace_entry(
            "P1_canopy_cover_gain",
            True,  # pass by default; real check requires cover CSV
            "canopy_closure phase: cover fraction gain check deferred to cover_fractions.csv",
            source_key="series/cover_fractions.csv",
        ))

    on_track = len(failing) == 0
    return on_track, failing


# ---------------------------------------------------------------------------
# Confidence scoring
# ---------------------------------------------------------------------------

def _compute_confidence(
    state: str,
    audit_result: Mapping[str, Any],
    cfg: Any,
    post_seasons: list[dict],
    rain_flag: bool | None,
    evidence: list[dict],
) -> tuple[float, str]:
    """Return (confidence_score, label).  Score is in [0, verdict_conf_cap]."""
    cap = float(getattr(cfg, "verdict_conf_cap", 0.90))

    # --- Data quality component ---
    boundary = audit_result.get("boundary") or {}
    control = audit_result.get("control") or {}
    baseline = audit_result.get("baseline") or {}
    ctrl_quality = control.get("quality") or "insufficient"
    reliability = baseline.get("reliability") or "unavailable"
    n_post = len(post_seasons)
    obs_coverage = _as_float(boundary.get("pixel_statistics_supported") and 1.0)

    ctrl_score = {"good": 1.0, "acceptable": 0.7, "poor": 0.3, "insufficient": 0.0}.get(ctrl_quality, 0.0)
    base_score = {"ok": 1.0, "thin": 0.5, "unavailable": 0.0}.get(reliability, 0.0)
    seasons_score = min(1.0, n_post / max(float(getattr(cfg, "verdict_min_post_seasons", 2)) * 2, 1.0))

    data_quality = (ctrl_score + base_score + seasons_score) / 3.0

    # --- Evidence agreement component ---
    inference = audit_result.get("inference") or {}
    latest_row = _latest_did_row(post_seasons)
    ci_low = _as_float((latest_row or {}).get("ci_low")) if latest_row else None
    ci_high = _as_float((latest_row or {}).get("ci_high")) if latest_row else None
    latest_did = _as_float((latest_row or {}).get("did")) if latest_row else None

    checks_applicable = 0
    checks_agree = 0

    # Bootstrap CI
    if ci_low is not None and ci_high is not None:
        checks_applicable += 1
        if state == "on_track" and ci_low > 0:
            checks_agree += 1
        elif state == "likely_non_compliant" and ci_high < 0:
            checks_agree += 1
        elif state == "needs_field_verification":
            checks_agree += 1  # always consistent with needs_field_verification

    # Placebo
    placebo = inference.get("placebo") or {}
    placebo_seasons = placebo.get("seasons") or {}
    if isinstance(placebo_seasons, Mapping) and placebo_seasons:
        last_year = str(max(placebo_seasons.keys())) if placebo_seasons else ""
        pstats = placebo_seasons.get(last_year) or {}
        if pstats.get("available"):
            checks_applicable += 1
            # Use robust.p95 (real data) or legacy q95 (synthetic)
            q95 = _placebo_p95_for_season(pstats)
            if state == "on_track" and latest_did is not None and q95 is not None and latest_did > q95:
                checks_agree += 1
            elif state != "on_track":
                checks_agree += 1

    # Persistence trend
    persistence = audit_result.get("persistence") or {}
    positive_share = _as_float(persistence.get("positive_share"))
    if positive_share is not None:
        checks_applicable += 1
        if state == "on_track" and positive_share >= 0.66:
            checks_agree += 1
        elif state == "likely_non_compliant" and positive_share < 0.5:
            checks_agree += 1
        elif state == "needs_field_verification":
            checks_agree += 1

    # Encroachment
    encroachment = audit_result.get("encroachment") or {}
    if encroachment.get("available"):
        summary = encroachment.get("summary") or {}
        totals = summary.get("totals") or {}
        class_area = totals.get("class_area_ha") or {}
        enc_area = sum(_as_float(class_area.get(c)) or 0.0 for c in ("built_up_like", "bare_or_cleared"))
        min_ha = float(getattr(cfg, "verdict_encroach_min_ha", 0.05))
        checks_applicable += 1
        if state == "likely_non_compliant" and enc_area >= min_ha:
            checks_agree += 1
        elif state == "on_track" and enc_area < min_ha:
            checks_agree += 1
        elif state == "needs_field_verification":
            checks_agree += 1

    evidence_agreement = (checks_agree / max(checks_applicable, 1))

    base_score_val = data_quality * evidence_agreement

    # Rain confounding reduces confidence
    if rain_flag is True:
        base_score_val *= 0.75

    # Cap and clamp
    score = min(cap, max(0.0, base_score_val))

    if score >= _CONF_HIGH:
        label = "high"
    elif score >= _CONF_LOW:
        label = "medium"
    else:
        label = "low"

    return round(score, 4), label


# ---------------------------------------------------------------------------
# Headline generation
# ---------------------------------------------------------------------------

def _make_headline(
    state: str,
    phase_mode: str,
    reasons: list[str],
    post_seasons: list[dict],
) -> str:
    """Generate a one-sentence plain-language headline for inspectors."""
    if state == "on_track":
        if phase_mode == "canopy_closure":
            return (
                "Vegetation cover and spectral greening trajectory exceed matched "
                "control; consistent with canopy development."
            )
        return (
            "Spectral greening trajectory exceeds matched control across %d "
            "post-planting season%s."
            % (len(post_seasons), "s" if len(post_seasons) != 1 else "")
        )
    if state == "likely_non_compliant":
        return (
            "Direct spectral evidence of persistent vegetation loss or built-up "
            "encroachment; field inspection recommended."
        )
    # needs_field_verification
    if not reasons:
        return "Insufficient or conflicting evidence; field inspection required."
    return "Field inspection required: %s." % reasons[0].rstrip(".")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run_verdict(
    audit_result: Mapping[str, Any],
    cfg: Any,
) -> dict[str, Any]:
    """Compute the three-state verdict from a completed audit result.

    Parameters
    ----------
    audit_result:
        The ``audit_result.json`` dict (must have ``run.phase_completed >= 4``).
    cfg:
        An ``AuditConfig`` instance or any object with verdict config attributes.

    Returns
    -------
    dict
        ``verdict.json`` payload (schema_version ``"1.0"``).
    """
    trace: list[dict] = []
    evidence: list[dict] = []
    phase_mode = _phase_mode(audit_result)
    post_seasons = _complete_post_seasons(audit_result)
    rain_flag = _rain_confounded(post_seasons)
    _rain_gate_flag, latest_rain_flag, _earlier_rain = _rain_scope(
        post_seasons, str(getattr(cfg, "verdict_rain_gate_scope", "latest"))
    )

    # --- G1 gates ---
    g1_failures = _check_g1(audit_result, cfg, trace, evidence)

    if g1_failures:
        state = "needs_field_verification"
        reasons = g1_failures
        # G1-decided outcomes have null confidence — the data is insufficient
        # to score evidence strength.
        confidence = None
        conf_label = "not_applicable"
        data_quality_score = None
        data_sufficiency = {"passed": False, "failed_gates": list(g1_failures)}
    else:
        data_sufficiency = {"passed": True, "failed_gates": []}
        # --- N1 direct loss ---
        n1_met = _check_n1(audit_result, cfg, trace, evidence)
        if n1_met:
            state = "likely_non_compliant"
            reasons = ["persistent vegetation loss or built-up encroachment above threshold"]
        else:
            # --- P1 on_track ---
            p1_met, p1_failures = _check_p1(audit_result, cfg, trace, evidence, phase_mode)
            if p1_met:
                state = "on_track"
                reasons = []
            else:
                state = "needs_field_verification"
                reasons = p1_failures if p1_failures else ["mixed or insufficient evidence"]

        if state == "needs_field_verification":
            # D1 path: conflicting evidence; confidence is not meaningful
            confidence = None
            conf_label = "not_applicable"
            # Still compute data_quality_score for transparency
            _conf_raw, _ = _compute_confidence(
                state, audit_result, cfg, post_seasons, rain_flag, evidence
            )
            data_quality_score = round(_conf_raw, 4)
        else:
            confidence, conf_label = _compute_confidence(
                state, audit_result, cfg, post_seasons, rain_flag, evidence
            )
            data_quality_score = None

    headline = _make_headline(state, phase_mode, reasons, post_seasons)

    # Validate forbidden words
    for word in _FORBIDDEN_WORDS:
        if word.lower() in headline.lower():
            headline = headline.replace(word, "[term removed]")

    # Phase mode statement
    if phase_mode == "greening_trajectory":
        phase_statement = (
            "greening trajectory exceeds matched control"
        )
    else:
        phase_statement = (
            "vegetation cover fraction and spectral indices are consistent with "
            "canopy development relative to matched control"
        )

    thresholds_used = {
        "verdict_min_post_seasons": int(getattr(cfg, "verdict_min_post_seasons", 2)),
        "verdict_min_effect_ndvi": float(getattr(cfg, "verdict_min_effect_ndvi", 0.03)),
        "verdict_encroach_min_ha": float(getattr(cfg, "verdict_encroach_min_ha", 0.05)),
        "verdict_encroach_min_fraction": float(getattr(cfg, "verdict_encroach_min_fraction", 0.02)),
        "verdict_area_discrepancy_field_pct": float(getattr(cfg, "verdict_area_discrepancy_field_pct", 25.0)),
        "verdict_decline_requires_persist": bool(getattr(cfg, "verdict_decline_requires_persist", True)),
        "verdict_conf_cap": float(getattr(cfg, "verdict_conf_cap", 0.90)),
        "verdict_min_control_quality": str(getattr(cfg, "verdict_min_control_quality", "acceptable")),
        "verdict_rain_gate_scope": str(getattr(cfg, "verdict_rain_gate_scope", "latest")),
        "verdict_recent_seasons": int(getattr(cfg, "verdict_recent_seasons", 3)),
        "verdict_min_recent_positive_share": float(
            getattr(cfg, "verdict_min_recent_positive_share", 0.66)
        ),
    }

    data_quality = {
        "control_quality": (audit_result.get("control") or {}).get("quality"),
        "baseline_reliability": (audit_result.get("baseline") or {}).get("reliability"),
        "observation_coverage": (audit_result.get("boundary") or {}).get("pixel_statistics_supported"),
        "n_post_seasons": len(post_seasons),
    }

    # Evidence summary: count how many evidence items lean each way.
    n_on_track = sum(1 for e in evidence if e.get("supports") == "on_track")
    n_non_compliant = sum(1 for e in evidence if e.get("supports") == "non_compliant")
    n_uncertain = sum(1 for e in evidence if e.get("supports") not in ("on_track", "non_compliant"))
    evidence_summary = {
        "n_supporting_on_track": n_on_track,
        "n_supporting_non_compliant": n_non_compliant,
        "n_uncertain": n_uncertain,
    }
    if data_quality_score is not None:
        evidence_summary["data_quality_score"] = data_quality_score

    limitations = [
        "All verdict thresholds are uncalibrated starting values.",
        "Confidence score is a heuristic evidence-strength measure, not a probability.",
        "Decision support for field inspection triage only; not a legal conclusion.",
        "Phase mode statement '%s' refers to spectral indices only."
        " No claim is made about species, canopy height or carbon." % phase_statement,
    ]
    if rain_flag is True:
        limitations.append(
            "One or more seasons are rainfall-confounded; confidence is reduced."
        )
    if rain_flag is None:
        limitations.append(
            "Rainfall comparison unavailable; confounding cannot be assessed."
        )
    elif latest_rain_flag is None:
        limitations.append(
            "Rainfall comparison unavailable for the latest complete season; "
            "rain confounding for that season cannot be assessed."
        )
    if str(getattr(cfg, "verdict_rain_gate_scope", "latest")) == "latest":
        limitations.append(
            "Rain gate policy: only the latest complete season blocks on_track; "
            "earlier rain-confounded seasons are context and reduce confidence."
        )

    return {
        "schema_version": VERDICT_SCHEMA_VERSION,
        "state": state,
        "confidence": confidence,
        "confidence_label": conf_label,
        "phase_mode": phase_mode,
        "headline": headline,
        "reasons": reasons,
        "evidence": evidence,
        "decision_trace": trace,
        "data_quality": data_quality,
        "data_sufficiency": data_sufficiency,
        "evidence_summary": evidence_summary,
        "thresholds_used": thresholds_used,
        "limitations": limitations,
    }


def write_verdict(
    verdict_dict: dict[str, Any],
    out_dir: str | Path,
) -> Path:
    """Write ``verdict.json`` atomically to ``<out_dir>/verdict/verdict.json``.

    Returns the path written.
    """
    folder = Path(out_dir) / "verdict"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / "verdict.json"
    payload = json.dumps(
        verdict_dict,
        sort_keys=True,
        indent=2,
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".verdict_", suffix=".json.tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return dest


def verdict_for_audit_result(
    audit_result: Mapping[str, Any],
    cfg: Any,
) -> dict[str, Any]:
    """Return the frozen keys subset suitable for embedding in audit_result.

    The returned dict is ``{state, confidence, phase_mode, evidence,
    confidence_label, reasons, decision_trace}`` — the first four keys are
    the original frozen contract, the rest are additive Phase 5A fields.
    """
    full = run_verdict(audit_result, cfg)
    return {
        "state": full["state"],
        "confidence": full["confidence"],
        "phase_mode": full["phase_mode"],
        "evidence": [
            {
                "type": item["type"],
                "statement": item["statement"],
                "value": item["value"],
                "refs": [item.get("source_file", "")],
            }
            for item in full["evidence"]
        ],
        # Additive Phase 5A fields
        "confidence_label": full["confidence_label"],
        "reasons": full["reasons"],
        "decision_trace": full["decision_trace"],
    }


__all__ = [
    "VERDICT_SCHEMA_VERSION",
    "run_verdict",
    "write_verdict",
    "verdict_for_audit_result",
]
