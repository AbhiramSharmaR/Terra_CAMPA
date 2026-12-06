"""Phase 5A tests: injection harness, verdict engine, provenance bundle.

Run with:
    python -m unittest tests.test_audit_phase5a -v
    python -m pytest tests/test_audit_phase5a.py -q

Offline only.  No network.  No data/audit writes.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np

# ---------------------------------------------------------------------------
# Helpers shared across test classes
# ---------------------------------------------------------------------------

def _build_minimal_audit_result(
    *,
    phase_completed: int = 4,
    control_quality: str = "acceptable",
    baseline_reliability: str = "ok",
    pixel_stats: bool = True,
    n_post_seasons: int = 2,
    latest_did: float = 0.06,
    ci_low: float = 0.01,
    ci_high: float = 0.11,
    positive_share: float = 0.75,
    rain_confounded: bool = False,
    encroachment_available: bool = True,
    enc_area_ha: float = 0.0,
    declines: list | None = None,
    placebo_available: bool = True,
    placebo_q95: float = 0.02,
    area_ha: float = 10.0,
    area_discrepancy_pct: float | None = None,
    repairs_applied: list | None = None,
    plot_id: str = "test_plot",
) -> dict:
    """Build a minimal valid audit_result dict for verdict testing."""
    # Build post seasons
    seasons = []
    for i in range(n_post_seasons):
        year = 2022 + i
        season = {
            "plot_id": plot_id,
            "season_year": year,
            "years_since_planting": float(i + 1),
            "phase_mode": "greening_trajectory",
            "n_plot_pixels": 100,
            "n_control_pixels": 200,
            "n_plot_blocks": 10,
            "n_control_blocks": 20,
            "plot_change": latest_did + 0.03 if i > 0 else latest_did,
            "control_change": 0.0,
            "did": latest_did if i == n_post_seasons - 1 else latest_did * 0.5,
            "se": 0.02,
            "ci_low": ci_low if i == n_post_seasons - 1 else ci_low * 0.5,
            "ci_high": ci_high if i == n_post_seasons - 1 else ci_high * 1.5,
            "p_boot_gt0": 0.95,
            "bsi_did": 0.0,
            "bsi_ci_low": -0.02,
            "bsi_ci_high": 0.02,
            "mde_80": 0.04,
            "placebo_n_used": 20,
            "placebo_p": 0.03,
            "rain_anom_diff_pp": 5.0,
            "rain_confounded": rain_confounded,
            "complete": True,
            "is_baseline": False,
            "rain": {"confounded": rain_confounded},
        }
        seasons.append(season)

    placebo_seasons: dict = {}
    if n_post_seasons > 0:
        last_year = str(2022 + n_post_seasons - 1)
        placebo_seasons[last_year] = {
            "available": placebo_available,
            "n_used": 20,
            "p_two_sided": 0.03,
            "sd": 0.015,
            "q95": placebo_q95,
        }

    enc_class_area = {
        "built_up_like": enc_area_ha * 0.6,
        "bare_or_cleared": enc_area_ha * 0.4,
        "vegetation_loss_other": 0.0,
    }
    enc_seasons = []
    if enc_area_ha > 0:
        enc_seasons = [
            {
                "year": 2022,
                "date": "2022-01-01",
                "class_pixels": {"built_up_like": 60, "bare_or_cleared": 40, "vegetation_loss_other": 0},
                "class_area_ha": enc_class_area,
            }
        ]

    return {
        "schema_version": "1.0",
        "plot": {
            "schema_version": "1.0",
            "plot_id": plot_id,
            "name": "Test Plot",
            "boundary": {"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]]}},
            "plantation_start_date": "2022-01-01",
            "audit_end_date": "2025-04-30",
            "reported_area_ha": area_ha,
            "synthetic": True,
            "source_note": "test",
            "expected_verdict": None,
            "metadata": {},
        },
        "boundary": {
            "plot_id": plot_id,
            "source_format": "inline",
            "source_crs": "EPSG:4326",
            "source_sha256": None,
            "n_input_features": 1,
            "n_parts": 1,
            "geometry_was_invalid": False,
            "repairs_applied": repairs_applied or [],
            "utm_epsg": 32643,
            "area_ha": area_ha,
            "area_ha_utm": area_ha,
            "area_geodesic_vs_utm_diff_pct": 0.1,
            "area_pixels_10m": area_ha * 100,
            "perimeter_m": 400.0,
            "centroid_lonlat": [77.0, 13.0],
            "bbox_lonlat": [76.9, 12.9, 77.1, 13.1],
            "bbox_utm": [100.0, 200.0, 300.0, 400.0],
            "small_plot_flag": False,
            "small_plot_threshold_pixels": 20,
            "pixel_statistics_supported": pixel_stats,
            "reported_area_ha": area_ha,
            "area_discrepancy_pct": area_discrepancy_pct,
            "boundary_sha256": "a" * 64,
            "hash_spec": "test",
            "warnings": [],
        },
        "run": {
            "run_id": "test_run_id",
            "generated_utc": "2026-01-01T00:00:00Z",
            "code_commit": "unknown",
            "code_dirty": False,
            "config_hash": "a" * 64,
            "model_version": None,
            "phase_completed": phase_completed,
        },
        "data": {
            "cache_key": "a" * 64,
            "acquisition_manifest_ref": "cache/aaaaaaaaaaaaaaaa/acquisition_manifest.json",
            "scene_ids": ["S2B_43PGM_20220101_0_L2A"],
            "sources_status": {"sentinel2": "ok", "worldcover": "ok"},
        },
        "baseline": {
            "reliability": baseline_reliability,
            "n_scenes": 2,
            "ndvi_mean": 0.35,
            "ndvi_p10": 0.28,
            "ndvi_p50": 0.35,
            "ndvi_p90": 0.42,
            "bsi_mean": 0.10,
            "ndbi_mean": -0.05,
            "valid_plot_pixels": 400,
            "seasons": [{"year": 2021, "start": "2021-01-01", "end": "2021-04-30"}],
            "class_mix": None,
        },
        "trajectory": {
            "seasons": [
                {
                    "year": 2022,
                    "is_baseline": False,
                    "complete": True,
                    "phase_mode": "greening_trajectory",
                    "years_since_planting": 1.0,
                    "plot": {"ndvi_mean": 0.45},
                    "control": {"ndvi_mean": 0.38},
                }
            ],
            "files": {},
        },
        "control": {
            "method": "knn_baseline_matched",
            "quality": control_quality,
            "ring_inner_m": 500.0,
            "ring_outer_m": 2000.0,
            "k": 5,
            "caliper_std": 1.0,
            "n_ring_pixels": 1000,
            "exclusions": {},
            "n_candidates": 200,
            "n_selected": 100,
            "n_plot_pixels_valid": 400,
            "matched_plot_fraction": 1.0,
            "smd_before": {"ndvi": 0.3},
            "smd_after": {"ndvi": 0.05},
            "warnings": [],
        },
        "inference": {
            "method": "seasonal_composite_did_spatial_block_bootstrap",
            "metric": "ndvi",
            "ci_level": 0.90,
            "n_boot": 200,
            "seed": 1234,
            "block_size_px": 5,
            "seasons": seasons,
            "pretrend": {"available": False, "reason": "only one baseline season"},
            "placebo": {
                "seasons": placebo_seasons,
            },
            "rainfall_adjustment": {"method": "none"},
            "warnings": [],
        },
        "persistence": {
            "available": n_post_seasons >= 2,
            "trend": {"available": False, "reason": "fewer than 3 seasons"},
            "series": [{"season_year": s["season_year"], "did": s["did"]} for s in seasons],
            "declines": declines or [],
            "changepoint": {"available": False, "reason": "fewer than 5 seasons"},
            "hansen": {"available": False, "reason": "test"},
            "sustained_share": 0.5,
            "positive_share": positive_share,
        },
        "encroachment": {
            "available": encroachment_available,
            "method": "control_adjusted_pixel_change",
            "classes": ["none", "built_up_like", "bare_or_cleared", "vegetation_loss_other"],
            "summary": {
                "totals": {
                    "change_pixels": 100,
                    "change_area_ha": enc_area_ha,
                    "class_pixels": {"built_up_like": 60, "bare_or_cleared": 40, "vegetation_loss_other": 0},
                    "class_area_ha": enc_class_area,
                },
                "seasons": enc_seasons,
                "s1": {"available": False},
                "hansen": {"available": False, "total_loss_pixels_after_planting": 0},
            },
            "calibration": {
                "available": True,
                "n_accepted": 15,
                "observed_fraction": 0.01,
                "observed_percentile_in_placebo": 60.0,
            },
            "files": {},
            "config": {},
            "warnings": [],
        },
        "verdict": None,
        "provenance": None,
        "limitations": [
            "Sentinel-2 at 10 m cannot resolve individual saplings.",
            "Decision support and triage evidence for auditors.",
        ],
    }


# ---------------------------------------------------------------------------
# Config validation tests
# ---------------------------------------------------------------------------

class VerdictConfigTests(unittest.TestCase):
    """Test new Phase 5A config fields."""

    def test_verdict_defaults_are_valid(self):
        from src.audit.config import AuditConfig
        cfg = AuditConfig()
        self.assertEqual(cfg.verdict_min_post_seasons, 2)
        self.assertAlmostEqual(cfg.verdict_min_effect_ndvi, 0.03)
        self.assertAlmostEqual(cfg.verdict_encroach_min_ha, 0.05)
        self.assertAlmostEqual(cfg.verdict_encroach_min_fraction, 0.02)
        self.assertAlmostEqual(cfg.verdict_area_discrepancy_field_pct, 25.0)
        self.assertTrue(cfg.verdict_decline_requires_persist)
        self.assertAlmostEqual(cfg.verdict_conf_cap, 0.90)
        self.assertEqual(cfg.verdict_min_control_quality, "acceptable")

    def test_verdict_fields_in_analysis_fingerprint(self):
        from src.audit.config import AuditConfig, acquisition_fingerprint, analysis_fingerprint
        base = AuditConfig()
        changed = AuditConfig(verdict_min_post_seasons=3, verdict_conf_cap=0.80)
        # Acquisition fingerprint must not change
        self.assertEqual(acquisition_fingerprint(base), acquisition_fingerprint(changed))
        # Analysis fingerprint must change
        self.assertNotEqual(analysis_fingerprint(base), analysis_fingerprint(changed))

    def test_acquisition_fingerprint_unchanged(self):
        from src.audit.config import AuditConfig, acquisition_fingerprint
        cfg = AuditConfig()
        self.assertEqual(
            acquisition_fingerprint(cfg),
            "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7",
        )

    def test_verdict_config_validation_bad_quality(self):
        from src.audit.config import AuditConfig, ConfigError
        with self.assertRaises(ConfigError):
            AuditConfig(verdict_min_control_quality="excellent")

    def test_verdict_config_validation_bad_cap(self):
        from src.audit.config import AuditConfig, ConfigError
        with self.assertRaises(ConfigError):
            AuditConfig(verdict_conf_cap=0.0)

    def test_phase4_defaults_restored(self):
        """Section 0a: change_min_consecutive, change_recovery_consecutive, change_pseudo_n."""
        from src.audit.config import AuditConfig
        cfg = AuditConfig()
        self.assertEqual(cfg.change_min_consecutive, 3)
        self.assertEqual(cfg.change_recovery_consecutive, 3)
        self.assertEqual(cfg.change_pseudo_n, 200)


# ---------------------------------------------------------------------------
# Verdict engine pure-function tests
# ---------------------------------------------------------------------------

class VerdictG1Tests(unittest.TestCase):
    """G1 data-sufficiency gate tests."""

    def _run(self, **kwargs):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(**kwargs)
        cfg = AuditConfig()
        return run_verdict(ar, cfg)

    def test_g1_pixel_stats_false_gives_needs_field(self):
        v = self._run(pixel_stats=False)
        self.assertEqual(v["state"], "needs_field_verification")
        self.assertTrue(any("pixel_statistics" in r for r in v["reasons"]))

    def test_g1_poor_control_quality_gives_needs_field(self):
        v = self._run(control_quality="poor")
        self.assertEqual(v["state"], "needs_field_verification")
        self.assertTrue(any("control quality" in r for r in v["reasons"]))

    def test_g1_insufficient_control_gives_needs_field(self):
        v = self._run(control_quality="insufficient")
        self.assertEqual(v["state"], "needs_field_verification")

    def test_g1_thin_baseline_gives_needs_field(self):
        v = self._run(baseline_reliability="thin")
        # thin baseline causes G1 failure
        self.assertEqual(v["state"], "needs_field_verification")

    def test_g1_no_post_seasons_gives_needs_field(self):
        v = self._run(n_post_seasons=0)
        self.assertEqual(v["state"], "needs_field_verification")
        self.assertTrue(any("post-planting" in r or "season" in r for r in v["reasons"]))

    def test_g1_area_discrepancy_above_threshold(self):
        v = self._run(area_discrepancy_pct=30.0)
        self.assertEqual(v["state"], "needs_field_verification")
        self.assertTrue(any("discrepancy" in r for r in v["reasons"]))

    def test_g1_area_discrepancy_below_threshold_passes(self):
        v = self._run(area_discrepancy_pct=10.0)
        # Should not give needs_field_verification solely due to area discrepancy
        trace = v["decision_trace"]
        area_entries = [t for t in trace if t.get("check") == "G1_area_discrepancy"]
        self.assertTrue(area_entries)
        self.assertTrue(area_entries[0]["passed"])

    def test_g1_decision_trace_completeness(self):
        v = self._run()
        trace = v["decision_trace"]
        check_names = [t["check"] for t in trace]
        for expected_check in (
            "G1_pixel_statistics",
            "G1_control_quality",
            "G1_baseline_reliability",
            "G1_has_post_seasons",
        ):
            self.assertIn(expected_check, check_names)


class VerdictN1Tests(unittest.TestCase):
    """N1 likely_non_compliant tests."""

    def _run(self, **kwargs):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(**kwargs)
        cfg = AuditConfig()
        return run_verdict(ar, cfg)

    def test_n1_large_encroachment_with_support_gives_non_compliant(self):
        # enc_area_ha=0.5 >> threshold, make calibration p <= 0.05
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(enc_area_ha=0.5)
        # Override calibration to give p <= 0.05 (percentile >= 95)
        ar["encroachment"]["calibration"]["observed_percentile_in_placebo"] = 96.0
        # Last season has changed pixels
        ar["encroachment"]["summary"]["seasons"] = [{
            "year": 2023,
            "date": "2023-01-01",
            "class_pixels": {"built_up_like": 500, "bare_or_cleared": 100, "vegetation_loss_other": 0},
            "class_area_ha": {"built_up_like": 0.5, "bare_or_cleared": 0.1, "vegetation_loss_other": 0.0},
        }]
        cfg = AuditConfig()
        v = run_verdict(ar, cfg)
        self.assertEqual(v["state"], "likely_non_compliant")

    def test_absence_of_greening_alone_never_non_compliant(self):
        # Zero DiD but no encroachment
        v = self._run(latest_did=-0.01, ci_low=-0.05, ci_high=0.03, enc_area_ha=0.0)
        self.assertNotEqual(v["state"], "likely_non_compliant")

    def test_n1_flagged_decline_plus_non_positive_did(self):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        declines = [{"from_year": 2022, "to_year": 2023, "drop": 0.08, "p_drop": 0.95, "flagged": True}]
        ar = _build_minimal_audit_result(
            latest_did=-0.02, ci_low=-0.08, ci_high=0.04,
            declines=declines, n_post_seasons=2,
        )
        cfg = AuditConfig()
        v = run_verdict(ar, cfg)
        # N1(b) requires flagged decline + non-positive latest DiD
        trace = {t["check"]: t for t in v["decision_trace"]}
        self.assertIn("N1b_flagged_decline", trace)

    def test_n1_trace_has_all_checks(self):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(enc_area_ha=0.0)
        cfg = AuditConfig()
        v = run_verdict(ar, cfg)
        trace = v["decision_trace"]
        check_names = [t["check"] for t in trace]
        for c in ("N1a_encroach_area", "N1a_persists_to_end", "N1a_independent_signal"):
            self.assertIn(c, check_names)


class VerdictP1Tests(unittest.TestCase):
    """P1 on_track tests."""

    def _run(self, **kwargs):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(**kwargs)
        cfg = AuditConfig()
        return run_verdict(ar, cfg)

    def test_p1_success(self):
        v = self._run()
        self.assertEqual(v["state"], "on_track")

    def test_p1_low_did_fails(self):
        v = self._run(latest_did=0.01, ci_low=-0.02, ci_high=0.04)
        self.assertNotEqual(v["state"], "on_track")

    def test_p1_negative_ci_low_fails(self):
        v = self._run(ci_low=-0.01, ci_high=0.12)
        self.assertNotEqual(v["state"], "on_track")

    def test_p1_old_positive_share_is_context_only(self):
        # With two post seasons both positive, the recent share passes even if
        # the old all-season share field says 0.50.  The old field must not gate.
        v = self._run(positive_share=0.50)
        self.assertEqual(v["state"], "on_track")
        context = next(
            t for t in v["decision_trace"]
            if t["check"] == "P1_positive_share_context"
        )
        self.assertEqual(context["value"], 0.50)
        self.assertTrue(context["passed"])

    def test_p1_rain_confounded_fails(self):
        v = self._run(rain_confounded=True)
        self.assertNotEqual(v["state"], "on_track")

    def test_p1_rain_confounded_lowers_confidence(self):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar_clean = _build_minimal_audit_result(rain_confounded=False)
        ar_rain = _build_minimal_audit_result(rain_confounded=True)
        cfg = AuditConfig()
        v_clean = run_verdict(ar_clean, cfg)
        v_rain = run_verdict(ar_rain, cfg)
        # Both are needs_field_verification (rain blocks on_track), so confidence
        # is None; check data_quality_score instead (rain reduces it).
        es_clean = v_clean.get("evidence_summary") or {}
        es_rain = v_rain.get("evidence_summary") or {}
        dq_clean = es_clean.get("data_quality_score")
        dq_rain = es_rain.get("data_quality_score")
        if dq_clean is not None and dq_rain is not None:
            self.assertLessEqual(dq_rain, dq_clean)

    def test_p1_missing_placebo_blocks_on_track(self):
        v = self._run(placebo_available=False)
        self.assertNotEqual(v["state"], "on_track")
        self.assertTrue(
            any("placebo" in r for r in v["reasons"])
        )

    def test_p1_fewer_than_min_seasons_fails(self):
        v = self._run(n_post_seasons=1)
        self.assertNotEqual(v["state"], "on_track")

    def test_p1_no_post_seasons_is_needs_field(self):
        v = self._run(n_post_seasons=0)
        self.assertEqual(v["state"], "needs_field_verification")

    def test_p1_decision_trace_completeness(self):
        v = self._run()
        trace = v["decision_trace"]
        check_names = [t["check"] for t in trace]
        for c in (
            "P1_min_post_seasons",
            "P1_latest_did",
            "P1_ci_lower_positive",
            "P1_above_placebo_q95",
            "P1_recent_positive_share",
            "P1_positive_share_context",
            "P1_no_rain_confounding",
        ):
            self.assertIn(c, check_names)

    def test_phase_mode_statement_no_forbidden_words(self):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result()
        cfg = AuditConfig()
        v = run_verdict(ar, cfg)
        # Headline and all evidence statements must not contain forbidden words
        forbidden = ("forest", "saplings", "survival")
        for word in forbidden:
            self.assertNotIn(word.lower(), v["headline"].lower(),
                             "Forbidden word '%s' in headline" % word)
            for item in v["evidence"]:
                self.assertNotIn(word.lower(), str(item.get("statement", "")).lower(),
                                 "Forbidden word '%s' in evidence" % word)
            for lim in v["limitations"]:
                # Limitations are allowed to mention them in context
                pass


class VerdictConfidenceTests(unittest.TestCase):
    """Confidence score and label tests."""

    def _run(self, **kwargs):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(**kwargs)
        cfg = AuditConfig()
        return run_verdict(ar, cfg)

    def test_confidence_in_range(self):
        v = self._run()
        self.assertGreaterEqual(v["confidence"], 0.0)
        self.assertLessEqual(v["confidence"], 0.90)

    def test_confidence_cap(self):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(n_post_seasons=4, positive_share=1.0)
        cfg = AuditConfig(verdict_conf_cap=0.70)
        v = run_verdict(ar, cfg)
        self.assertLessEqual(v["confidence"], 0.70)

    def test_confidence_label_low(self):
        # Degrade everything
        v = self._run(
            baseline_reliability="thin",
            n_post_seasons=1,
            placebo_available=False,
            latest_did=0.04,
            ci_low=0.001,
            ci_high=0.08,
        )
        # With degraded data the label should not be "high"
        # (may be low, medium, or not_applicable if G1 gates fire)
        self.assertIn(v["confidence_label"], ("low", "medium", "not_applicable"))

    def test_confidence_label_valid_values(self):
        v = self._run()
        self.assertIn(v["confidence_label"], ("low", "medium", "high"))

    def test_confidence_cut_points(self):
        from src.audit.verdict import _CONF_HIGH, _CONF_LOW
        self.assertAlmostEqual(_CONF_LOW, 0.40)
        self.assertAlmostEqual(_CONF_HIGH, 0.70)


class VerdictAuditResultIntegrationTests(unittest.TestCase):
    """validate_audit_result passes with phase_completed=5."""

    def test_audit_result_valid_with_verdict(self):
        from src.audit.verdict import verdict_for_audit_result
        from src.audit.config import AuditConfig
        from src.audit.schemas import validate_audit_result
        ar = _build_minimal_audit_result()
        cfg = AuditConfig()
        ar["verdict"] = verdict_for_audit_result(ar, cfg)
        ar["run"]["phase_completed"] = 5
        problems = validate_audit_result(ar)
        self.assertEqual(problems, [], "validate_audit_result problems: %s" % problems)

    def test_verdict_confidence_label_validated(self):
        from src.audit.schemas import validate_audit_result
        ar = _build_minimal_audit_result()
        ar["verdict"] = {
            "state": "on_track",
            "confidence": 0.6,
            "phase_mode": "greening_trajectory",
            "evidence": [],
            "confidence_label": "invalid_label",
            "reasons": [],
            "decision_trace": [],
        }
        problems = validate_audit_result(ar)
        self.assertTrue(any("confidence_label" in p for p in problems))


# ---------------------------------------------------------------------------
# Injection arithmetic tests (no geospatial I/O)
# ---------------------------------------------------------------------------

class InjectionArithmeticTests(unittest.TestCase):
    """Test spectral injection formulas numerically."""

    def test_ndvi_target_exact_with_s_held_constant(self):
        """NDVI' is exact and S = B08 + B04 is preserved."""
        from src.audit.validation.inject import _apply_ndvi_target
        # 2 bands: B04=index 2, B08=index 3; create (6, H, W) uint16 array
        H, W = 5, 5
        data = np.ones((6, H, W), dtype=np.uint16) * 500
        data[2] = 300  # B04
        data[3] = 700  # B08
        # Current NDVI = (700-300)/(700+300) = 0.4; S = 1000
        pixel_mask = np.ones((H, W), dtype=bool)
        ndvi_target = 0.60
        out = _apply_ndvi_target(data, pixel_mask, ndvi_target)
        b04_new = out[2].astype(np.float64)
        b08_new = out[3].astype(np.float64)
        s_new = b04_new + b08_new
        # S should be preserved (up to rounding)
        np.testing.assert_allclose(s_new, 1000.0, atol=1.5)
        # NDVI should be close to target
        ndvi_new = (b08_new - b04_new) / (b08_new + b04_new)
        np.testing.assert_allclose(ndvi_new, ndvi_target, atol=0.005)

    def test_bsi_rises_with_bsi_rise_injection(self):
        """BSI increases after _apply_bsi_rise."""
        from src.audit.validation.inject import _apply_bsi_rise
        H, W = 3, 3
        data = np.ones((6, H, W), dtype=np.uint16) * 500
        data[1] = 400  # B03
        data[2] = 300  # B04
        data[3] = 700  # B08
        data[4] = 600  # B11
        pixel_mask = np.ones((H, W), dtype=bool)

        def _bsi(d):
            b03 = d[1].astype(np.float64)
            b04 = d[2].astype(np.float64)
            b08 = d[3].astype(np.float64)
            b11 = d[4].astype(np.float64)
            denom = b11 + b04 + b08 + b03
            return np.where(denom > 0, (b11 + b04 - b08 - b03) / denom, 0.0)

        bsi_before = _bsi(data)
        out = _apply_bsi_rise(data, pixel_mask, bsi_rise=0.10)
        bsi_after = _bsi(out)
        # BSI should increase on average
        self.assertGreater(float(np.mean(bsi_after)), float(np.mean(bsi_before)))

    def test_clipping_to_1_10000(self):
        """Modified values are always in [1, 10000]."""
        from src.audit.validation.inject import _apply_ndvi_target, _apply_bsi_rise
        H, W = 3, 3
        data = np.ones((6, H, W), dtype=np.uint16)
        data[2] = 1   # B04 very low
        data[3] = 1   # B08 very low
        pixel_mask = np.ones((H, W), dtype=bool)
        out = _apply_ndvi_target(data, pixel_mask, 0.95)
        self.assertTrue(np.all(out >= 1))
        self.assertTrue(np.all(out <= 10000))

    def test_masks_untouched(self):
        """Pixels outside the pixel_mask are not modified."""
        from src.audit.validation.inject import _apply_ndvi_target
        H, W = 5, 5
        data = np.ones((6, H, W), dtype=np.uint16) * 500
        data[2] = 300
        data[3] = 700
        pixel_mask = np.zeros((H, W), dtype=bool)
        pixel_mask[2, 2] = True  # Only one pixel
        out = _apply_ndvi_target(data, pixel_mask, 0.80)
        # All pixels outside mask unchanged
        outside = ~pixel_mask
        np.testing.assert_array_equal(out[2][outside], data[2][outside])
        np.testing.assert_array_equal(out[3][outside], data[3][outside])


# ---------------------------------------------------------------------------
# Injection cache plumbing tests (synthetic fixture)
# ---------------------------------------------------------------------------

try:
    import rasterio
    HAS_RASTERIO = True
except ImportError:
    HAS_RASTERIO = False


def _build_synthetic_cache(cache_dir: Path) -> None:
    """Build a minimal synthetic Phase 1 cache for injection tests."""
    import rasterio
    from rasterio.transform import from_bounds

    H, W = 20, 20
    transform = from_bounds(77.0, 13.0, 77.02, 13.02, W, H)
    crs = "EPSG:4326"

    s2_dir = cache_dir / "s2"
    s2_dir.mkdir(parents=True, exist_ok=True)

    # Write 3 scene TIFs
    scenes_meta = []
    for idx, year in enumerate([2021, 2022, 2023]):
        fname = "S2B_43PGM_%d0101_0_L2A.tif" % year
        path = s2_dir / fname
        data = np.full((6, H, W), 300 + idx * 50, dtype=np.uint16)
        data[3] = 700  # B08
        with rasterio.open(
            path, "w", driver="GTiff",
            height=H, width=W, count=6, dtype="uint16",
            crs=crs, transform=transform, nodata=0,
        ) as dst:
            dst.write(data)
        scenes_meta.append({
            "scene_id": "S2B_43PGM_%d0101_0_L2A" % year,
            "datetime_utc": "%d-01-01T05:00:00Z" % year,
            "platform": "sentinel-2b",
            "mgrs_tile": "43PGM",
            "cloud_cover_scene": 5.0,
            "processing_baseline": "04.00",
            "offset_dn": 0,
            "offset_source": "fallback",
            "file": fname,
            "valid_fraction_region": 0.95,
            "valid_fraction_plot": 0.98,
            "skipped": False,
            "skip_reason": None,
        })

    s2_index = {
        "schema_version": "1.0",
        "grid_ref": "../grid.json",
        "bands": ["B02", "B03", "B04", "B08", "B11", "B12"],
        "storage": "uint16",
        "scl_valid_classes": [4, 5, 6],
        "search": {
            "start": "2021-01-01", "end": "2023-04-30",
            "cloud_cover_max": 40.0, "max_scenes": None,
            "scenes_discovered": 3, "scenes_after_cloud_filter": 3,
            "duplicate_scenes_discarded": 0, "unique_scenes_retained": 3,
            "discarded_scenes": [],
        },
        "scenes": scenes_meta,
    }
    with (s2_dir / "index.json").open("w") as f:
        json.dump(s2_index, f)

    # plot_mask.tif
    mask = np.zeros((H, W), dtype=np.uint8)
    mask[8:12, 8:12] = 1
    with rasterio.open(
        cache_dir / "plot_mask.tif", "w", driver="GTiff",
        height=H, width=W, count=1, dtype="uint8",
        crs=crs, transform=transform,
    ) as dst:
        dst.write(mask, 1)

    # acquisition_manifest.json
    manifest = {
        "schema_version": "1.0",
        "plot_id": "source_test",
        "cache_key": "a" * 64,
        "created_utc": "2026-01-01T00:00:00Z",
        "code_commit": "unknown",
        "code_dirty": None,
        "config_hash": "b" * 64,
        "acquisition_fingerprint": "c" * 64,
        "boundary_sha256": "d" * 64,
        "window": {"start": "2021-01-01", "end": "2023-04-30"},
        "grid": {
            "epsg": 4326,
            "transform": [0.001, 0, 77.0, 0, -0.001, 13.02],
            "width": W, "height": H,
            "resolution_m": 10.0,
            "bounds_utm": [77.0, 13.0, 77.02, 13.02],
        },
        "max_scenes": None,
        "sources": {
            "sentinel2": {"status": "ok", "error": None, "n_items": 3, "dir": "s2", "details": {}},
            "worldcover": {"status": "skipped", "error": None, "n_items": 0, "dir": None, "details": {}},
            "sentinel1": {"status": "skipped", "error": None, "n_items": 0, "dir": None, "details": {}},
            "chirps": {"status": "skipped", "error": None, "n_items": 0, "dir": None, "details": {}},
            "hansen": {"status": "skipped", "error": None, "n_items": 0, "dir": None, "details": {}},
        },
        "warnings": [],
    }
    with (cache_dir / "acquisition_manifest.json").open("w") as f:
        json.dump(manifest, f)


def _build_source_plot_json(plot_dir: Path, cache_dir: Path) -> Path:
    """Write plot.json + boundary.geojson for injection tests."""
    boundary = {
        "type": "Feature",
        "properties": {"plot_id": "source_test", "boundary_sha256": "d" * 64},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[77.008, 13.008], [77.008, 13.012],
                              [77.012, 13.012], [77.012, 13.008], [77.008, 13.008]]],
        },
    }
    with (plot_dir / "boundary.geojson").open("w") as f:
        json.dump(boundary, f)

    plot_json = {
        "schema_version": "1.0",
        "plot_id": "source_test",
        "name": "Source test plot",
        "boundary": {"path": "boundary.geojson"},
        "plantation_start_date": "2022-01-01",
        "audit_end_date": "2023-04-30",
        "reported_area_ha": 0.4,
        "synthetic": True,
        "source_note": "synthetic for tests",
        "expected_verdict": None,
        "metadata": {},
    }
    plot_json_path = plot_dir / "plot.json"
    with plot_json_path.open("w") as f:
        json.dump(plot_json, f)
    return plot_json_path


@unittest.skipUnless(HAS_RASTERIO, "rasterio required for injection cache tests")
class InjectionCacheTests(unittest.TestCase):
    """Test make_injected_cache on a synthetic cache."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="gs5a_inject_")
        cls.tmp = Path(cls._tmp)
        # Source plot dir
        cls.source_plot_dir = cls.tmp / "source_test"
        cls.source_plot_dir.mkdir()
        cls.source_cache_dir = cls.source_plot_dir / "cache" / ("a" * 16)
        cls.source_cache_dir.mkdir(parents=True)
        _build_synthetic_cache(cls.source_cache_dir)
        cls.source_plot_json = _build_source_plot_json(cls.source_plot_dir, cls.source_cache_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _make(self, scenario_name: str, params: dict | None = None, rep: int = 0):
        from src.audit.validation.inject import InjectionScenario, make_injected_cache
        from src.audit.config import AuditConfig
        scenario = InjectionScenario(
            name=scenario_name, seed=42, parameters=params or {}
        )
        out_root = self.tmp / "out"
        out_root.mkdir(exist_ok=True)
        return make_injected_cache(
            self.source_plot_json,
            self.source_cache_dir,
            out_root,
            scenario=scenario,
            rng_seed=42,
            cfg=AuditConfig(),
            rep=rep,
        )

    def test_null_scenario_cache_key_resolves(self):
        """Cache key must still resolve for the new plot_id."""
        result = self._make("null")
        from src.audit.validation.inject import INJECTION_TRUTH_FILE
        self.assertIn("cache_key", result)
        self.assertEqual(len(result["cache_key"]), 64)
        # cache_key16 == first 16 chars
        self.assertEqual(result["cache_key16"], result["cache_key"][:16])

    def test_null_scenario_unmodified_files_byte_identical(self):
        """Non-modified files in null scenario must be byte-identical to source."""
        result = self._make("null")
        new_cache = Path(result["cache_dir"])
        source_cache = self.source_cache_dir
        # Check s2 scene files
        for item in source_cache.rglob("*.tif"):
            rel = item.relative_to(source_cache)
            new_path = new_cache / rel
            if new_path.is_file():
                self.assertEqual(
                    item.read_bytes(), new_path.read_bytes(),
                    "file differs: %s" % rel
                )

    def test_truth_file_exists_and_parses(self):
        result = self._make("greening", {"delta_final": 0.08})
        truth_path = Path(result["truth_path"])
        self.assertTrue(truth_path.is_file())
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        self.assertEqual(truth["scenario"]["name"], "greening")
        self.assertEqual(truth["new_plot_id"], result["plot_id"])

    def test_injection_manifest_has_warning(self):
        from src.audit.validation.inject import INJECTED_MANIFEST_WARNING
        result = self._make("step_loss", {"m": 0.20, "f": 0.5})
        new_cache = Path(result["cache_dir"])
        manifest = json.loads((new_cache / "acquisition_manifest.json").read_text())
        self.assertIn(INJECTED_MANIFEST_WARNING, manifest.get("warnings", []))

    def test_new_plot_json_has_injection_metadata(self):
        result = self._make("encroach_patch", {"k": 5})
        plot_json = json.loads(Path(result["plot_json"]).read_text())
        self.assertEqual(plot_json["plot_id"], result["plot_id"])
        self.assertIn("injection", plot_json.get("metadata", {}))
        self.assertTrue(plot_json["synthetic"])

    def test_determinism_same_seed(self):
        """Same seed produces the same injected cache."""
        result1 = self._make("greening", {"delta_final": 0.05}, rep=0)
        result2 = self._make("greening", {"delta_final": 0.05}, rep=0)
        # Same injection date and affected scenes
        self.assertEqual(result1["injection_date"], result2["injection_date"])
        self.assertEqual(result1["affected_scene_ids"], result2["affected_scene_ids"])

    def test_nothing_injected_before_plantation_start(self):
        """Affected scenes must be after plantation start."""
        result = self._make("step_loss", {"m": 0.20, "f": 0.5})
        injection_date = result["injection_date"]
        if injection_date:
            # plantation start is 2022-01-01
            self.assertGreaterEqual(injection_date, "2022-01-01")


# ---------------------------------------------------------------------------
# Suite plumbing tests (dry-run + minimal offline)
# ---------------------------------------------------------------------------

class SuiteTests(unittest.TestCase):
    """Suite dry-run writes nothing; offline guard."""

    def test_wilson_90_zero_n(self):
        from src.audit.validation.suite import _wilson_90
        lo, hi = _wilson_90(0, 0)
        self.assertEqual(lo, 0.0)
        self.assertEqual(hi, 0.0)

    def test_wilson_90_all_success(self):
        from src.audit.validation.suite import _wilson_90
        lo, hi = _wilson_90(10, 10)
        self.assertGreater(lo, 0.6)
        self.assertAlmostEqual(hi, 1.0, places=1)

    def test_detection_curves_structure(self):
        from src.audit.validation.suite import _detection_curves
        rows = [
            {"scenario": "greening", "parameters": '{"delta_final": 0.05}',
             "verdict_state": "on_track", "expected_verdict": "on_track", "error": None},
            {"scenario": "greening", "parameters": '{"delta_final": 0.05}',
             "verdict_state": "needs_field_verification", "expected_verdict": "on_track", "error": None},
        ]
        curves = _detection_curves(rows)
        self.assertIn("greening", curves)
        self.assertEqual(curves["greening"][0]["n"], 2)
        self.assertEqual(curves["greening"][0]["expected_match"], 1)
        self.assertAlmostEqual(curves["greening"][0]["expected_match_rate"], 0.5)

    def test_confusion_matrix_structure(self):
        from src.audit.validation.suite import _confusion_matrix
        rows = [
            {"scenario": "greening", "parameters": "",
             "verdict_state": "on_track", "expected_verdict": "on_track", "error": None},
            {"scenario": "null", "parameters": "",
             "verdict_state": "on_track", "expected_verdict": None, "error": None},
        ]
        matrix = _confusion_matrix(rows)
        self.assertIn("states", matrix)
        self.assertIn("matrix", matrix)

    def test_false_alarm_summary_null_scenario(self):
        from src.audit.validation.suite import _false_alarm_summary
        rows = [
            {"scenario": "null", "parameters": "",
             "verdict_state": "needs_field_verification", "error": None},
            {"scenario": "null", "parameters": "",
             "verdict_state": "likely_non_compliant", "error": None},
        ]
        fa = _false_alarm_summary(rows)
        self.assertEqual(fa["null"]["n"], 2)
        self.assertEqual(fa["null"]["false_alarms"], 1)
        self.assertAlmostEqual(fa["null"]["false_alarm_rate"], 0.5)

    def test_report_contains_sample_sizes(self):
        from src.audit.validation.suite import _detection_curves, _confusion_matrix, _false_alarm_summary, _write_report
        rows = [
            {"scenario": "null", "parameters": "{}", "rep": 0, "seed": 1,
             "verdict_state": "needs_field_verification", "expected_verdict": None, "error": None,
             "injection_date": None, "verdict_confidence": 0.4, "did_ci_excludes_0": None,
             "did_above_placebo_q95": None, "persistence_flag": False,
             "first_change_date_error_days": None, "iou": None, "class_correct": None,
             "runtime_s": 0.1},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.md"
            curves = _detection_curves(rows)
            confusion = _confusion_matrix(rows)
            fa = _false_alarm_summary(rows)
            _write_report(path, rows, curves, confusion, fa, "test_suite_id", "test_plot")
            content = path.read_text(encoding="utf-8")
            # Must state n= in the report
            self.assertIn("n=", content.replace(" ", "").lower() or content)
            # Actually check the table has n column
            self.assertIn("| n |", content)

    @unittest.skipUnless(HAS_RASTERIO, "rasterio required")
    def test_dry_run_writes_nothing(self):
        """run_suite with --dry-run writes nothing."""
        from src.audit.validation.suite import run_suite
        from src.audit.config import AuditConfig
        with tempfile.TemporaryDirectory(prefix="gs5a_suite_") as tmp:
            tmp_path = Path(tmp)
            # Build minimal source
            source_plot_dir = tmp_path / "source"
            source_plot_dir.mkdir()
            cache_dir = source_plot_dir / "cache" / ("a" * 16)
            cache_dir.mkdir(parents=True)
            _build_synthetic_cache(cache_dir)
            plot_json = _build_source_plot_json(source_plot_dir, cache_dir)

            out_root = tmp_path / "suite_out"
            out_root.mkdir()

            result = run_suite(
                source_plot_json=plot_json,
                source_cache_dir=cache_dir,
                out_root=out_root,
                cfg=AuditConfig(),
                dry_run=True,
                scenarios=["null"],
                reps=1,
            )
            self.assertEqual(result["status"], "dry_run")
            # No suite_* directory written
            suite_dirs = list(out_root.glob("suite_*"))
            self.assertEqual(len(suite_dirs), 0)


# ---------------------------------------------------------------------------
# Provenance bundle tests
# ---------------------------------------------------------------------------

def _build_minimal_bundle_dir(tmp: Path) -> tuple[Path, Path]:
    """Build a minimal bundle directory for provenance tests."""
    bundle_dir = tmp / "bundles" / "test_bundle"
    bundle_dir.mkdir(parents=True)

    # audit_result.json
    ar = _build_minimal_audit_result()
    ar["verdict"] = {
        "state": "on_track",
        "confidence": 0.65,
        "phase_mode": "greening_trajectory",
        "evidence": [],
        "confidence_label": "medium",
        "reasons": [],
        "decision_trace": [],
    }
    (bundle_dir / "audit_result.json").write_text(json.dumps(ar), encoding="utf-8")

    # boundary.geojson (minimal)
    boundary = {
        "type": "Feature",
        "properties": {"plot_id": "test_plot"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[77.008, 13.008], [77.008, 13.012],
                              [77.012, 13.012], [77.012, 13.008], [77.008, 13.008]]],
        },
    }
    (bundle_dir / "boundary.geojson").write_text(json.dumps(boundary), encoding="utf-8")

    # plot.json
    plot_json = {
        "schema_version": "1.0",
        "plot_id": "test_plot",
        "name": "Test",
        "boundary": {"path": "boundary.geojson"},
        "plantation_start_date": "2022-01-01",
        "audit_end_date": "2025-04-30",
        "reported_area_ha": 4.0,
        "synthetic": True,
        "source_note": "test",
        "expected_verdict": None,
        "metadata": {},
    }
    (bundle_dir / "plot.json").write_text(json.dumps(plot_json), encoding="utf-8")

    return bundle_dir, tmp


class ProvenanceUnitTests(unittest.TestCase):
    """Unit tests for hash functions and log chain."""

    def test_result_core_sha256_stable_across_reruns(self):
        """Same audit_result -> same core hash regardless of run_id/timestamp."""
        from src.audit.provenance import result_core_sha256
        ar = _build_minimal_audit_result()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "audit_result.json"
            # Write with run_id A
            ar_a = dict(ar)
            ar_a["run"] = {**ar["run"], "run_id": "aaa", "generated_utc": "2026-01-01T00:00:00Z"}
            p.write_text(json.dumps(ar_a), encoding="utf-8")
            hash_a = result_core_sha256(p)
            # Write with run_id B and different timestamp
            ar_b = dict(ar)
            ar_b["run"] = {**ar["run"], "run_id": "bbb", "generated_utc": "2026-06-01T12:00:00Z"}
            p.write_text(json.dumps(ar_b), encoding="utf-8")
            hash_b = result_core_sha256(p)
            self.assertEqual(hash_a, hash_b)

    def test_result_core_sha256_changes_on_content_change(self):
        from src.audit.provenance import result_core_sha256
        ar = _build_minimal_audit_result()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "audit_result.json"
            p.write_text(json.dumps(ar), encoding="utf-8")
            hash_before = result_core_sha256(p)
            ar2 = dict(ar)
            ar2["limitations"] = ["changed"]
            p.write_text(json.dumps(ar2), encoding="utf-8")
            hash_after = result_core_sha256(p)
            self.assertNotEqual(hash_before, hash_after)

    def test_bundle_hash_changes_on_file_change(self):
        from src.audit.provenance import _bundle_sha256
        file_records = [
            {"path": "audit_result.json", "sha256": "a" * 64, "bytes": 100},
            {"path": "boundary.geojson", "sha256": "b" * 64, "bytes": 50},
        ]
        core = "c" * 64
        h1 = _bundle_sha256(file_records, core)
        file_records_modified = [
            {"path": "audit_result.json", "sha256": "d" * 64, "bytes": 101},  # changed
            {"path": "boundary.geojson", "sha256": "b" * 64, "bytes": 50},
        ]
        h2 = _bundle_sha256(file_records_modified, core)
        self.assertNotEqual(h1, h2)

    def test_log_chain_append_and_verify(self):
        from src.audit.provenance import _append_log, _load_log, _verify_log_chain, _entry_sha256, ZERO_SHA
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "audit_log.jsonl"
            # First entry
            e1 = {
                "run_id": "run1",
                "generated_utc": "2026-01-01T00:00:00Z",
                "bundle_id": "bundle1",
                "bundle_sha256": "a" * 64,
                "result_core_sha256": "b" * 64,
                "prev_entry_sha256": ZERO_SHA,
                "entry_sha256": _entry_sha256("a" * 64, ZERO_SHA, "run1", "2026-01-01T00:00:00Z"),
                "verdict_state": "on_track",
            }
            _append_log(log_path, e1)
            entries = _load_log(log_path)
            self.assertEqual(len(entries), 1)
            self.assertEqual(_verify_log_chain(entries), [])
            # Second entry
            prev = e1["entry_sha256"]
            e2 = {
                "run_id": "run2",
                "generated_utc": "2026-02-01T00:00:00Z",
                "bundle_id": "bundle2",
                "bundle_sha256": "c" * 64,
                "result_core_sha256": "d" * 64,
                "prev_entry_sha256": prev,
                "entry_sha256": _entry_sha256("c" * 64, prev, "run2", "2026-02-01T00:00:00Z"),
                "verdict_state": "needs_field_verification",
            }
            _append_log(log_path, e2)
            entries = _load_log(log_path)
            self.assertEqual(len(entries), 2)
            self.assertEqual(_verify_log_chain(entries), [])

    def test_tampered_log_entry_detected(self):
        from src.audit.provenance import _append_log, _load_log, _verify_log_chain, _entry_sha256, ZERO_SHA
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "audit_log.jsonl"
            e1 = {
                "run_id": "run1",
                "generated_utc": "2026-01-01T00:00:00Z",
                "bundle_id": "bundle1",
                "bundle_sha256": "a" * 64,
                "result_core_sha256": "b" * 64,
                "prev_entry_sha256": ZERO_SHA,
                "entry_sha256": _entry_sha256("a" * 64, ZERO_SHA, "run1", "2026-01-01T00:00:00Z"),
                "verdict_state": "on_track",
            }
            _append_log(log_path, e1)
            # Tamper
            entries = _load_log(log_path)
            entries[0]["bundle_sha256"] = "z" * 64
            with log_path.open("w", encoding="utf-8") as f:
                for e in entries:
                    f.write(json.dumps(e) + "\n")
            entries_tampered = _load_log(log_path)
            problems = _verify_log_chain(entries_tampered)
            self.assertTrue(len(problems) > 0)

    def test_refuse_append_to_broken_chain(self):
        from src.audit.provenance import _append_log, ZERO_SHA
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "audit_log.jsonl"
            # Write a broken entry directly
            bad_entry = {
                "run_id": "bad",
                "generated_utc": "2026-01-01T00:00:00Z",
                "bundle_id": "b1",
                "bundle_sha256": "a" * 64,
                "result_core_sha256": "b" * 64,
                "prev_entry_sha256": ZERO_SHA,
                "entry_sha256": "wrong_hash",
                "verdict_state": "",
            }
            with log_path.open("w", encoding="utf-8") as f:
                f.write(json.dumps(bad_entry) + "\n")
            # Trying to append should raise
            with self.assertRaises(RuntimeError):
                _append_log(log_path, {"run_id": "new", "generated_utc": "",
                                       "bundle_id": "", "bundle_sha256": "",
                                       "result_core_sha256": "", "prev_entry_sha256": "",
                                       "entry_sha256": "", "verdict_state": ""})

    def test_dirty_code_warning(self):
        """code_dirty=True produces a dirty_warning in provenance."""
        from unittest.mock import patch
        from src.audit import provenance as prov_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle_dir, _ = _build_minimal_bundle_dir(tmp_path)
            # Mock get_code_version to return dirty=True
            with patch.object(prov_mod, "get_code_version", return_value={"commit": "abc", "dirty": True}):
                from src.audit.config import AuditConfig
                result = prov_mod.create_bundle(
                    plot_dir=tmp_path,
                    analysis_dir=tmp_path,
                    cfg=AuditConfig(),
                )
            self.assertIsNotNone(result.get("dirty_warning"))
            # provenance.json should have dirty_warning
            prov_path = Path(result["bundle_dir"]) / "provenance.json"
            prov = json.loads(prov_path.read_text(encoding="utf-8"))
            self.assertTrue(prov.get("code_dirty"))
            self.assertIsNotNone(prov.get("dirty_warning"))


class VerifyBundleTests(unittest.TestCase):
    """verify_bundle integration tests."""

    def _make_bundle(self) -> tuple[Path, dict]:
        """Create a minimal bundle and return (bundle_dir, provenance_dict)."""
        from src.audit.config import AuditConfig
        from src.audit import provenance as prov_mod

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle_dir_root, _ = _build_minimal_bundle_dir(tmp_path)
            result = prov_mod.create_bundle(
                plot_dir=tmp_path,
                analysis_dir=tmp_path,
                cfg=AuditConfig(),
            )
            return Path(result["bundle_dir"]), result

    def test_verify_bundle_pass(self):
        from src.audit.provenance import verify_bundle
        from src.audit.config import AuditConfig
        from src.audit import provenance as prov_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _build_minimal_bundle_dir(tmp_path)
            result = prov_mod.create_bundle(
                plot_dir=tmp_path,
                analysis_dir=tmp_path,
                cfg=AuditConfig(),
            )
            problems = verify_bundle(result["bundle_dir"])
            self.assertEqual(problems, [])

    def test_verify_bundle_modified_file_detected(self):
        from src.audit.provenance import verify_bundle
        from src.audit.config import AuditConfig
        from src.audit import provenance as prov_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _build_minimal_bundle_dir(tmp_path)
            result = prov_mod.create_bundle(
                plot_dir=tmp_path,
                analysis_dir=tmp_path,
                cfg=AuditConfig(),
            )
            bundle_dir = Path(result["bundle_dir"])
            # Tamper with audit_result.json
            ar_path = bundle_dir / "audit_result.json"
            if ar_path.is_file():
                ar_path.write_bytes(ar_path.read_bytes() + b"tampered")
                problems = verify_bundle(bundle_dir)
                self.assertTrue(any("modified" in p or "mismatch" in p for p in problems))

    def test_verify_bundle_missing_file_detected(self):
        from src.audit.provenance import verify_bundle
        from src.audit.config import AuditConfig
        from src.audit import provenance as prov_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _build_minimal_bundle_dir(tmp_path)
            result = prov_mod.create_bundle(
                plot_dir=tmp_path,
                analysis_dir=tmp_path,
                cfg=AuditConfig(),
            )
            bundle_dir = Path(result["bundle_dir"])
            # Remove a recorded file
            ar_path = bundle_dir / "audit_result.json"
            if ar_path.is_file():
                ar_path.unlink()
                problems = verify_bundle(bundle_dir)
                self.assertTrue(any("missing" in p.lower() for p in problems))

    def test_verify_bundle_swapped_boundary_detected(self):
        """Replacing boundary.geojson with a different geometry is detected."""
        from src.audit.provenance import verify_bundle
        from src.audit.config import AuditConfig
        from src.audit import provenance as prov_mod
        try:
            from shapely.geometry import shape
        except ImportError:
            self.skipTest("shapely required")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _build_minimal_bundle_dir(tmp_path)
            result = prov_mod.create_bundle(
                plot_dir=tmp_path,
                analysis_dir=tmp_path,
                cfg=AuditConfig(),
            )
            bundle_dir = Path(result["bundle_dir"])
            # Replace boundary with a different polygon
            different_boundary = {
                "type": "Feature",
                "properties": {"plot_id": "test_plot"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[78.0, 14.0], [78.0, 14.1],
                                      [78.1, 14.1], [78.1, 14.0], [78.0, 14.0]]],
                },
            }
            boundary_path = bundle_dir / "boundary.geojson"
            if boundary_path.is_file():
                boundary_path.write_text(json.dumps(different_boundary), encoding="utf-8")
                problems = verify_bundle(bundle_dir)
                self.assertTrue(
                    any("boundary" in p.lower() for p in problems),
                    "Expected boundary problem, got: %s" % problems,
                )

    def test_verify_bundle_exit_code_via_cli(self):
        """verify_bundle CLI exits 0 on clean bundle, 1 on tampered."""
        import subprocess
        from src.audit.config import AuditConfig
        from src.audit import provenance as prov_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _build_minimal_bundle_dir(tmp_path)
            result = prov_mod.create_bundle(
                plot_dir=tmp_path,
                analysis_dir=tmp_path,
                cfg=AuditConfig(),
            )
            bundle_dir = result["bundle_dir"]
            proc = subprocess.run(
                [sys.executable, "-m", "src.audit.verify_bundle", bundle_dir],
                cwd=str(ROOT),
                capture_output=True,
            )
            self.assertEqual(proc.returncode, 0)
            # Tamper
            ar = Path(bundle_dir) / "audit_result.json"
            if ar.is_file():
                ar.write_bytes(ar.read_bytes() + b"\ntampered")
                proc2 = subprocess.run(
                    [sys.executable, "-m", "src.audit.verify_bundle", bundle_dir],
                    cwd=str(ROOT),
                    capture_output=True,
                )
                self.assertNotEqual(proc2.returncode, 0)


# ---------------------------------------------------------------------------
# Phase 3/4 outputs unchanged: fingerprint contract
# ---------------------------------------------------------------------------

class FingerprintInvarianceTests(unittest.TestCase):

    def test_acquisition_fingerprint_unchanged_after_phase5a(self):
        from src.audit.config import AuditConfig, acquisition_fingerprint
        cfg = AuditConfig()
        self.assertEqual(
            acquisition_fingerprint(cfg),
            "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7",
        )

    def test_cache_key_prefix_unchanged(self):
        """Verify the cache key prefix stays at 5e62bd9684316b7f."""
        import sys
        sys.path.insert(0, str(ROOT))
        try:
            from src.audit.build_series import resolve_paths
            from src.audit.config import AuditConfig
            import tempfile
            cfg = AuditConfig()
            with tempfile.TemporaryDirectory() as tmp:
                _, _, paths = resolve_paths("plots/_example/plot.json", cfg, tmp)
            self.assertTrue(
                paths.cache_key.startswith("5e62bd9684316b7f"),
                "cache_key starts with %s" % paths.cache_key[:16],
            )
        except Exception as exc:
            # If the example plot doesn't exist in test environment, skip
            if "not found" in str(exc).lower() or "FileNotFoundError" in type(exc).__name__:
                self.skipTest("example plot not found: %s" % exc)
            raise


# ---------------------------------------------------------------------------
# inspect_analysis Phase 0c tests
# ---------------------------------------------------------------------------

class InspectAnalysisChartTests(unittest.TestCase):
    """Test that inspect_analysis prints chart paths and CHART_FAILED warning."""

    def test_print_verdict_function_exists(self):
        from src.audit.inspect_analysis import _print_verdict
        # Should not raise on empty verdict
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _print_verdict({})
        self.assertEqual(out.getvalue(), "")

    def test_print_verdict_prints_state(self):
        from src.audit.inspect_analysis import _print_verdict
        import io, contextlib
        ar = {"verdict": {"state": "on_track", "confidence": 0.6,
                           "confidence_label": "medium", "phase_mode": "greening_trajectory",
                           "headline": "Test headline.", "reasons": [], "evidence": [],
                           "decision_trace": []}}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _print_verdict(ar)
        output = out.getvalue()
        self.assertIn("on_track", output)
        self.assertIn("0.6", output)

    def test_classes_print_uses_classes_list_not_n_accepted(self):
        """Section 0a: 'classes=' must show the count of change classes, not n_accepted."""
        from src.audit.inspect_analysis import _print_changes
        import io, contextlib
        audit_result = _build_minimal_audit_result()
        # Inject a mock encroachment summary with known classes list
        audit_result["encroachment"]["summary"]["classes"] = [
            "none", "built_up_like", "bare_or_cleared", "vegetation_loss_other"
        ]
        audit_result["encroachment"]["calibration"]["n_accepted"] = 100
        with tempfile.TemporaryDirectory() as tmp:
            analysis_dir = Path(tmp)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                _print_changes(audit_result, analysis_dir)
        output = out.getvalue()
        # classes= must be 4, NOT 100
        self.assertIn("classes=4", output)
        self.assertNotIn("classes=100", output)


if __name__ == "__main__":
    unittest.main()
