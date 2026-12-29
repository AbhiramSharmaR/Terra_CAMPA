"""Offline branch tests for the Phase 5A verdict engine.

Every test builds a small synthetic ``audit_result`` dict in memory and calls
``run_verdict`` (or the confidence helper) directly.  No files, network, or
``data/`` / ``runs/`` trees are read or written.

Thresholds are the uncalibrated defaults from ``src/audit/config.py``:
  verdict_min_post_seasons=2, verdict_min_effect_ndvi=0.03,
  verdict_encroach_min_ha=0.05, verdict_encroach_min_fraction=0.02,
  verdict_area_discrepancy_field_pct=25.0, verdict_conf_cap=0.90,
  verdict_min_control_quality="acceptable", verdict_rain_gate_scope="latest",
  verdict_recent_seasons=3, verdict_min_recent_positive_share=0.66.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.config import AuditConfig  # noqa: E402
from src.audit.verdict import (  # noqa: E402
    _compute_confidence,
    _complete_post_seasons,
    run_verdict,
)


# ---------------------------------------------------------------------------
# Synthetic input builders
# ---------------------------------------------------------------------------

def _season(
    year,
    did=0.05,
    ci_low=0.01,
    ci_high=0.09,
    *,
    rain=False,
    rain_present=True,
    complete=True,
    is_baseline=False,
    ysp=1.0,
    phase_mode="greening_trajectory",
):
    season = {
        "season_year": year,
        "did": did,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "complete": complete,
        "is_baseline": is_baseline,
        "years_since_planting": ysp,
        "phase_mode": phase_mode,
    }
    if rain_present:
        season["rain"] = {"confounded": rain}
    return season


def _result(seasons=None, *, phase_mode="greening_trajectory"):
    """Build a default on_track audit_result; tests mutate copies."""
    if seasons is None:
        seasons = [
            _season(2022, did=0.05),
            _season(2023, did=0.06),
            _season(2024, did=0.06),
        ]
    latest = seasons[-1] if seasons else None
    latest_year = str(latest["season_year"]) if latest else ""
    trajectory_seasons = [
        {
            "season_year": s.get("season_year"),
            "is_baseline": bool(s.get("is_baseline")),
            "phase_mode": s.get("phase_mode", phase_mode),
        }
        for s in seasons
    ]
    if not any(not s["is_baseline"] for s in trajectory_seasons):
        trajectory_seasons.append(
            {"season_year": 2021, "is_baseline": False, "phase_mode": phase_mode}
        )
    placebo = (
        {latest_year: {"available": True, "robust": {"p95": 0.02}}}
        if latest_year
        else {}
    )
    return {
        "boundary": {
            "pixel_statistics_supported": True,
            "repairs_applied": [],
            "area_discrepancy_pct": None,
            "area_ha": 10.0,
        },
        "control": {"quality": "acceptable"},
        "baseline": {"reliability": "ok"},
        "trajectory": {"seasons": trajectory_seasons},
        "inference": {
            "seasons": seasons,
            "placebo": {"seasons": placebo},
        },
        "persistence": {"positive_share": 1.0, "declines": []},
        "encroachment": {
            "available": True,
            "summary": {
                "totals": {
                    "class_area_ha": {
                        "built_up_like": 0.0,
                        "bare_or_cleared": 0.0,
                        "vegetation_loss_other": 0.0,
                    }
                },
                "seasons": [],
                "s1": {"available": False},
                "hansen": {
                    "available": False,
                    "total_loss_pixels_after_planting": 0,
                },
            },
            "calibration": {"observed_percentile_in_placebo": 60.0},
        },
    }


def _trace(verdict, check):
    return next(t for t in verdict["decision_trace"] if t["check"] == check)


def _set_class_area(ar, **areas):
    class_area = ar["encroachment"]["summary"]["totals"]["class_area_ha"]
    class_area.update(areas)


def _set_n1a(
    ar,
    area=0.2,
    *,
    percentile=95.0,
    persists=True,
    plot_ha=10.0,
):
    ar["boundary"]["area_ha"] = plot_ha
    _set_class_area(ar, built_up_like=area, bare_or_cleared=0.0)
    ar["encroachment"]["summary"]["seasons"] = [
        {
            "class_pixels": {
                "built_up_like": 1 if persists else 0,
                "bare_or_cleared": 0,
                "vegetation_loss_other": 0,
            }
        }
    ]
    ar["encroachment"]["calibration"]["observed_percentile_in_placebo"] = percentile


# ---------------------------------------------------------------------------
# G1: data-sufficiency gates
# ---------------------------------------------------------------------------

def test_g1_pixel_statistics_boundary():
    ar = _result()
    assert run_verdict(ar, AuditConfig())["state"] == "on_track"

    ar["boundary"]["pixel_statistics_supported"] = False
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert v["confidence"] is None
    assert v["confidence_label"] == "not_applicable"
    assert any("plot too small" in r for r in v["reasons"])


def test_g1_control_quality_boundary():
    cases = [
        ("good", "on_track"),
        ("acceptable", "on_track"),  # exactly at default minimum
        ("poor", "needs_field_verification"),
        ("insufficient", "needs_field_verification"),
        ("unknown", "needs_field_verification"),
        (None, "needs_field_verification"),
    ]
    for quality, expected in cases:
        ar = _result()
        ar["control"]["quality"] = quality
        v = run_verdict(ar, AuditConfig())
        assert v["state"] == expected, (quality, v["state"], v["reasons"])

    # Custom minimum "good": acceptable is now below the minimum.
    ar = _result()
    ar["control"]["quality"] = "acceptable"
    v = run_verdict(ar, AuditConfig(verdict_min_control_quality="good"))
    assert v["state"] == "needs_field_verification"
    assert any("control quality" in r for r in v["reasons"])


def test_g1_baseline_reliability_boundary():
    for reliability, expected in [
        ("ok", "on_track"),
        ("thin", "needs_field_verification"),
        ("unavailable", "needs_field_verification"),
        (None, "needs_field_verification"),
    ]:
        ar = _result()
        ar["baseline"]["reliability"] = reliability
        v = run_verdict(ar, AuditConfig())
        assert v["state"] == expected, (reliability, v["reasons"])


def test_g1_post_season_count_boundary():
    # 1 season < min 2 -> exact gate wording.
    ar = _result(seasons=[_season(2024)])
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert v["confidence"] is None
    assert (
        "only 1 complete post-planting season(s); at least 2 are required"
        in v["reasons"]
    )

    # 0 seasons -> distinct wording.
    ar = _result(seasons=[])
    v = run_verdict(ar, AuditConfig())
    assert "no complete post-planting season" in v["reasons"]

    # Exactly 2 seasons meets the default minimum.
    ar = _result(seasons=[_season(2023), _season(2024, did=0.06)])
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "on_track"

    # Custom min=3: 2 fails, 3 passes.
    ar = _result(seasons=[_season(2023), _season(2024, did=0.06)])
    v = run_verdict(ar, AuditConfig(verdict_min_post_seasons=3))
    assert v["state"] == "needs_field_verification"
    assert "only 2 complete post-planting season(s); at least 3 are required" in v["reasons"]

    ar = _result()
    v = run_verdict(ar, AuditConfig(verdict_min_post_seasons=3))
    assert v["state"] == "on_track"


def test_season_filtering_rules():
    seasons = [
        _season(2020, complete=False),                 # excluded
        _season(2021, is_baseline=True),               # excluded
        _season(2022, ysp=0.0),                        # excluded
        _season(2023, ysp=-0.5),                       # excluded
        _season(2024, ysp=0.01),                       # included
        {"season_year": 2025, "did": 0.06},            # absent flags: included
    ]
    kept = _complete_post_seasons({"inference": {"seasons": seasons}})
    assert [s["season_year"] for s in kept] == [2024, 2025]


def test_g1_geometry_repairs_boundary():
    for repairs, expected in [
        ([], "on_track"),
        (["filled_hole"], "on_track"),
        (["buffer_2m"], "needs_field_verification"),
        (["ConvexHull"], "needs_field_verification"),
    ]:
        ar = _result()
        ar["boundary"]["repairs_applied"] = repairs
        v = run_verdict(ar, AuditConfig())
        assert v["state"] == expected, (repairs, v["reasons"])
        if expected != "on_track":
            assert any("heavily repaired" in r for r in v["reasons"])


def test_g1_area_discrepancy_boundary():
    # Absent value passes.
    assert run_verdict(_result(), AuditConfig())["state"] == "on_track"
    for discrepancy, expected in [
        (25.0, "on_track"),        # exactly at threshold, inclusive
        (-25.0, "on_track"),
        (25.0001, "needs_field_verification"),
        (-25.0001, "needs_field_verification"),
    ]:
        ar = _result()
        ar["boundary"]["area_discrepancy_pct"] = discrepancy
        v = run_verdict(ar, AuditConfig())
        assert v["state"] == expected, (discrepancy, v["reasons"])
        assert any(e["id"] == "area_discrepancy" for e in v["evidence"])
        if expected != "on_track":
            assert any("area discrepancy" in r for r in v["reasons"])

    # Custom threshold=10.
    ar = _result()
    ar["boundary"]["area_discrepancy_pct"] = 10.0001
    v = run_verdict(ar, AuditConfig(verdict_area_discrepancy_field_pct=10.0))
    assert v["state"] == "needs_field_verification"
    ar["boundary"]["area_discrepancy_pct"] = 10.0
    v = run_verdict(ar, AuditConfig(verdict_area_discrepancy_field_pct=10.0))
    assert v["state"] == "on_track"


# ---------------------------------------------------------------------------
# N1: direct loss / encroachment
# ---------------------------------------------------------------------------

def test_n1_requires_encroachment_available():
    ar = _result()
    ar["encroachment"]["available"] = False
    _set_class_area(ar, built_up_like=5.0)
    ar["encroachment"]["calibration"]["observed_percentile_in_placebo"] = 99.0
    v = run_verdict(ar, AuditConfig())
    # N1 and P1.7 both skip when encroachment is unavailable.
    assert v["state"] == "on_track"
    assert _trace(v, "N1_encroachment_available")["passed"] is False


def test_n1a_area_threshold_fraction_boundary():
    # plot area 10 ha -> max(0.05, 0.02*10) = 0.20 ha.
    ar = _result()
    _set_n1a(ar, area=0.2)
    assert run_verdict(ar, AuditConfig())["state"] == "likely_non_compliant"

    ar = _result()
    _set_n1a(ar, area=0.1999)
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "on_track"
    assert _trace(v, "N1a_encroach_area")["passed"] is False

    # Small plot area -> threshold falls back to min_ha 0.05.
    ar = _result()
    _set_n1a(ar, area=0.05, plot_ha=0.0)
    assert run_verdict(ar, AuditConfig())["state"] == "likely_non_compliant"

    ar = _result()
    _set_n1a(ar, area=0.0499, plot_ha=0.0)
    assert run_verdict(ar, AuditConfig())["state"] == "on_track"


def test_n1a_persists_to_end_proxy():
    ar = _result()
    _set_n1a(ar, area=0.2, persists=True)
    assert run_verdict(ar, AuditConfig())["state"] == "likely_non_compliant"

    ar = _result()
    _set_n1a(ar, area=0.2, persists=False)
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "N1a_persists_to_end")["passed"] is False
    # Loss remains in P1.7 above threshold -> D1 needs_field_verification.
    assert v["state"] == "needs_field_verification"


def test_n1a_calibration_percentile_boundary():
    # cal_p = (100 - percentile)/100 <= 0.05  <=>  percentile >= 95.0.
    ar = _result()
    _set_n1a(ar, area=0.2, percentile=95.0)
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "likely_non_compliant"
    assert _trace(v, "N1a_independent_signal")["value"]["cal_p"] == pytest.approx(0.05)

    ar = _result()
    _set_n1a(ar, area=0.2, percentile=94.99)
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "N1a_independent_signal")["passed"] is False
    assert v["state"] == "needs_field_verification"


def test_n1a_s1_polygon_and_global_fallback():
    # Polygon s1_support=False overrides global summary s1 available=True.
    ar = _result()
    _set_n1a(ar, area=0.2, percentile=50.0)
    ar["encroachment"]["summary"]["s1"] = {"available": True}
    ar["encroachment"]["summary"]["polygons"] = [
        {"change_class": "built_up_like", "n_pixels": 5, "s1_support": False}
    ]
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "N1a_independent_signal")["value"]["s1_source"] == "polygon"
    assert v["state"] == "needs_field_verification"

    # Polygon s1_support=True supports N1a.
    ar["encroachment"]["summary"]["polygons"][0]["s1_support"] = True
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "likely_non_compliant"

    # Qualifying polygons without s1_support fall back to global availability.
    ar = _result()
    _set_n1a(ar, area=0.2, percentile=50.0)
    ar["encroachment"]["summary"]["s1"] = {"available": True}
    ar["encroachment"]["summary"]["polygons"] = [
        {"change_class": "built_up_like", "n_pixels": 5, "s1_support": None}
    ]
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "N1a_independent_signal")["value"]["s1_source"] == "global_fallback"
    assert v["state"] == "likely_non_compliant"

    # Global unavailable -> no S1 support.
    ar["encroachment"]["summary"]["s1"] = {"available": False}
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"


def test_polygon_s1_parsing_variants():
    # Top-level polygons, change_polygons and features are accepted; records
    # with n_pixels <= 0 or a non-encroach class are skipped.
    for container, key in [
        ("encroachment", "polygons"),
        ("encroachment", "change_polygons"),
        ("summary", "features"),
    ]:
        ar = _result()
        _set_n1a(ar, area=0.2, percentile=50.0)
        records = [
            {"change_class": "none", "n_pixels": 5, "s1_support": True},
            {"change_class": "built_up_like", "n_pixels": 0, "s1_support": True},
            {"change_class": "bare_or_cleared", "n_pixels": 3, "s1_support": False},
        ]
        target = (
            ar["encroachment"] if container == "encroachment"
            else ar["encroachment"]["summary"]
        )
        target[key] = records
        v = run_verdict(ar, AuditConfig())
        details = _trace(v, "N1a_independent_signal")["value"]
        assert details["s1_source"] == "polygon"
        assert details["s1_details"]["n_qualifying_polygons"] == 1
        assert details["s1"] is False
        assert v["state"] == "needs_field_verification"


def test_n1a_hansen_support_boundary():
    for available, loss_pixels, expected in [
        (True, 1, "likely_non_compliant"),   # just above zero
        (True, 0, "needs_field_verification"),
        (False, 5, "needs_field_verification"),
    ]:
        ar = _result()
        _set_n1a(ar, area=0.2, percentile=50.0)
        ar["encroachment"]["summary"]["hansen"] = {
            "available": available,
            "total_loss_pixels_after_planting": loss_pixels,
        }
        v = run_verdict(ar, AuditConfig())
        assert v["state"] == expected, (available, loss_pixels, v["reasons"])


def test_n1b_flagged_decline_latest_did_and_persistence():
    # latest_did == 0 is non-positive and persists to latest year -> N1b.
    ar = _result(seasons=[_season(2022), _season(2023), _season(2024, did=0.0)])
    ar["persistence"]["declines"] = [{"flagged": True, "to_year": 2024}]
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "likely_non_compliant"
    assert _trace(v, "N1b_flagged_decline")["passed"] is True

    # latest_did just above zero -> N1b false.
    ar = _result(seasons=[_season(2022), _season(2023), _season(2024, did=0.0001)])
    ar["persistence"]["declines"] = [{"flagged": True, "to_year": 2024}]
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "N1b_flagged_decline")["passed"] is False

    # Negative latest_did -> N1b true.
    ar = _result(seasons=[_season(2022), _season(2023), _season(2024, did=-0.01)])
    ar["persistence"]["declines"] = [{"flagged": True, "to_year": 2024}]
    assert run_verdict(ar, AuditConfig())["state"] == "likely_non_compliant"

    # Decline ended in an earlier year: default requires persistence to latest.
    ar = _result(seasons=[_season(2022), _season(2023), _season(2024, did=0.0)])
    ar["persistence"]["declines"] = [{"flagged": True, "to_year": 2023}]
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "N1b_flagged_decline")["passed"] is False
    v_no_persist = run_verdict(
        ar, AuditConfig(verdict_decline_requires_persist=False)
    )
    assert v_no_persist["state"] == "likely_non_compliant"

    # Unflagged decline or missing latest_did -> N1b false.
    ar = _result(seasons=[_season(2022), _season(2023), _season(2024, did=0.0)])
    ar["persistence"]["declines"] = [{"flagged": False, "to_year": 2024}]
    assert _trace(run_verdict(ar, AuditConfig()), "N1b_flagged_decline")["passed"] is False

    ar = _result(seasons=[_season(2022), _season(2023), _season(2024, did=None)])
    ar["persistence"]["declines"] = [{"flagged": True, "to_year": 2024}]
    assert _trace(run_verdict(ar, AuditConfig()), "N1b_flagged_decline")["passed"] is False


def test_n1c_loss_other_threshold_boundary():
    # N1a disabled (no independent signal, not persisting), N1b true.
    def build(loss_other):
        ar = _result(seasons=[_season(2022), _season(2023), _season(2024, did=0.0)])
        _set_n1a(ar, area=0.0, percentile=50.0, persists=False)
        _set_class_area(ar, vegetation_loss_other=loss_other)
        ar["persistence"]["declines"] = [{"flagged": True, "to_year": 2024}]
        return ar

    v = run_verdict(build(0.2), AuditConfig())
    assert _trace(v, "N1c_loss_other_plus_decline")["passed"] is True

    v = run_verdict(build(0.1999), AuditConfig())
    assert _trace(v, "N1c_loss_other_plus_decline")["passed"] is False

    # Without N1b, N1c cannot trigger even with a large loss area.
    ar = build(5.0)
    ar["persistence"]["declines"] = []
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "N1c_loss_other_plus_decline")["passed"] is False
    assert v["state"] == "needs_field_verification"


# ---------------------------------------------------------------------------
# P1: on_track
# ---------------------------------------------------------------------------

def test_p1_latest_did_boundary():
    ar = _result()
    ar["inference"]["placebo"]["seasons"]["2024"]["robust"]["p95"] = 0.01
    ar["inference"]["seasons"][-1]["did"] = 0.03  # exactly at minimum
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "on_track"

    ar["inference"]["seasons"][-1]["did"] = 0.0299  # just below minimum
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert v["confidence"] is None
    assert any("below minimum 0.030" in r for r in v["reasons"])


def test_p1_ci_low_boundary():
    # ci_low must be strictly > 0.
    ar = _result()
    ar["inference"]["seasons"][-1]["ci_low"] = 0.0001
    assert run_verdict(ar, AuditConfig())["state"] == "on_track"

    ar["inference"]["seasons"][-1]["ci_low"] = 0.0
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert any("CI lower bound" in r for r in v["reasons"])

    ar["inference"]["seasons"][-1]["ci_low"] = None
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"


def test_p1_placebo_availability_and_p95_source():
    # Placebo unavailable -> on_track impossible.
    ar = _result()
    ar["inference"]["placebo"]["seasons"]["2024"]["available"] = False
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert any("placebo is unavailable" in r for r in v["reasons"])

    # Available but no robust.p95 and no legacy q95 -> missing statistics.
    ar = _result()
    ar["inference"]["placebo"]["seasons"]["2024"] = {"available": True}
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert any("robust placebo statistics are missing" in r for r in v["reasons"])

    # Legacy q95 is accepted when robust is absent.
    ar = _result()
    ar["inference"]["placebo"]["seasons"]["2024"] = {
        "available": True,
        "q95": 0.02,
    }
    assert run_verdict(ar, AuditConfig())["state"] == "on_track"

    # robust.p95 takes precedence over legacy q95.
    ar = _result()
    ar["inference"]["placebo"]["seasons"]["2024"] = {
        "available": True,
        "q95": 0.01,
        "robust": {"p95": 0.07},
    }
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "P1_above_placebo_q95")["value"]["placebo_p95"] == 0.07
    assert v["state"] == "needs_field_verification"


def test_p1_placebo_strict_greater_than_boundary():
    ar = _result()
    ar["inference"]["seasons"][-1]["did"] = 0.05
    ar["inference"]["seasons"][-1]["ci_low"] = 0.01
    ar["inference"]["placebo"]["seasons"]["2024"]["robust"]["p95"] = 0.05
    v = run_verdict(ar, AuditConfig())
    # did == p95 is not above -> fails.
    assert _trace(v, "P1_above_placebo_q95")["passed"] is False
    assert v["state"] == "needs_field_verification"

    ar["inference"]["seasons"][-1]["did"] = 0.0501
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "P1_above_placebo_q95")["passed"] is True
    assert v["state"] == "on_track"


def test_p1_recent_positive_share_boundary_and_window():
    # 2 of 3 = 0.6667 >= 0.66 -> passes at the default threshold.
    ar = _result(
        seasons=[
            _season(2022, did=0.10),
            _season(2023, did=-0.02),
            _season(2024, did=0.05),
        ]
    )
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "on_track"
    check = _trace(v, "P1_recent_positive_share")
    assert check["value"]["n_positive"] == 2
    assert check["value"]["recent_positive_share"] == pytest.approx(2 / 3)

    # Same data with threshold 0.67 fails (just above 2/3).
    v = run_verdict(ar, AuditConfig(verdict_min_recent_positive_share=0.67))
    assert v["state"] == "needs_field_verification"
    assert any("recent positive_share" in r for r in v["reasons"])

    # 1 of 3 positive -> below default 0.66.
    ar = _result(
        seasons=[
            _season(2022, did=-0.01),
            _season(2023, did=-0.02),
            _season(2024, did=0.05),
        ]
    )
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "P1_recent_positive_share")["passed"] is False
    assert v["state"] == "needs_field_verification"

    # did == 0 is not positive.
    ar = _result(
        seasons=[
            _season(2022, did=0.0),
            _season(2023, did=0.0),
            _season(2024, did=0.05),
        ]
    )
    v = run_verdict(ar, AuditConfig())
    assert _trace(v, "P1_recent_positive_share")["value"]["n_positive"] == 1

    # Exact threshold boundary with 4 seasons: 3/4 = 0.75.
    def four_seasons():
        return _result(
            seasons=[
                _season(2021, did=0.0),
                _season(2022, did=0.04),
                _season(2023, did=0.05),
                _season(2024, did=0.06),
            ]
        )

    ar = four_seasons()
    v = run_verdict(ar, AuditConfig(verdict_recent_seasons=4,
                                    verdict_min_recent_positive_share=0.75))
    assert _trace(v, "P1_recent_positive_share")["passed"] is True
    assert v["state"] == "on_track"

    ar = four_seasons()
    v = run_verdict(ar, AuditConfig(verdict_recent_seasons=4,
                                    verdict_min_recent_positive_share=0.7501))
    assert _trace(v, "P1_recent_positive_share")["passed"] is False

    # Default window uses only the last 3 seasons; all-season share is context.
    ar = _result(
        seasons=[
            _season(2021, did=-0.10),
            _season(2022, did=0.04),
            _season(2023, did=0.05),
            _season(2024, did=0.06),
        ]
    )
    ar["persistence"]["positive_share"] = 0.0
    v = run_verdict(ar, AuditConfig())
    check = _trace(v, "P1_recent_positive_share")
    assert check["value"]["recent_seasons"] == 3
    assert check["value"]["n_positive"] == 3
    assert v["state"] == "on_track"
    context = _trace(v, "P1_positive_share_context")
    assert context["value"] == 0.0


def test_p1_rain_gate_scopes():
    # Latest season confounded -> blocks.
    ar = _result(
        seasons=[
            _season(2022),
            _season(2023),
            _season(2024, rain=True),
        ]
    )
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert any("latest complete season is flagged" in r for r in v["reasons"])

    # Earlier confounded only: default scope "latest" lets on_track through.
    ar = _result(
        seasons=[
            _season(2022, rain=True),
            _season(2023, rain=False),
            _season(2024, rain=False),
        ]
    )
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "on_track"
    check = _trace(v, "P1_no_rain_confounding")
    assert check["value"]["earlier_flagged_years"] == [2022]
    assert any(e["id"] == "rain_earlier_context" for e in v["evidence"])

    # Scope "any" restores the old gate: any flagged season blocks.
    v = run_verdict(ar, AuditConfig(verdict_rain_gate_scope="any"))
    assert v["state"] == "needs_field_verification"
    assert any("at least one season is flagged" in r for r in v["reasons"])

    # Scope "any" cannot pass when a required season's rain status is missing.
    ar = _result(
        seasons=[
            _season(2022, rain_present=False),
            _season(2023, rain_present=False),
            _season(2024, rain_present=False),
        ]
    )
    v = run_verdict(ar, AuditConfig(verdict_rain_gate_scope="any"))
    assert v["state"] == "needs_field_verification"
    assert any("rainfall could not be assessed" in r for r in v["reasons"])
    assert _trace(v, "P1_no_rain_confounding")["passed"] is False
    assert _trace(v, "P1_no_rain_confounding")["value"]["gate"] is None

    # Scope "any" passes when every season has an explicit False flag.
    ar = _result(
        seasons=[
            _season(2022, rain=False),
            _season(2023, rain=False),
            _season(2024, rain=False),
        ]
    )
    assert run_verdict(ar, AuditConfig(verdict_rain_gate_scope="any"))["state"] == "on_track"

    # Scope "any": one missing season with none confounded fails as unassessed.
    ar = _result(
        seasons=[
            _season(2022, rain=False),
            _season(2023, rain_present=False),
            _season(2024, rain=False),
        ]
    )
    v = run_verdict(ar, AuditConfig(verdict_rain_gate_scope="any"))
    assert v["state"] == "needs_field_verification"
    assert any("rainfall could not be assessed" in r for r in v["reasons"])

    # Scope "latest": earlier missing status does not block when the latest
    # complete season has a known False status.
    ar = _result(
        seasons=[
            _season(2022, rain_present=False),
            _season(2023, rain=False),
            _season(2024, rain=False),
        ]
    )
    assert run_verdict(ar, AuditConfig())["state"] == "on_track"

    # Scope "latest": latest missing while an earlier season is confounded
    # still fails because the required latest status cannot be assessed.
    ar = _result(
        seasons=[
            _season(2022, rain=True),
            _season(2023, rain=False),
            _season(2024, rain_present=False),
        ]
    )
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert any("rainfall could not be assessed" in r for r in v["reasons"])


def test_p1_no_loss_above_threshold_boundary():
    # Threshold = max(0.05, 0.02 * 10) = 0.20 ha; P1 requires loss < threshold.
    ar = _result()
    _set_class_area(ar, vegetation_loss_other=0.1999)
    assert run_verdict(ar, AuditConfig())["state"] == "on_track"

    ar = _result()
    _set_class_area(ar, vegetation_loss_other=0.2)
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert any("change area" in r for r in v["reasons"])
    assert _trace(v, "P1_no_loss_above_threshold")["passed"] is False

    # Unavailable encroachment skips the P1.7 check entirely.
    ar = _result()
    ar["encroachment"]["available"] = False
    _set_class_area(ar, vegetation_loss_other=5.0)
    assert run_verdict(ar, AuditConfig())["state"] == "on_track"


# ---------------------------------------------------------------------------
# Confidence scoring
# ---------------------------------------------------------------------------

def _conf_ar(
    *,
    control="good",
    baseline="ok",
    persistence=None,
    placebo=None,
    encroachment=None,
):
    return {
        "boundary": {"pixel_statistics_supported": True},
        "control": {"quality": control},
        "baseline": {"reliability": baseline},
        "inference": {"placebo": {"seasons": placebo or {}}},
        "persistence": persistence if persistence is not None else {},
        "encroachment": encroachment if encroachment is not None else {"available": False},
    }


def _conf_seasons(n=4, *, did=0.05, ci_low=0.01, ci_high=0.09):
    seasons = [{} for _ in range(max(0, n - 1))]
    if n > 0:
        seasons.append(
            {
                "season_year": 2024,
                "did": did,
                "ci_low": ci_low,
                "ci_high": ci_high,
            }
        )
    return seasons


def _conf(state, ar, seasons, cfg=None, rain_flag=False):
    return _compute_confidence(
        state, ar, cfg or AuditConfig(verdict_conf_cap=1.0), seasons, rain_flag, []
    )


def test_confidence_null_rules_and_numeric_states():
    # G1 failure: null confidence, no data_quality_score in evidence_summary.
    ar = _result()
    ar["boundary"]["pixel_statistics_supported"] = False
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert v["confidence"] is None
    assert v["confidence_label"] == "not_applicable"
    assert "data_quality_score" not in v["evidence_summary"]

    # D1 failure (G1 passed, N1 false, P1 false): null confidence but score kept.
    ar = _result()
    ar["inference"]["seasons"][-1]["did"] = 0.0
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert v["confidence"] is None
    assert v["confidence_label"] == "not_applicable"
    assert "data_quality_score" in v["evidence_summary"]

    # on_track: numeric confidence and label.
    v = run_verdict(_result(), AuditConfig())
    assert v["state"] == "on_track"
    assert isinstance(v["confidence"], float)
    assert v["confidence_label"] in {"low", "medium", "high"}

    # likely_non_compliant: numeric confidence and label.
    ar = _result()
    _set_n1a(ar, area=0.2)
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "likely_non_compliant"
    assert isinstance(v["confidence"], float)
    assert v["confidence_label"] in {"low", "medium", "high"}


def test_confidence_label_cutpoints_and_cap():
    ar = _conf_ar()
    seasons = _conf_seasons(4)
    # Raw score is 1.0; the cap alone sets the score.
    assert _compute_confidence("on_track", ar, AuditConfig(), seasons, False, []) == (
        0.9, "high"
    )
    assert _compute_confidence(
        "on_track", ar, AuditConfig(verdict_conf_cap=0.70), seasons, False, []
    ) == (0.7, "high")  # exactly 0.70 -> high
    assert _compute_confidence(
        "on_track", ar, AuditConfig(verdict_conf_cap=0.6999), seasons, False, []
    ) == (0.6999, "medium")
    assert _compute_confidence(
        "on_track", ar, AuditConfig(verdict_conf_cap=0.40), seasons, False, []
    ) == (0.4, "medium")  # exactly 0.40 -> medium
    assert _compute_confidence(
        "on_track", ar, AuditConfig(verdict_conf_cap=0.3999), seasons, False, []
    ) == (0.3999, "low")


def test_confidence_data_quality_components():
    seasons = _conf_seasons(4)
    # Control quality mapping: good=1.0, acceptable=0.7, poor=0.3, insufficient=0.
    for quality, expected in [
        ("good", 1.0),
        ("acceptable", 0.9),
        ("poor", 0.7667),
        ("insufficient", 0.6667),
        ("unknown", 0.6667),
    ]:
        ar = _conf_ar(control=quality)
        assert _conf("on_track", ar, seasons)[0] == pytest.approx(expected)

    # Baseline reliability mapping: ok=1.0, thin=0.5, unavailable/None=0.
    for reliability, expected in [
        ("ok", 1.0),
        ("thin", 0.8333),
        ("unavailable", 0.6667),
        (None, 0.6667),
    ]:
        ar = _conf_ar(baseline=reliability)
        assert _conf("on_track", ar, seasons)[0] == pytest.approx(expected)

    # Seasons score = min(1, n_post / (min_post * 2)); isolate with one
    # agreeing persistence check (positive_share >= 0.66).
    for n_post, expected in [
        (0, 0.6667),
        (1, 0.75),
        (2, 0.8333),
        (3, 0.9167),
        (4, 1.0),
        (5, 1.0),
    ]:
        ar = _conf_ar(persistence={"positive_share": 1.0})
        assert _conf("on_track", ar, _conf_seasons(n_post))[0] == pytest.approx(expected)

    # min_post config changes the seasons-score denominator: 2/(4*2)=0.25.
    ar = _conf_ar(persistence={"positive_share": 1.0})
    cfg = AuditConfig(verdict_conf_cap=1.0, verdict_min_post_seasons=4)
    assert _conf("on_track", ar, _conf_seasons(2), cfg)[0] == pytest.approx(0.75)


def test_confidence_ci_agreement_branches():
    base = _conf_ar()
    # Only the CI check is applicable.
    assert _conf("on_track", base, _conf_seasons(4, ci_low=0.0001))[0] == 1.0
    assert _conf("on_track", base, _conf_seasons(4, ci_low=0.0))[0] == 0.0
    assert _conf("likely_non_compliant", base,
                 _conf_seasons(4, ci_low=-0.2, ci_high=-0.0001))[0] == 1.0
    assert _conf("likely_non_compliant", base,
                 _conf_seasons(4, ci_low=-0.2, ci_high=0.0))[0] == 0.0
    assert _conf("needs_field_verification", base,
                 _conf_seasons(4, ci_low=-0.2, ci_high=-0.1))[0] == 1.0
    # Missing CI bounds -> check not applicable -> 0/1 agreement -> score 0.
    assert _conf("on_track", base,
                 _conf_seasons(4, ci_low=None, ci_high=None))[0] == 0.0


def test_confidence_placebo_agreement_branches():
    placebo = {"2024": {"available": True, "robust": {"p95": 0.02}}}
    base = _conf_ar(placebo=placebo)
    seasons = _conf_seasons(4, did=0.05, ci_low=None, ci_high=None)
    assert _conf("on_track", base, seasons)[0] == 1.0

    # Equal to p95 is not agreement for on_track.
    equal = _conf_ar(
        placebo={"2024": {"available": True, "robust": {"p95": 0.05}}}
    )
    assert _conf("on_track", equal, seasons)[0] == 0.0

    # Missing q95 statistic -> on_track cannot agree.
    missing = _conf_ar(placebo={"2024": {"available": True}})
    assert _conf("on_track", missing, seasons)[0] == 0.0

    # Non-on_track states always agree when placebo is available.
    assert _conf("likely_non_compliant", equal, seasons)[0] == 1.0
    assert _conf("needs_field_verification", equal, seasons)[0] == 1.0

    # Placebo season unavailable -> check not applicable.
    unavailable = _conf_ar(placebo={"2024": {"available": False}})
    assert _conf("on_track", unavailable, seasons)[0] == 0.0


def test_confidence_persistence_agreement_branches():
    seasons = _conf_seasons(4, ci_low=None, ci_high=None)
    # on_track agrees at positive_share >= 0.66 (hard-coded, not cfg).
    assert _conf("on_track", _conf_ar(persistence={"positive_share": 0.66}), seasons)[0] == 1.0
    assert _conf("on_track", _conf_ar(persistence={"positive_share": 0.6599}), seasons)[0] == 0.0
    # likely_non_compliant agrees at positive_share < 0.5.
    assert _conf("likely_non_compliant",
                 _conf_ar(persistence={"positive_share": 0.4999}), seasons)[0] == 1.0
    assert _conf("likely_non_compliant",
                 _conf_ar(persistence={"positive_share": 0.5}), seasons)[0] == 0.0
    # needs_field_verification always agrees.
    assert _conf("needs_field_verification",
                 _conf_ar(persistence={"positive_share": 0.5}), seasons)[0] == 1.0


def test_confidence_encroachment_agreement_branches():
    seasons = _conf_seasons(4, ci_low=None, ci_high=None)

    def enc(**areas):
        class_area = {
            "built_up_like": 0.0,
            "bare_or_cleared": 0.0,
            "vegetation_loss_other": 0.0,
        }
        class_area.update(areas)
        return _conf_ar(
            encroachment={
                "available": True,
                "summary": {"totals": {"class_area_ha": class_area}},
            }
        )

    # on_track agrees when enc_area < min_ha 0.05.
    assert _conf("on_track", enc(built_up_like=0.0499), seasons)[0] == 1.0
    assert _conf("on_track", enc(built_up_like=0.05), seasons)[0] == 0.0
    # likely_non_compliant agrees when enc_area >= min_ha 0.05.
    assert _conf("likely_non_compliant", enc(built_up_like=0.05), seasons)[0] == 1.0
    assert _conf("likely_non_compliant", enc(built_up_like=0.0499), seasons)[0] == 0.0
    # needs_field_verification always agrees.
    assert _conf("needs_field_verification", enc(built_up_like=0.05), seasons)[0] == 1.0
    # vegetation_loss_other is excluded from the confidence encroachment area.
    assert _conf("on_track", enc(vegetation_loss_other=5.0), seasons)[0] == 1.0


def test_confidence_rain_multiplier():
    ar = _conf_ar()
    seasons = _conf_seasons(4)
    assert _conf("on_track", ar, seasons, rain_flag=False)[0] == 1.0
    assert _conf("on_track", ar, seasons, rain_flag=None)[0] == 1.0
    assert _conf("on_track", ar, seasons, rain_flag=True)[0] == pytest.approx(0.75)

    # End-to-end: an earlier confounded season (latest not flagged) stays
    # on_track under the default scope but loses 25% confidence.
    ar = _result(seasons=[
        _season(2022, rain=True),
        _season(2023, rain=False),
        _season(2024, rain=False),
    ])
    ar["control"]["quality"] = "good"
    ar["inference"]["seasons"].append(_season(2025, did=0.06, rain=False))
    for key in ("2023", "2024", "2025"):
        ar["inference"]["placebo"]["seasons"][key] = {
            "available": True,
            "robust": {"p95": 0.02},
        }
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "on_track"
    # data_quality = (1.0 + 1.0 + 1.0)/3 = 1.0, agreement 4/4, *0.75.
    assert v["confidence"] == pytest.approx(0.75)
    assert v["confidence_label"] == "high"


# ---------------------------------------------------------------------------
# Known concerns — CURRENT BEHAVIOUR UNDER REVIEW (not a desired-behaviour spec)
# ---------------------------------------------------------------------------

def test_concern_1_missing_rainfall_fails_gate():
    """Fixed concern 1: missing/unknown rainfall status cannot pass P1.6.

    ``_check_p1`` now requires ``rain_gate_flag is False``.  Missing statuses
    yield ``None`` and fail with a reason saying rainfall could not be
    assessed; the verdict falls to D1 (``needs_field_verification``).
    """
    ar = _result(seasons=[
        _season(2022, rain_present=False),
        _season(2023, rain_present=False),
        _season(2024, rain_present=False),
    ])
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert v["confidence"] is None
    assert v["confidence_label"] == "not_applicable"
    check = _trace(v, "P1_no_rain_confounding")
    assert check["passed"] is False
    assert check["value"]["gate"] is None
    assert check["value"]["latest"] is None
    assert any("rainfall could not be assessed" in r for r in v["reasons"])
    assert any(
        "Rainfall comparison unavailable; confounding cannot be assessed." in x
        for x in v["limitations"]
    )
    # The confidence helper's rain_flag None path is unchanged (no 0.75
    # multiplier); D1 verdicts do not surface confidence anyway.
    assert _conf("on_track", _conf_ar(), _conf_seasons(4), rain_flag=None)[0] == 1.0

    # Only the latest season is missing rain: the latest-scope gate fails.
    ar = _result(seasons=[
        _season(2022, rain=False),
        _season(2023, rain=False),
        _season(2024, rain_present=False),
    ])
    v = run_verdict(ar, AuditConfig())
    assert v["state"] == "needs_field_verification"
    assert _trace(v, "P1_no_rain_confounding")["value"]["gate"] is None
    assert any("rainfall could not be assessed" in r for r in v["reasons"])
    assert any(
        "latest complete season" in x and "cannot be assessed" in x
        for x in v["limitations"]
    )


def test_concern_2_canopy_gain_check_passes_by_default_under_review():
    """CURRENT BEHAVIOUR UNDER REVIEW (concern 2).

    ``verdict.py:913-918`` unconditionally appends a ``P1_canopy_cover_gain``
    trace entry with ``passed=True`` and never adds a failing reason, even
    though no cover fractions are read from ``audit_result``.  A canopy_closure
    result therefore passes P1.8 by default.  This test pins the current
    behaviour only; it is NOT an assertion that the check is meaningful.
    """
    ar = _result(
        seasons=[
            _season(2022, phase_mode="canopy_closure"),
            _season(2023, phase_mode="canopy_closure"),
            _season(2024, phase_mode="canopy_closure"),
        ],
        phase_mode="canopy_closure",
    )
    # No cover fractions or cover CSV are present anywhere in the result.
    v = run_verdict(ar, AuditConfig())
    assert v["phase_mode"] == "canopy_closure"
    check = _trace(v, "P1_canopy_cover_gain")
    assert check["passed"] is True
    assert "deferred to cover_fractions.csv" in check["reason"]
    assert v["state"] == "on_track"
    assert not any("cover" in r.lower() for r in v["reasons"])

    # Greening mode does not even emit the check.
    v_greening = run_verdict(_result(), AuditConfig())
    assert not any(
        t["check"] == "P1_canopy_cover_gain" for t in v_greening["decision_trace"]
    )

    # Unknown phase_mode values fall back to greening_trajectory.
    ar = _result(
        seasons=[
            _season(2022, phase_mode="not_a_phase_mode"),
            _season(2023, phase_mode="not_a_phase_mode"),
            _season(2024, phase_mode="not_a_phase_mode"),
        ],
        phase_mode="not_a_phase_mode",
    )
    v_unknown = run_verdict(ar, AuditConfig())
    assert v_unknown["phase_mode"] == "greening_trajectory"
    assert not any(
        t["check"] == "P1_canopy_cover_gain" for t in v_unknown["decision_trace"]
    )
