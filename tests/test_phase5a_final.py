"""Phase 5A-final regression tests: verdict policy, harness, manifest safety, CHIRPS.

All tests are offline, use temporary directories, and are unittest.TestCase
subclasses.  Synthetic fixtures are generated in the test process and stay
well below the 50 KB fixture budget.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.config import AuditConfig, ConfigError  # noqa: E402
from src.audit.verdict import run_verdict  # noqa: E402

try:
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds
    HAS_RASTERIO = True
except Exception:  # pragma: no cover - environment dependent
    np = None
    rasterio = None
    from_bounds = None
    HAS_RASTERIO = False


def _minimal(**kwargs):
    from tests.test_audit_phase5a import _build_minimal_audit_result
    return _build_minimal_audit_result(**kwargs)


def _three_seasons(dids, rain_flags=None):
    ar = _minimal(
        n_post_seasons=3,
        latest_did=dids[-1],
        ci_low=0.002,
        ci_high=0.10,
        placebo_q95=0.001,
    )
    for index, (season, did) in enumerate(zip(ar["inference"]["seasons"], dids)):
        season["did"] = float(did)
        season["complete"] = True
        flag = bool(rain_flags[index]) if rain_flags else False
        season["rain"] = {"confounded": flag}
        season["rain_confounded"] = flag
    return ar


class VerdictPolicyFinalTests(unittest.TestCase):
    def test_config_defaults_and_validation(self):
        cfg = AuditConfig()
        self.assertEqual(cfg.verdict_rain_gate_scope, "latest")
        self.assertEqual(cfg.verdict_recent_seasons, 3)
        self.assertAlmostEqual(cfg.verdict_min_recent_positive_share, 0.66)
        with self.assertRaises(ConfigError):
            AuditConfig(verdict_rain_gate_scope="all")
        with self.assertRaises(ConfigError):
            AuditConfig(verdict_recent_seasons=0)
        with self.assertRaises(ConfigError):
            AuditConfig(verdict_min_recent_positive_share=1.01)

    def test_recent_window_uses_latest_three_and_accepts_two_thirds(self):
        ar = _three_seasons([0.10, -0.02, 0.05])
        v = run_verdict(ar, AuditConfig())
        self.assertEqual(v["state"], "on_track")
        check = next(
            t for t in v["decision_trace"]
            if t["check"] == "P1_recent_positive_share"
        )
        self.assertTrue(check["passed"])
        self.assertEqual(check["value"]["recent_seasons"], 3)
        self.assertEqual(check["value"]["n_positive"], 2)

    def test_recent_window_boundary_can_fail_at_higher_threshold(self):
        ar = _three_seasons([0.10, -0.02, 0.05])
        v = run_verdict(
            ar, AuditConfig(verdict_min_recent_positive_share=0.67)
        )
        self.assertNotEqual(v["state"], "on_track")
        self.assertTrue(any("recent positive_share" in r for r in v["reasons"]))

    def test_old_all_season_share_is_context_only(self):
        ar = _three_seasons([0.10, 0.04, 0.05])
        ar["persistence"]["positive_share"] = 0.0
        v = run_verdict(ar, AuditConfig())
        self.assertEqual(v["state"], "on_track")
        context = next(
            t for t in v["decision_trace"]
            if t["check"] == "P1_positive_share_context"
        )
        self.assertEqual(context["value"], 0.0)
        self.assertTrue(context["passed"])

    def test_rain_gate_latest_scope_ignores_earlier_flag(self):
        ar = _three_seasons([0.10, 0.04, 0.05], rain_flags=[True, False, False])
        v = run_verdict(ar, AuditConfig())
        self.assertEqual(v["state"], "on_track")
        check = next(
            t for t in v["decision_trace"]
            if t["check"] == "P1_no_rain_confounding"
        )
        self.assertEqual(check["value"]["scope"], "latest")
        self.assertEqual(check["value"]["earlier_flagged_years"], [2022])
        self.assertTrue(any(
            e.get("id") == "rain_earlier_context" for e in v["evidence"]
        ))

    def test_rain_gate_any_scope_restores_old_gate(self):
        ar = _three_seasons([0.10, 0.04, 0.05], rain_flags=[True, False, False])
        v = run_verdict(ar, AuditConfig(verdict_rain_gate_scope="any"))
        self.assertNotEqual(v["state"], "on_track")
        self.assertTrue(any("rainfall-confounded" in r for r in v["reasons"]))

    def test_missing_latest_rain_fails_gate_and_is_recorded(self):
        ar = _three_seasons([0.10, 0.04, 0.05], rain_flags=[True, False, False])
        ar["inference"]["seasons"][-1]["rain"] = {}
        ar["inference"]["seasons"][-1].pop("rain_confounded", None)
        v = run_verdict(ar, AuditConfig())
        self.assertEqual(v["state"], "needs_field_verification")
        self.assertIsNone(v["confidence"])
        self.assertTrue(any("rainfall could not be assessed" in r for r in v["reasons"]))
        self.assertTrue(any("latest complete season" in x for x in v["limitations"]))

    def test_polygon_s1_support_overrides_global_availability(self):
        ar = _minimal(enc_area_ha=0.20, area_ha=10.0)
        ar["encroachment"]["calibration"]["observed_percentile_in_placebo"] = 50.0
        ar["encroachment"]["summary"]["s1"] = {"available": True}
        ar["encroachment"]["summary"]["polygons"] = [{
            "change_class": "built_up_like",
            "n_pixels": 60,
            "s1_support": False,
        }]
        v = run_verdict(ar, AuditConfig())
        check = next(
            t for t in v["decision_trace"]
            if t["check"] == "N1a_independent_signal"
        )
        self.assertFalse(check["passed"])
        self.assertEqual(check["value"]["s1_source"], "polygon")
        self.assertNotEqual(v["state"], "likely_non_compliant")

        ar["encroachment"]["summary"]["polygons"][0]["s1_support"] = True
        v2 = run_verdict(ar, AuditConfig())
        self.assertEqual(v2["state"], "likely_non_compliant")
        check2 = next(
            t for t in v2["decision_trace"]
            if t["check"] == "N1a_independent_signal"
        )
        self.assertTrue(check2["passed"])
        self.assertEqual(check2["value"]["s1_source"], "polygon")


@unittest.skipUnless(HAS_RASTERIO, "rasterio required for injection tests")
class InjectionHarnessFinalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_audit_phase5a import (
            _build_synthetic_cache,
            _build_source_plot_json,
        )
        cls._tmp = tempfile.mkdtemp(prefix="gs5a_final_inject_")
        cls.tmp = Path(cls._tmp)
        cls.source_plot_dir = cls.tmp / "source_test"
        cls.source_plot_dir.mkdir()
        cls.source_cache = cls.source_plot_dir / "cache" / ("a" * 16)
        cls.source_cache.mkdir(parents=True)
        _build_synthetic_cache(cls.source_cache)
        cls.source_plot_json = _build_source_plot_json(
            cls.source_plot_dir, cls.source_cache
        )
        _extend_scenes(
            cls.source_cache,
            [
                "2022-07-01", "2022-08-01", "2022-09-01",
                "2022-10-01", "2022-11-01", "2022-12-01",
            ],
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _make(self, scenario_name, params=None, rep=0, cache=None):
        from src.audit.validation.inject import (
            InjectionScenario,
            make_injected_cache,
        )
        scenario = InjectionScenario(
            name=scenario_name, seed=42, parameters=params or {}
        )
        out_root = self.tmp / ("out_%s_%d" % (scenario_name, rep))
        out_root.mkdir(exist_ok=True)
        return make_injected_cache(
            self.source_plot_json,
            cache or self.source_cache,
            out_root,
            scenario=scenario,
            rng_seed=42,
            cfg=AuditConfig(),
            rep=rep,
        )

    def _truth(self, result):
        return json.loads(Path(result["truth_path"]).read_text(encoding="utf-8"))

    def test_greening_default_ramp_starts_at_plantation_start(self):
        result = self._make("greening", {"delta_final": 0.08})
        truth = self._truth(result)
        self.assertEqual(truth["injection_date"], "2022-01-01")
        self.assertIn("plantation start", truth["injection_date_rationale"])
        self.assertGreaterEqual(len(truth["affected_scene_ids"]), 2)

    def test_loss_default_is_first_scene_at_least_270_days_after_start(self):
        result = self._make("step_loss", {"m": 0.20, "f": 0.5})
        truth = self._truth(result)
        self.assertEqual(truth["injection_date"], "2022-10-01")
        self.assertIn("270 days", truth["injection_date_rationale"])

    def test_explicit_date_is_validated_and_recorded(self):
        result = self._make(
            "step_loss", {"m": 0.20, "f": 0.5, "injection_date": "2022-06-01"}
        )
        truth = self._truth(result)
        self.assertEqual(truth["injection_date"], "2022-06-01")
        self.assertEqual(
            truth["injection_date_rationale"],
            "explicit parameters.injection_date",
        )
        self.assertGreaterEqual(len(truth["affected_scene_ids"]), 6)
        for scene_id in truth["affected_scene_ids"]:
            self.assertRegex(scene_id, r"2022(0[6-9]|1[0-2])|2023")

    def test_explicit_date_before_plantation_start_rejected(self):
        with self.assertRaises(ValueError):
            self._make(
                "greening",
                {"delta_final": 0.08, "injection_date": "2022-01-01"},
            )

    def test_explicit_date_with_too_few_following_scenes_rejected(self):
        with self.assertRaises(ValueError):
            self._make(
                "step_loss",
                {"m": 0.20, "f": 0.5, "injection_date": "2022-12-15"},
            )

    def test_explicit_date_non_iso_rejected(self):
        with self.assertRaises(ValueError):
            self._make(
                "greening",
                {"delta_final": 0.08, "injection_date": "01/06/2022"},
            )

    def test_patch_prefers_least_builtup_window(self):
        cache = self.tmp / "cache_worldcover"
        if cache.exists():
            shutil.rmtree(cache)
        shutil.copytree(self.source_cache, cache)
        _write_worldcover(cache)
        result = self._make("encroach_patch", {"k": 3}, cache=cache)
        truth = self._truth(result)
        self.assertEqual(truth["patch_window_origin"], [9, 9])
        self.assertEqual(truth["patch_nonbuiltup_fraction"], 1.0)
        self.assertIsNone(truth["patch_warning"])
        self.assertEqual(len(truth["expected_polygons"]), 1)
        self.assertEqual(len(truth["expected_polygons"][0]["pixel_rows"]), 9)

    def test_no_worldcover_falls_back_with_warning(self):
        result = self._make("encroach_patch", {"k": 5})
        truth = self._truth(result)
        self.assertIsNotNone(truth["patch_warning"])
        self.assertIn("legacy", truth["patch_warning"])

    def test_effect_metrics_use_raster_and_truth(self):
        from src.audit.validation.suite import _effect_metrics
        analysis = self.tmp / "analysis_effect"
        changes = analysis / "changes"
        changes.mkdir(parents=True)
        arr = np.zeros((5, 5), dtype=np.uint8)
        arr[1, 1] = 1
        arr[1, 2] = 1
        with rasterio.open(
            changes / "change_class.tif", "w", driver="GTiff",
            height=5, width=5, count=1, dtype="uint8",
            crs="EPSG:4326", transform=from_bounds(77, 13, 77.02, 13.02, 5, 5),
        ) as dst:
            dst.write(arr, 1)
        (changes / "changes.geojson").write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {
                "first_change_date": "2022-07-03"
            }, "geometry": None}],
        }), encoding="utf-8")
        truth = {
            "expected_polygons": [{
                "pixel_rows": [1, 1], "pixel_cols": [1, 2],
            }],
            "expected_change_classes": ["built_up_like"],
        }
        metrics = _effect_metrics(
            "encroach_patch", {}, analysis, truth, "2022-07-01", False
        )
        self.assertTrue(metrics["effect_detected"])
        self.assertEqual(metrics["iou"], 1.0)
        self.assertEqual(metrics["class_correct"], 1.0)
        self.assertEqual(metrics["first_change_date_error_days"], 2)

    def test_greening_effect_detection_uses_ci_and_placebo(self):
        from src.audit.validation.suite import _effect_metrics
        ar = _minimal(
            n_post_seasons=3, latest_did=0.10, ci_low=0.02, placebo_q95=0.01
        )
        hit = _effect_metrics("greening", ar, self.tmp, {}, None, False)
        self.assertTrue(hit["effect_detected"])
        ar["inference"]["seasons"][-1]["did"] = 0.005
        miss = _effect_metrics("greening", ar, self.tmp, {}, None, False)
        self.assertFalse(miss["effect_detected"])


class SuiteOutputFinalTests(unittest.TestCase):
    def test_renamed_metrics_csv_and_two_report_tables(self):
        from src.audit.validation.suite import (
            _detection_curves,
            _effect_curves,
            _confusion_matrix,
            _false_alarm_summary,
            _write_csv,
            _write_report,
        )
        rows = [
            {
                "scenario": "encroach_patch", "parameters": '{"k": 5}',
                "rep": 0, "seed": 1, "error": None,
                "injection_date": "2023-01-01",
                "expected_verdict": "likely_non_compliant",
                "verdict_state": "likely_non_compliant",
                "verdict_confidence": 0.8,
                "did_ci_excludes_0": None,
                "did_above_placebo_q95": None,
                "persistence_flag": True,
                "effect_detected": True,
                "effect_note": "truth overlap=True",
                "first_change_date_error_days": 2,
                "iou": 0.5, "class_correct": 1.0, "runtime_s": 0.1,
            },
            {
                "scenario": "null", "parameters": "{}",
                "rep": 0, "seed": 2, "error": None,
                "injection_date": None,
                "expected_verdict": "needs_field_verification",
                "verdict_state": "needs_field_verification",
                "verdict_confidence": None,
                "did_ci_excludes_0": None,
                "did_above_placebo_q95": None,
                "persistence_flag": False,
                "effect_detected": None,
                "effect_note": "not applicable",
                "first_change_date_error_days": None,
                "iou": None, "class_correct": None, "runtime_s": 0.1,
            },
        ]
        detection = _detection_curves(rows)
        effect = _effect_curves(rows)
        self.assertEqual(detection["encroach_patch"][0]["expected_match"], 1)
        self.assertEqual(
            detection["encroach_patch"][0]["expected_match_rate"], 1.0
        )
        self.assertNotIn("detected", detection["encroach_patch"][0])
        self.assertEqual(effect["encroach_patch"][0]["effect_detected"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "scenarios.csv"
            report_path = Path(tmp) / "report.md"
            _write_csv(csv_path, rows)
            csv_text = csv_path.read_text(encoding="utf-8")
            self.assertIn("effect_detected", csv_text)
            self.assertIn("effect_note", csv_text)
            _write_report(
                report_path,
                rows,
                detection,
                _confusion_matrix(rows),
                _false_alarm_summary(rows),
                "suite",
                "plot",
                effect_curves=effect,
            )
            report = report_path.read_text(encoding="utf-8")
            self.assertIn("## Expected-Verdict Agreement", report)
            self.assertIn("## Effect Detection", report)
            self.assertIn("expected_match", report)
            self.assertIn("effect_detected", report)
            self.assertNotIn("## Detection Curves", report)


@unittest.skipUnless(HAS_RASTERIO, "rasterio required for cache fixtures")
class ManifestTransactionFinalTests(unittest.TestCase):
    def _fake_run(self, log, fail_s2=False):
        def fake(name, cfg, grid, window, paths, *, overwrite, max_scenes):
            log.append(name)
            if name == "s2":
                if fail_s2:
                    raise RuntimeError("simulated sentinel failure")
                paths.s2_dir.mkdir(parents=True, exist_ok=True)
                paths.s2_index.write_text("{}", encoding="utf-8")
            return {
                "status": "ok",
                "error": None,
                "n_items": 1,
                "dir": str(paths.s2_dir),
                "details": {},
            }
        return fake

    def _prepare(self, out_root, fake, overwrite=True):
        from src.audit import acquisition
        with mock.patch.object(acquisition, "_run_source", side_effect=fake):
            return acquisition.prepare_plot(
                ROOT / "plots" / "_example" / "plot.json",
                AuditConfig(),
                sources=["s2"],
                out_root=out_root,
                overwrite=overwrite,
            )

    def test_manifest_restored_when_s2_fails(self):
        log = []
        with tempfile.TemporaryDirectory() as tmp:
            result = self._prepare(tmp, self._fake_run(log))
            manifest = Path(result["manifest"])
            before = manifest.read_bytes()
            with self.assertRaises(Exception):
                self._prepare(
                    tmp, self._fake_run(log, fail_s2=True)
                )
            self.assertTrue(manifest.is_file())
            self.assertEqual(manifest.read_bytes(), before)
            self.assertFalse(
                (manifest.parent / "acquisition_manifest.json.prev").exists()
            )

    def test_manifest_restored_when_s2_raises_base_exception(self):
        log = []
        def fake(name, cfg, grid, window, paths, *, overwrite, max_scenes):
            log.append(name)
            if name == "s2":
                raise KeyboardInterrupt("simulated interrupt")
            return {"status": "ok", "error": None, "n_items": 1,
                    "dir": None, "details": {}}
        with tempfile.TemporaryDirectory() as tmp:
            result = self._prepare(tmp, self._fake_run(log))
            manifest = Path(result["manifest"])
            before = manifest.read_bytes()
            with self.assertRaises(KeyboardInterrupt):
                self._prepare(tmp, fake)
            self.assertTrue(manifest.is_file())
            self.assertEqual(manifest.read_bytes(), before)
            self.assertFalse(
                (manifest.parent / "acquisition_manifest.json.prev").exists()
            )

    def test_startup_recovers_prev_only_cache(self):
        log = []
        with tempfile.TemporaryDirectory() as tmp:
            result = self._prepare(tmp, self._fake_run(log))
            manifest = Path(result["manifest"])
            backup = manifest.with_name(manifest.name + ".prev")
            os.replace(manifest, backup)
            log.clear()
            recovered = self._prepare(
                tmp, self._fake_run(log), overwrite=False
            )
            self.assertEqual(recovered["status"], "up_to_date")
            self.assertEqual(log, [])
            self.assertTrue(manifest.is_file())
            self.assertFalse(backup.exists())

    def test_inspect_cache_reports_prev_only_state(self):
        from src.audit.inspect_cache import inspect_plot
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache" / ("a" * 16)
            cache.mkdir(parents=True)
            (cache / "acquisition_manifest.json.prev").write_text(
                "{}", encoding="utf-8"
            )
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = inspect_plot(tmp)
            self.assertEqual(code, 2)
            self.assertIn(".prev", out.getvalue())
            self.assertIn("recover", out.getvalue())


def _daily_csv(start, end, omit_first_of_month=False):
    lines = [
        "time,latitude,longitude,precip",
        "UTC,degrees_north,degrees_east,mm/day",
    ]
    day = start
    while day <= end:
        if not (omit_first_of_month and day.day == 1):
            lines.append("%sT00:00:00Z,13.0,77.0,5.0" % day.isoformat())
        day += timedelta(days=1)
    return ("\n".join(lines) + "\n").encode("utf-8")


def _date_range_from_url(url):
    match = re.search(
        r"\((\d{4}-\d{2}-\d{2})\):1:\((\d{4}-\d{2}-\d{2})\)", url
    )
    if not match:
        raise AssertionError("no date range in URL: %s" % url)
    return date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))


class ChirpsDailyFinalTests(unittest.TestCase):
    def _fetch(self, months, fake):
        from src.audit.sources.chirps import _fetch_erddap_daily
        tmp = tempfile.mkdtemp(prefix="gs5a_chirps_")
        self.addCleanup(shutil.rmtree, tmp, True)
        return _fetch_erddap_daily(
            months,
            "https://fake/griddap/chirps20GlobalDailyP05",
            "precip",
            30.0,
            [77.0, 13.0, 77.1, 13.1],
            Path(tmp),
            "chirps20GlobalDailyP05",
            http_get=fake,
        )

    def test_full_daily_series_2011_to_2025_accepts_every_month(self):
        def fake(url, timeout):
            start, end = _date_range_from_url(url)
            return _daily_csv(start, end)

        months = [(year, month) for year in range(2011, 2026) for month in range(1, 13)]
        result = self._fetch(months, fake)
        self.assertEqual(len(result["rows"]), len(months))
        self.assertEqual(result["errors"], [])
        self.assertEqual(
            {(r["year"], r["month"]) for r in result["rows"]}, set(months)
        )

    def test_non_leap_full_year_gaps_recovered_by_month_fallback(self):
        def fake(url, timeout):
            start, end = _date_range_from_url(url)
            full_year = start.month == 1 and start.day == 1 and end.month == 12 and end.day == 31
            omit = full_year and start.year % 4 != 0
            return _daily_csv(start, end, omit_first_of_month=omit)

        result = self._fetch([(2011, 1), (2011, 2), (2012, 2)], fake)
        got = {(r["year"], r["month"]) for r in result["rows"]}
        self.assertEqual(got, {(2011, 1), (2011, 2), (2012, 2)})
        self.assertEqual(result["errors"], [])

    def test_leap_day_and_year_boundaries(self):
        from src.audit.sources.chirps import (
            _aggregate_daily_to_monthly_detailed,
        )
        rows = []
        for day in [date(2011, 12, 31), date(2012, 1, 1), date(2012, 2, 29)]:
            rows.append({
                "time": day.isoformat() + "T00:00:00Z",
                "precip": 1.0,
            })
        result, missing = _aggregate_daily_to_monthly_detailed(rows, 2012)
        self.assertIsNone(result[(2012, 1)])
        self.assertIsNone(result[(2012, 2)])
        self.assertIn(2, missing[(2012, 1)])
        self.assertIn(28, missing[(2012, 2)])
        self.assertNotIn(29, missing[(2012, 2)])
        result_2011, missing_2011 = _aggregate_daily_to_monthly_detailed(rows, 2011)
        self.assertIsNone(result_2011[(2011, 12)])
        self.assertEqual(missing_2011[(2011, 12)][:2], [1, 2])

    def test_complete_month_totals_include_all_days(self):
        from src.audit.sources.chirps import _aggregate_daily_to_monthly
        rows = []
        day = date(2012, 2, 1)
        while day.month == 2:
            rows.append({
                "time": day.isoformat() + "T00:00:00Z",
                "precip": 1.0,
            })
            day += timedelta(days=1)
        result = _aggregate_daily_to_monthly(rows, 2012)
        self.assertEqual(result[(2012, 2)], 29.0)

    def test_candidate_selection_prefers_complete_daily_over_partial_monthly(self):
        from src.audit.sources.chirps import _fetch_erddap_multi

        def fake(url, timeout):
            if url.endswith(".das"):
                return b'time_coverage_end "2025-04-01T00:00:00Z";'
            if "Monthly" in url:
                return b"time,latitude,longitude,precip\nUTC,degrees_north,degrees_east,mm\n"
            start, end = _date_range_from_url(url)
            return _daily_csv(start, end)

        cfg = SimpleNamespace(
            chirps_erddap_hosts=["https://fake"],
            chirps_erddap_datasets=[
                {"id": "chirps20GlobalMonthlyP05", "kind": "monthly", "variable": "precip"},
                {"id": "chirps20GlobalDailyP05", "kind": "daily", "variable": "precip"},
            ],
            http_timeout_s=30.0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_csv = Path(tmp) / "rainfall" / "chirps_monthly.csv"
            out_csv.parent.mkdir()
            result = _fetch_erddap_multi(
                [(2012, 1), (2012, 2)],
                cfg,
                [77.0, 13.0, 77.1, 13.1],
                out_csv,
                Path(tmp) / "cache",
                audit_end_ym=(2012, 12),
                http_get=fake,
            )
        self.assertEqual(
            result["details"]["selected"]["dataset"],
            "chirps20GlobalDailyP05",
        )
        self.assertEqual(len(result["rows"]), 2)


def _extend_scenes(cache_dir: Path, dates):
    s2_dir = cache_dir / "s2"
    index_path = s2_dir / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    transform = from_bounds(77.0, 13.0, 77.02, 13.02, 20, 20)
    for value in dates:
        compact = value.replace("-", "")
        scene_id = "S2B_43PGM_%s_0_L2A" % compact
        filename = scene_id + ".tif"
        data = np.full((6, 20, 20), 500, dtype=np.uint16)
        data[3] = 700
        with rasterio.open(
            s2_dir / filename, "w", driver="GTiff",
            height=20, width=20, count=6, dtype="uint16",
            crs="EPSG:4326", transform=transform, nodata=0,
        ) as dst:
            dst.write(data)
        index["scenes"].append({
            "scene_id": scene_id,
            "datetime_utc": value + "T05:00:00Z",
            "platform": "sentinel-2b",
            "mgrs_tile": "43PGM",
            "cloud_cover_scene": 5.0,
            "processing_baseline": "04.00",
            "offset_dn": 0,
            "offset_source": "fallback",
            "file": filename,
            "valid_fraction_region": 0.95,
            "valid_fraction_plot": 0.98,
            "skipped": False,
            "skip_reason": None,
        })
    index["search"]["scenes_discovered"] = len(index["scenes"])
    index["search"]["scenes_after_cloud_filter"] = len(index["scenes"])
    index["search"]["unique_scenes_retained"] = len(index["scenes"])
    index_path.write_text(json.dumps(index), encoding="utf-8")


def _write_worldcover(cache_dir: Path):
    folder = cache_dir / "worldcover"
    folder.mkdir(parents=True, exist_ok=True)
    transform = from_bounds(77.0, 13.0, 77.02, 13.02, 20, 20)
    data = np.full((20, 20), 10, dtype=np.uint8)
    data[8:12, 8:12] = 1
    data[9:12, 9:12] = 10
    with rasterio.open(
        folder / "worldcover_gs.tif", "w", driver="GTiff",
        height=20, width=20, count=1, dtype="uint8",
        crs="EPSG:4326", transform=transform,
    ) as dst:
        dst.write(data, 1)


if __name__ == "__main__":
    unittest.main()
