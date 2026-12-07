"""Phase 5B item 4 tests: the fixed seven-entry demo set.

Run with:
    python -m unittest tests.test_audit_demo_set -v
    python -m pytest tests/test_audit_demo_set.py -q

The heavy injection/audit/report work is mocked here.  A real one-entry
end-to-end smoke test is documented in the Phase 5B report instead.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit import demo_set
from src.audit.schemas import PlotInput
from tests.test_audit_phase5a import _build_source_plot_json


def _write_scene_index(cache_dir: Path, dates: list[str]) -> None:
    s2 = cache_dir / "s2"
    s2.mkdir(parents=True, exist_ok=True)
    scenes = []
    for number, date in enumerate(dates):
        scenes.append(
            {
                "scene_id": "S2B_43PGM_%s_0_L2A" % date.replace("-", ""),
                "datetime_utc": "%sT05:00:00Z" % date,
                "file": "scene_%02d.tif" % number,
                "skipped": False,
            }
        )
    (s2 / "index.json").write_text(
        json.dumps({"schema_version": "1.0", "scenes": scenes}), encoding="utf-8"
    )


def _make_source(tmp: Path) -> tuple[Path, Path]:
    plot_dir = tmp / "source_test"
    plot_dir.mkdir()
    cache_dir = plot_dir / "cache" / ("a" * 16)
    cache_dir.mkdir(parents=True)
    _write_scene_index(
        cache_dir,
        ["2021-01-01"] + ["2022-%02d-01" % month for month in range(1, 13)],
    )
    plot_json = _build_source_plot_json(plot_dir, cache_dir)
    return plot_json, cache_dir


def _fake_injected(plot_id="inj-test", expected="on_track", verdict="on_track"):
    """Return a side effect that creates a fake injected plot + bundle."""

    def fake(source_plot_json, source_cache_dir, out_root, **kwargs):
        plot_dir = Path(out_root) / plot_id
        plot_dir.mkdir(parents=True, exist_ok=True)
        (plot_dir / "plot.json").write_text("{}", encoding="utf-8")
        bundle_dir = plot_dir / "bundles" / "bundle1"
        bundle_dir.mkdir(parents=True)
        (bundle_dir / "verdict.json").write_text(
            json.dumps({"state": verdict}), encoding="utf-8"
        )
        (bundle_dir / "provenance.json").write_text(
            json.dumps(
                {
                    "generated_utc": "2026-01-01T00:00:00Z",
                    "bundle_sha256": "b" * 64,
                }
            ),
            encoding="utf-8",
        )
        return {
            "plot_id": plot_id,
            "plot_json": str(plot_dir / "plot.json"),
            "expected_verdict": expected,
            "injection_date": "2022-07-01",
            "injection_date_rationale": "test fake",
        }

    return fake


def _fake_build_report(plot_dir, bundle_id="latest", out_root=None, texts=None):
    report_dir = Path(plot_dir) / "reports" / bundle_id
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "report.pdf").write_bytes(b"%PDF-1.4\n")
    return {
        "exit_code": 0,
        "bundle_failed": False,
        "verification_problems": [],
        "bundle_dir": str(Path(plot_dir) / "bundles" / bundle_id),
        "report_dir": str(report_dir),
        "summary": {},
        "report_info": {
            "bundle_sha256": "b" * 64,
            "figures_status": {
                "map": "ok",
                "trajectory": "ok",
                "did": "ok",
            },
        },
    }


class DemoPlanTests(unittest.TestCase):
    def test_plan_has_seven_entries(self):
        plan = demo_set.build_plan()
        self.assertEqual(len(plan), 7)
        ids = [entry["id"] for entry in plan]
        self.assertEqual(len(set(ids)), 7)
        scenarios = {entry["scenario"] for entry in plan}
        self.assertEqual(
            scenarios,
            {
                "null",
                "greening",
                "step_loss",
                "encroach_patch",
                "transient_dip",
            },
        )
        for entry in plan:
            self.assertIn(entry["injection_date"], demo_set.INJECTION_DATE_RULES)

    def test_plan_filtering(self):
        self.assertEqual(len(demo_set.build_plan(["null"])), 1)
        self.assertEqual(len(demo_set.build_plan(["greening"])), 2)
        self.assertEqual(
            len(demo_set.build_plan(["01-null-control", "04-step-loss-strong"])), 2
        )
        with self.assertRaises(ValueError):
            demo_set.build_plan(["not-an-entry"])


class InjectionDateRuleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.plot_json, self.cache_dir = _make_source(self.tmp)
        self.plot = PlotInput.from_file(self.plot_json)
        self.dates = [
            "2021-01-01",
            "2022-01-01",
            "2022-02-01",
            "2022-03-01",
            "2022-04-01",
            "2022-05-01",
            "2022-06-01",
            "2022-07-01",
            "2022-08-01",
            "2022-09-01",
            "2022-10-01",
            "2022-11-01",
            "2022-12-01",
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def test_rules_mean_harness_default(self):
        for rule in ("auto", "plantation_start", "first_scene_270d", "seeded_random"):
            self.assertIsNone(
                demo_set.resolve_injection_date(rule, self.plot, self.dates),
                rule,
            )

    def test_explicit_iso_date_is_validated_and_returned(self):
        self.assertEqual(
            demo_set.resolve_injection_date("2022-07-01", self.plot, self.dates),
            "2022-07-01",
        )
        with self.assertRaises(ValueError):
            demo_set.resolve_injection_date("2021-01-01", self.plot, self.dates)
        with self.assertRaises(ValueError):
            demo_set.resolve_injection_date("not-a-date", self.plot, self.dates)

    def test_preview_shows_first_scene_270d(self):
        preview = demo_set.preview_injection_date(
            "first_scene_270d", self.plot, self.dates
        )
        self.assertIn("2022-10-01", preview)
        self.assertIn("harness default", preview)
        self.assertIn(
            "harness default",
            demo_set.preview_injection_date("auto", self.plot, self.dates),
        )


class DryRunTests(unittest.TestCase):
    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            plot_json, cache_dir = _make_source(tmp_path)
            out_root = tmp_path / "demo_out"
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = demo_set.main(
                    [
                        "--source-plot",
                        str(plot_json),
                        "--source-cache-dir",
                        str(cache_dir),
                        "--out-root",
                        str(out_root),
                        "--dry-run",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertFalse(out_root.exists())
            output = stream.getvalue()
            self.assertIn("dry run", output)
            self.assertIn("01-null-control", output)
            self.assertIn("07-transient-dip", output)
            self.assertIn("No files were written", output)


class OrchestrationTests(unittest.TestCase):
    def _run(self, tmp_path, only, injected, audit_code=0, build=None):
        plot_json, cache_dir = _make_source(tmp_path)
        out_root = tmp_path / "demo_out"
        build = build or _fake_build_report
        stream = io.StringIO()
        with mock.patch(
            "src.audit.demo_set.make_injected_cache", side_effect=injected
        ), mock.patch(
            "src.audit.run_audit.main", return_value=audit_code
        ), mock.patch(
            "src.audit.report.make_report.build_report", side_effect=build
        ), contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            index = demo_set.run_demo_set(
                plot_json, cache_dir, out_root, only=only
            )
        return index, out_root, stream.getvalue()

    def test_successful_entry_records_match_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            index, out_root, _output = self._run(
                Path(tmp), ["null"], _fake_injected()
            )
            self.assertEqual(index["n_entries"], 1)
            self.assertEqual(index["n_ok"], 1)
            self.assertEqual(index["n_errors"], 0)
            self.assertEqual(index["n_matches"], 1)
            entry = index["entries"][0]
            self.assertEqual(entry["expected_verdict"], "on_track")
            self.assertEqual(entry["actual_verdict"], "on_track")
            self.assertTrue(entry["verdict_match"])
            self.assertEqual(entry["bundle_id"], "bundle1")
            self.assertTrue(Path(entry["pdf"]).is_file())
            self.assertTrue((out_root / "demo_set.json").is_file())
            self.assertTrue((out_root / "demo_set.md").is_file())

    def test_null_expected_verdict_has_no_penalty(self):
        with tempfile.TemporaryDirectory() as tmp:
            index, _out_root, _output = self._run(
                Path(tmp),
                ["greening"],
                _fake_injected(expected=None, verdict="needs_field_verification"),
            )
            self.assertEqual(index["n_no_penalty"], 1)
            self.assertEqual(index["n_mismatches"], 0)
            self.assertIsNone(index["entries"][0]["verdict_match"])

    def test_audit_failure_is_recorded_and_other_entries_continue(self):
        calls = {"count": 0}

        def injected(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("boom")
            return _fake_injected()(*args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            index, out_root, output = self._run(
                Path(tmp),
                ["01-null-control", "02-greening-strong"],
                injected,
            )
            self.assertEqual(index["n_entries"], 2)
            self.assertEqual(index["n_errors"], 1)
            self.assertEqual(index["n_ok"], 1)
            self.assertIn("ERROR", output)
            self.assertTrue((out_root / "demo_set.json").is_file())

    def test_audit_nonzero_exit_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            index, _out_root, _output = self._run(
                Path(tmp), ["null"], _fake_injected(), audit_code=1
            )
            self.assertEqual(index["n_errors"], 1)
            self.assertIn("run_audit exited 1", index["entries"][0]["error"])

    def test_main_returns_one_when_an_entry_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            plot_json, cache_dir = _make_source(tmp_path)
            out_root = tmp_path / "demo_out"
            stream = io.StringIO()
            with mock.patch(
                "src.audit.demo_set.make_injected_cache",
                side_effect=RuntimeError("boom"),
            ), contextlib.redirect_stdout(stream), contextlib.redirect_stderr(
                stream
            ):
                code = demo_set.main(
                    [
                        "--source-plot",
                        str(plot_json),
                        "--source-cache-dir",
                        str(cache_dir),
                        "--out-root",
                        str(out_root),
                        "--only",
                        "null",
                    ]
                )
            self.assertEqual(code, 1)
            self.assertTrue((out_root / "demo_set.json").is_file())


class MarkdownTests(unittest.TestCase):
    def test_markdown_is_claim_safe(self):
        index = {
            "source_plot_id": "test_plot",
            "source_cache_dir": "cache",
            "generated_utc": "2026-01-01T00:00:00Z",
            "out_root": "out",
            "n_entries": 1,
            "n_ok": 1,
            "n_errors": 0,
            "n_matches": 1,
            "n_mismatches": 0,
            "n_no_penalty": 0,
            "entries": [
                {
                    "id": "01-null-control",
                    "scenario": "null",
                    "parameters": {},
                    "injection_date": "2022-01-01",
                    "expected_verdict": "needs_field_verification",
                    "actual_verdict": "needs_field_verification",
                    "verdict_match": True,
                    "pdf": None,
                }
            ],
        }
        text = demo_set._render_markdown(index).lower()
        self.assertNotIn("forest", text)
        self.assertNotIn("survival", text)
        self.assertNotIn("legal", text)
        self.assertIn("synthetic", text)


class MissingInputTests(unittest.TestCase):
    def test_missing_scene_index_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            plot_json, _cache_dir = _make_source(tmp_path)
            empty_cache = tmp_path / "empty_cache"
            empty_cache.mkdir()
            stream = io.StringIO()
            with contextlib.redirect_stderr(stream):
                code = demo_set.main(
                    [
                        "--source-plot",
                        str(plot_json),
                        "--source-cache-dir",
                        str(empty_cache),
                        "--out-root",
                        str(tmp_path / "out"),
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("Error running demo set", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
