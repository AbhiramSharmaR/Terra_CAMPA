"""Fix 1 regression tests: verdict engine season-count gate.

Verifies:
 - Five complete post-planting seasons (inference.seasons without complete/is_baseline
   fields) do NOT trigger the season-count G1 gate.
 - Expected state for example_long evidence is needs_field_verification for the
   right reasons (not the wrong season-count one).
 - decision_trace includes the checks for the actual failures.
 - A one-season result triggers G1 with exact wording and null confidence.
 - Multiple failed G1 gates are all reported.
 - data_sufficiency is present and correct.

Offline only. No network.
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIXTURE = ROOT / "tests" / "fixtures" / "example_long_trimmed.json"


def _load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _default_cfg():
    from src.audit.config import AuditConfig
    return AuditConfig()


class TestExampleLongSeasonCount(unittest.TestCase):
    """Five inference seasons without complete/is_baseline must NOT trigger G1.4."""

    def setUp(self):
        self.ar = _load_fixture()
        self.cfg = _default_cfg()

    def _run(self, ar=None):
        from src.audit.verdict import run_verdict
        return run_verdict(ar or self.ar, self.cfg)

    def test_five_post_seasons_not_in_g1_failure(self):
        """G1_has_post_seasons must pass for the example_long fixture."""
        v = self._run()
        g1_check = next(
            (t for t in v["decision_trace"] if t["check"] == "G1_has_post_seasons"),
            None,
        )
        self.assertIsNotNone(g1_check, "G1_has_post_seasons not in trace")
        self.assertTrue(
            g1_check["passed"],
            "G1_has_post_seasons failed; value=%s" % g1_check["value"],
        )
        self.assertEqual(g1_check["value"], 5)

    def test_state_is_needs_field_verification(self):
        """State for example_long evidence must be needs_field_verification."""
        v = self._run()
        self.assertEqual(v["state"], "needs_field_verification")

    def test_no_season_count_in_reasons(self):
        """'no complete post-planting season' must NOT appear in reasons."""
        v = self._run()
        for reason in v["reasons"]:
            self.assertNotIn(
                "no complete post-planting season",
                reason,
                "Season-count reason appeared: %s" % reason,
            )
        # Also no 'only N complete' season-count gate message
        for reason in v["reasons"]:
            self.assertNotIn(
                "at least 2 are required",
                reason,
                "Season-count gate message appeared: %s" % reason,
            )

    def test_data_sufficiency_passed(self):
        """data_sufficiency.passed must be True (all G1 gates pass)."""
        v = self._run()
        ds = v.get("data_sufficiency")
        self.assertIsNotNone(ds)
        self.assertTrue(ds["passed"])
        self.assertEqual(ds["failed_gates"], [])

    def test_confidence_is_null_for_needs_field(self):
        """Confidence must be null for needs_field_verification (A4 fix)."""
        v = self._run()
        # example_long produces needs_field_verification from P1 failures (D1 path)
        self.assertEqual(v["state"], "needs_field_verification")
        self.assertIsNone(v["confidence"])
        self.assertEqual(v["confidence_label"], "not_applicable")

    def test_evidence_summary_present(self):
        """evidence_summary must be present for needs_field_verification."""
        v = self._run()
        es = v.get("evidence_summary")
        self.assertIsNotNone(es)
        self.assertIn("n_supporting_on_track", es)
        self.assertIn("n_supporting_non_compliant", es)
        self.assertIn("n_uncertain", es)
        # data_quality_score present for D1 path
        self.assertIn("data_quality_score", es)

    def test_reasons_include_expected_failures(self):
        """The remaining P1 failure is the latest DiD vs placebo q95."""
        v = self._run()
        reason_text = " ".join(v["reasons"]).lower()
        self.assertIn("placebo", reason_text)
        # The recent-window share passes (2 of 3) and the old all-season share
        # is context only, so neither appears as a blocking reason.
        self.assertNotIn("positive_share", reason_text)
        self.assertNotIn("rainfall-confounded", reason_text)

    def test_latest_did_approximately_0033(self):
        """Latest DiD for 2025 season is approximately +0.0325."""
        from src.audit.verdict import _complete_post_seasons, _latest_did_row, _as_float
        post = _complete_post_seasons(self.ar)
        self.assertEqual(len(post), 5)
        latest = _latest_did_row(post)
        self.assertIsNotNone(latest)
        did = _as_float(latest.get("did"))
        self.assertIsNotNone(did)
        self.assertAlmostEqual(did, 0.0325, delta=0.0015)

    def test_ci_low_approximately_positive(self):
        """CI lower bound for 2025 is small-positive (~0.0007)."""
        from src.audit.verdict import _complete_post_seasons, _latest_did_row, _as_float
        post = _complete_post_seasons(self.ar)
        latest = _latest_did_row(post)
        ci_low = _as_float(latest.get("ci_low"))
        self.assertIsNotNone(ci_low)
        self.assertAlmostEqual(ci_low, 0.0007, delta=0.0010)

    def test_decision_trace_has_p1_checks(self):
        """decision_trace includes P1 checks explaining the verdict."""
        v = self._run()
        check_names = {t["check"] for t in v["decision_trace"]}
        for expected in (
            "P1_above_placebo_q95",
            "P1_recent_positive_share",
            "P1_positive_share_context",
            "P1_no_rain_confounding",
        ):
            self.assertIn(expected, check_names, "Missing trace entry: %s" % expected)


class TestOneSeasonG1Gate(unittest.TestCase):
    """One post-planting season triggers G1 with exact wording and null confidence."""

    def _build_one_season(self) -> dict:
        from tests.test_audit_phase5a import _build_minimal_audit_result
        return _build_minimal_audit_result(n_post_seasons=1)

    def _run(self, ar):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        return run_verdict(ar, AuditConfig())

    def test_one_season_triggers_g1(self):
        """n_post=1 < min_post=2 must trigger the season-count G1 gate."""
        v = self._run(self._build_one_season())
        self.assertEqual(v["state"], "needs_field_verification")
        g1_check = next(
            (t for t in v["decision_trace"] if t["check"] == "G1_has_post_seasons"),
            None,
        )
        self.assertIsNotNone(g1_check)
        self.assertFalse(g1_check["passed"])

    def test_one_season_exact_wording(self):
        """Reason must use exact wording: 'only 1 complete post-planting season(s); at least 2 are required'."""
        v = self._run(self._build_one_season())
        self.assertIn(
            "only 1 complete post-planting season(s); at least 2 are required",
            v["reasons"],
            "Expected exact wording in reasons, got: %s" % v["reasons"],
        )

    def test_one_season_null_confidence(self):
        """G1 failure means confidence=null, label=not_applicable."""
        v = self._run(self._build_one_season())
        self.assertIsNone(
            v["confidence"], "confidence must be null for G1 failure"
        )
        self.assertEqual(v["confidence_label"], "not_applicable")

    def test_one_season_data_sufficiency_failed(self):
        """data_sufficiency.passed=False and failed_gates contains the season reason."""
        v = self._run(self._build_one_season())
        ds = v.get("data_sufficiency")
        self.assertIsNotNone(ds)
        self.assertFalse(ds["passed"])
        self.assertTrue(
            any("season" in g.lower() for g in ds["failed_gates"]),
            "failed_gates should contain season-count reason; got: %s" % ds["failed_gates"],
        )

    def test_zero_seasons_exact_wording(self):
        """n_post=0 must produce 'no complete post-planting season' reason."""
        from tests.test_audit_phase5a import _build_minimal_audit_result
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(n_post_seasons=0)
        v = run_verdict(ar, AuditConfig())
        self.assertIn(
            "no complete post-planting season",
            v["reasons"],
            "Expected 'no complete post-planting season', got: %s" % v["reasons"],
        )
        self.assertIsNone(v["confidence"])
        self.assertEqual(v["confidence_label"], "not_applicable")


class TestMultipleG1GateFailures(unittest.TestCase):
    """When multiple G1 gates fail, all are reported."""

    def _run_multiple_g1_failures(self):
        from tests.test_audit_phase5a import _build_minimal_audit_result
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(
            pixel_stats=False,            # G1.1 fails
            control_quality="poor",       # G1.2 fails
            baseline_reliability="thin",  # G1.3 fails
            n_post_seasons=0,             # G1.4 fails
        )
        return run_verdict(ar, AuditConfig())

    def test_all_g1_failures_in_reasons(self):
        """All four G1 failures must appear in reasons, not just the first."""
        v = self._run_multiple_g1_failures()
        self.assertEqual(v["state"], "needs_field_verification")
        # Must have at least 4 reasons
        self.assertGreaterEqual(
            len(v["reasons"]), 4,
            "Expected >= 4 reasons for 4 G1 failures, got: %s" % v["reasons"],
        )

    def test_data_sufficiency_has_all_failed_gates(self):
        """data_sufficiency.failed_gates must list all G1 failures."""
        v = self._run_multiple_g1_failures()
        ds = v.get("data_sufficiency")
        self.assertIsNotNone(ds)
        self.assertFalse(ds["passed"])
        self.assertGreaterEqual(len(ds["failed_gates"]), 4)

    def test_confidence_null_for_multiple_g1_failures(self):
        """confidence must be null regardless of how many G1 gates fail."""
        v = self._run_multiple_g1_failures()
        self.assertIsNone(v["confidence"])
        self.assertEqual(v["confidence_label"], "not_applicable")


class TestExampleLongRealDataVerification(unittest.TestCase):
    """Regenerate example_long verdict from read-only real analysis inputs.

    Uses only data/audit/example_long/audit_result.json (read-only) and
    writes the verdict to a temp directory.
    """

    REAL_AR = ROOT / "data" / "audit" / "example_long" / "audit_result.json"

    def setUp(self):
        if not self.REAL_AR.is_file():
            self.skipTest("Real data/audit/example_long/audit_result.json not found")

    def test_real_verdict_state_is_not_on_track_or_non_compliant(self):
        """Regenerated verdict must be needs_field_verification for right reasons."""
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = json.loads(self.REAL_AR.read_text(encoding="utf-8"))
        cfg = AuditConfig()
        v = run_verdict(ar, cfg)
        # Must not be on_track (would indicate a different bug)
        self.assertNotEqual(
            v["state"], "on_track",
            "Verdict is on_track — indicates a different bug. reasons=%s" % v["reasons"],
        )
        # Must not be likely_non_compliant (would indicate a different bug)
        self.assertNotEqual(
            v["state"], "likely_non_compliant",
            "Verdict is likely_non_compliant — indicates a different bug. "
            "reasons=%s" % v["reasons"],
        )
        # Must be needs_field_verification
        self.assertEqual(v["state"], "needs_field_verification")

    def test_real_verdict_season_count_correct(self):
        """Real data must show 5 complete post-planting seasons."""
        from src.audit.verdict import _complete_post_seasons
        ar = json.loads(self.REAL_AR.read_text(encoding="utf-8"))
        post = _complete_post_seasons(ar)
        self.assertEqual(len(post), 5, "Expected 5 post-planting seasons, got %d" % len(post))

    def test_real_verdict_write_to_temp(self):
        """write_verdict writes valid JSON to a temp directory."""
        from src.audit.verdict import run_verdict, write_verdict
        from src.audit.config import AuditConfig
        ar = json.loads(self.REAL_AR.read_text(encoding="utf-8"))
        cfg = AuditConfig()
        v = run_verdict(ar, cfg)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_verdict(v, tmp)
            self.assertTrue(path.is_file())
            written = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(written["state"], v["state"])
            self.assertEqual(written["confidence"], v["confidence"])
            self.assertEqual(written["reasons"], v["reasons"])


class TestCompletePostSeasonsHelper(unittest.TestCase):
    """Unit tests for _complete_post_seasons with various field presence patterns."""

    def _call(self, seasons):
        from src.audit.verdict import _complete_post_seasons
        ar = {"inference": {"seasons": seasons}}
        return _complete_post_seasons(ar)

    def test_seasons_without_complete_or_is_baseline(self):
        """Real data: seasons with no complete/is_baseline treated as complete post."""
        seasons = [
            {"season_year": 2021, "did": -0.008, "years_since_planting": 0.67},
            {"season_year": 2022, "did": -0.012, "years_since_planting": 1.66},
        ]
        result = self._call(seasons)
        self.assertEqual(len(result), 2)

    def test_explicit_complete_false_excluded(self):
        """complete=False must exclude the season."""
        seasons = [{"season_year": 2021, "did": 0.05, "complete": False}]
        self.assertEqual(self._call(seasons), [])

    def test_explicit_is_baseline_true_excluded(self):
        """is_baseline=True must exclude the season."""
        seasons = [{"season_year": 2020, "did": 0.0, "is_baseline": True}]
        self.assertEqual(self._call(seasons), [])

    def test_years_since_planting_zero_excluded(self):
        """years_since_planting=0 excluded (baseline)."""
        seasons = [{"season_year": 2020, "did": 0.0, "years_since_planting": 0.0}]
        self.assertEqual(self._call(seasons), [])

    def test_years_since_planting_negative_excluded(self):
        """years_since_planting<0 excluded (pre-planting)."""
        seasons = [{"season_year": 2019, "did": 0.0, "years_since_planting": -0.5}]
        self.assertEqual(self._call(seasons), [])

    def test_years_since_planting_positive_included(self):
        """years_since_planting>0 included as post-planting."""
        seasons = [{"season_year": 2021, "did": 0.03, "years_since_planting": 0.5}]
        result = self._call(seasons)
        self.assertEqual(len(result), 1)

    def test_explicit_complete_true_and_is_baseline_false(self):
        """Standard new-format season: complete=True, is_baseline=False."""
        seasons = [{"season_year": 2021, "did": 0.03, "complete": True, "is_baseline": False}]
        result = self._call(seasons)
        self.assertEqual(len(result), 1)

    def test_five_mixed_seasons(self):
        """Example_long style: 5 seasons, all without complete/is_baseline."""
        seasons = [
            {"season_year": 2021, "did": -0.008, "years_since_planting": 0.67},
            {"season_year": 2022, "did": -0.012, "years_since_planting": 1.66},
            {"season_year": 2023, "did": -0.011, "years_since_planting": 2.66},
            {"season_year": 2024, "did": 0.005, "years_since_planting": 3.67},
            {"season_year": 2025, "did": 0.033, "years_since_planting": 4.67},
        ]
        result = self._call(seasons)
        self.assertEqual(len(result), 5)


if __name__ == "__main__":
    import unittest
    unittest.main()


# ---------------------------------------------------------------------------
# A3: Placebo p95 regression tests
# ---------------------------------------------------------------------------

def _build_on_track_result():
    """Build a minimal audit_result where every P1 condition passes."""
    from tests.test_audit_phase5a import _build_minimal_audit_result
    ar = _build_minimal_audit_result(
        n_post_seasons=2,
        latest_did=0.08,
        ci_low=0.02,
        ci_high=0.14,
        positive_share=0.80,
        rain_confounded=False,
        placebo_available=True,
    )
    # Set placebo q95 via the REAL shape (robust.p95) so it passes
    # latest_did=0.08 > p95=0.02 -> on_track
    seasons = ar["inference"]["placebo"]["seasons"]
    for yr, stats in seasons.items():
        stats["robust"] = {
            "n": 200, "mean": 0.0, "median": 0.0, "sd": 0.02, "mad": 0.01,
            "p05": -0.03, "p95": 0.02, "min": -0.05, "max": 0.05,
        }
        # Remove legacy q95 so only robust path is used
        stats.pop("q95", None)
    return ar


class TestPlaceboP95Reading(unittest.TestCase):
    """A3: Verdict engine reads placebo p95 from robust sub-dict."""

    def _run(self, ar):
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        return run_verdict(ar, AuditConfig())

    # -- fixture-based tests --

    def test_fixture_has_numeric_p95_in_trace(self):
        """Trimmed fixture: P1_above_placebo_q95 trace entry has numeric placebo_p95."""
        ar = json.loads(FIXTURE.read_text(encoding="utf-8"))
        v = self._run(ar)
        # Find the trace entry
        entry = next(
            (t for t in v["decision_trace"] if t["check"] == "P1_above_placebo_q95"),
            None,
        )
        self.assertIsNotNone(entry, "P1_above_placebo_q95 missing from trace")
        val = entry.get("value") or {}
        p95 = val.get("placebo_p95")
        self.assertIsNotNone(p95, "placebo_p95 must be numeric, not None")
        self.assertIsInstance(p95, float)
        self.assertGreater(p95, 0.0)

    def test_fixture_reason_has_numeric_comparison(self):
        """The P1 failure reason must contain actual numbers, not 'None'."""
        ar = json.loads(FIXTURE.read_text(encoding="utf-8"))
        v = self._run(ar)
        for reason in v["reasons"]:
            if "placebo" in reason.lower() or "p95" in reason.lower():
                self.assertNotIn("None", reason, "Reason must not contain 'None': %s" % reason)
                self.assertNotIn("q95 None", reason, "Reason must not contain 'q95 None': %s" % reason)

    # -- on_track reachability --

    def test_on_track_reachable_with_real_shape(self):
        """With all P1 conditions met and robust.p95 shape, verdict is on_track."""
        ar = _build_on_track_result()
        v = self._run(ar)
        self.assertEqual(
            v["state"], "on_track",
            "on_track unreachable! state=%s reasons=%s" % (v["state"], v["reasons"]),
        )

    def test_on_track_confidence_is_numeric(self):
        """on_track verdict has numeric confidence."""
        ar = _build_on_track_result()
        v = self._run(ar)
        self.assertIsNotNone(v["confidence"])
        self.assertIsInstance(v["confidence"], float)

    # -- individual P1 failures blocking on_track --

    def test_low_did_blocks_on_track(self):
        ar = _build_on_track_result()
        # latest_did=0.01 < p95=0.02 -> fails P1_above_placebo_q95
        seasons = ar["inference"]["seasons"]
        for s in seasons:
            s["did"] = 0.01
            s["ci_low"] = -0.01
        v = self._run(ar)
        self.assertNotEqual(v["state"], "on_track")

    def test_p95_above_did_blocks_on_track(self):
        """When p95 > did, P1_above_placebo_q95 fails."""
        ar = _build_on_track_result()
        # Set p95=0.20 > did=0.08
        for yr, stats in ar["inference"]["placebo"]["seasons"].items():
            stats["robust"]["p95"] = 0.20
        v = self._run(ar)
        self.assertNotEqual(v["state"], "on_track")
        reasons_text = " ".join(v["reasons"])
        self.assertIn("p95", reasons_text)
        self.assertNotIn("None", reasons_text)

    def test_low_all_season_positive_share_is_context_only(self):
        ar = _build_on_track_result()
        ar["persistence"]["positive_share"] = 0.4
        v = self._run(ar)
        self.assertEqual(v["state"], "on_track")
        context = next(
            t for t in v["decision_trace"]
            if t["check"] == "P1_positive_share_context"
        )
        self.assertEqual(context["value"], 0.4)

    def test_rain_confounded_blocks_on_track(self):
        ar = _build_on_track_result()
        for s in ar["inference"]["seasons"]:
            s["rain"]["confounded"] = True
            s["rain_confounded"] = True
        v = self._run(ar)
        self.assertNotEqual(v["state"], "on_track")

    # -- missing statistic yields explicit message --

    def test_missing_robust_and_no_q95_yields_missing_message(self):
        """When robust is absent AND q95 is absent, reason contains 'missing'."""
        ar = _build_on_track_result()
        # Remove both robust and q95 from placebo seasons
        for yr, stats in ar["inference"]["placebo"]["seasons"].items():
            stats.pop("robust", None)
            stats.pop("q95", None)
        v = self._run(ar)
        reasons_text = " ".join(v["reasons"]).lower()
        self.assertIn("missing", reasons_text,
                      "Expected 'missing' in reasons but got: %s" % v["reasons"])
        self.assertNotIn("none", reasons_text.replace("none", "NONE").lower(),
                         "Should not say 'None' when statistic is missing")


class TestNeedsFieldConfidenceNull(unittest.TestCase):
    """A4: needs_field_verification always has confidence=null."""

    def _run(self, **kwargs):
        from tests.test_audit_phase5a import _build_minimal_audit_result
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        ar = _build_minimal_audit_result(**kwargs)
        return run_verdict(ar, AuditConfig())

    def test_needs_field_from_d1_has_null_confidence(self):
        """needs_field_verification from D1 (P1 failures) has null confidence."""
        # Fail only P1_latest_did; all G1 pass
        v = self._run(latest_did=0.01, n_post_seasons=2)
        self.assertEqual(v["state"], "needs_field_verification")
        self.assertIsNone(v["confidence"])
        self.assertEqual(v["confidence_label"], "not_applicable")

    def test_needs_field_has_evidence_summary(self):
        """needs_field_verification includes evidence_summary."""
        v = self._run(latest_did=0.01)
        es = v.get("evidence_summary")
        self.assertIsNotNone(es)
        self.assertIn("data_quality_score", es)
        score = es["data_quality_score"]
        self.assertIsInstance(score, float)
        self.assertGreaterEqual(score, 0.0)
        self.assertLessEqual(score, 1.0)

    def test_on_track_has_numeric_confidence(self):
        """on_track has numeric confidence and no data_quality_score in evidence_summary."""
        ar = _build_on_track_result()
        from src.audit.verdict import run_verdict
        from src.audit.config import AuditConfig
        v = run_verdict(ar, AuditConfig())
        self.assertEqual(v["state"], "on_track")
        self.assertIsNotNone(v["confidence"])
        self.assertIsInstance(v["confidence"], float)
        # For on_track, evidence_summary should not have data_quality_score
        es = v.get("evidence_summary", {})
        self.assertNotIn("data_quality_score", es)
