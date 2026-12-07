"""Phase 5B item 5 tests: the portfolio runner and overview figure.

Run with:
    python -m unittest tests.test_audit_portfolio -v
    python -m pytest tests/test_audit_portfolio.py -q

Audit and report construction are mocked for speed; one test renders the real
overview figure in the child-process worker.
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

from src.audit import portfolio
from src.audit.config import AuditConfig
from src.audit.report.figures import render_overview_figure

_POLYGON = [
    [
        [77.008, 13.008],
        [77.008, 13.012],
        [77.012, 13.012],
        [77.012, 13.008],
        [77.008, 13.008],
    ]
]


def _write_plot(
    root: Path,
    plot_id: str,
    name: str | None = None,
    synthetic: bool = True,
) -> Path:
    plot_dir = root / plot_id
    plot_dir.mkdir(parents=True)
    payload = {
        "schema_version": "1.0",
        "plot_id": plot_id,
        "name": name or plot_id,
        "boundary": {"geometry": {"type": "Polygon", "coordinates": _POLYGON}},
        "plantation_start_date": "2022-01-01",
        "audit_end_date": "2024-01-01",
        "reported_area_ha": 0.4,
        "synthetic": synthetic,
        "source_note": "test",
        "expected_verdict": None,
        "metadata": {},
    }
    (plot_dir / "plot.json").write_text(json.dumps(payload), encoding="utf-8")
    return plot_dir


def _summary(
    plot_id: str,
    state: str = "on_track",
    confidence: float | None = 0.8,
) -> dict:
    return {
        "schema_version": "1.0",
        "plot": {"id": plot_id, "name": plot_id, "synthetic": True},
        "verdict": {
            "state": state,
            "confidence": confidence,
            "confidence_label": "high" if confidence is not None else "not_applicable",
            "headline": "Test headline",
        },
        "provenance": {"bundle_id": "b1", "bundle_sha256": "a" * 64},
    }


def _write_fake_report(
    plot_dir: Path,
    bundle_id: str = "b1",
    state: str = "on_track",
    confidence: float | None = 0.8,
    generated: str = "2026-01-01T00:00:00Z",
) -> Path:
    report_dir = plot_dir / "reports" / bundle_id
    report_dir.mkdir(parents=True)
    (report_dir / "summary.json").write_text(
        json.dumps(_summary(plot_dir.name, state, confidence)), encoding="utf-8"
    )
    (report_dir / "report.json").write_text(
        json.dumps(
            {
                "generated_utc": generated,
                "bundle_id": bundle_id,
                "bundle_sha256": "a" * 64,
                "figures_status": {
                    "map": "ok",
                    "trajectory": "ok",
                    "did": "ok",
                },
            }
        ),
        encoding="utf-8",
    )
    (report_dir / "report.pdf").write_bytes(b"%PDF-1.4\n")
    return report_dir


def _fake_build(plot_dir, bundle_id="latest", out_root=None, texts=None):
    report_dir = Path(plot_dir) / "reports" / "b1"
    report_dir.mkdir(parents=True, exist_ok=True)
    summary = _summary(Path(plot_dir).name, "likely_non_compliant", 0.7)
    (report_dir / "summary.json").write_text(
        json.dumps(summary), encoding="utf-8"
    )
    (report_dir / "report.json").write_text(
        json.dumps(
            {
                "generated_utc": "2026-02-01T00:00:00Z",
                "bundle_id": "b1",
                "bundle_sha256": "a" * 64,
                "figures_status": {"map": "ok", "trajectory": "ok", "did": "ok"},
            }
        ),
        encoding="utf-8",
    )
    (report_dir / "report.pdf").write_bytes(b"%PDF-1.4\n")
    return {
        "exit_code": 0,
        "bundle_failed": False,
        "verification_problems": [],
        "bundle_dir": str(Path(plot_dir) / "bundles" / "b1"),
        "report_dir": str(report_dir),
        "summary": summary,
        "report_info": {
            "bundle_id": "b1",
            "bundle_sha256": "a" * 64,
            "figures_status": {"map": "ok", "trajectory": "ok", "did": "ok"},
        },
    }


def _quiet(func, *args, **kwargs):
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        result = func(*args, **kwargs)
    return result, stream.getvalue()


class DiscoverTests(unittest.TestCase):
    def test_discovers_immediate_plot_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_plot(root, "plot_two")
            _write_plot(root, "plot_one")
            (root / "not_a_plot").mkdir()
            plots = portfolio.discover_plots(root)
            self.assertEqual([path.name for path in plots], ["plot_one", "plot_two"])

    def test_single_plot_directory_is_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plot_dir = _write_plot(root, "plot_one")
            self.assertEqual(portfolio.discover_plots(plot_dir), [plot_dir])

    def test_missing_directory_raises(self):
        with self.assertRaises(FileNotFoundError):
            portfolio.discover_plots(Path(tempfile.gettempdir()) / "no_such_plots")


class ReuseTests(unittest.TestCase):
    def test_valid_report_is_reused_without_audit_or_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plot_dir = _write_plot(root, "plot_one")
            report_dir = _write_fake_report(plot_dir)
            with mock.patch(
                "src.audit.portfolio.verify_report", return_value=[]
            ), mock.patch(
                "src.audit.run_audit.main",
                side_effect=AssertionError("audit must not run"),
            ), mock.patch(
                "src.audit.report.make_report.build_report",
                side_effect=AssertionError("report must not rebuild"),
            ):
                index, _output = _quiet(
                    portfolio.run_portfolio,
                    root,
                    root / "portfolio",
                    cfg=AuditConfig(),
                    reuse=True,
                    make_figures=False,
                )
            self.assertEqual(index["n_plots"], 1)
            self.assertEqual(index["n_ok"], 1)
            self.assertEqual(index["n_reused"], 1)
            entry = index["entries"][0]
            self.assertEqual(entry["plot_id"], "plot_one")
            self.assertEqual(entry["verdict_state"], "on_track")
            self.assertTrue(entry["reused"])
            self.assertEqual(Path(entry["report_dir"]), report_dir)
            self.assertTrue((root / "portfolio" / "portfolio.json").is_file())
            self.assertTrue((root / "portfolio" / "portfolio.md").is_file())

    def test_invalid_report_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_plot(root, "plot_one")
            _write_fake_report(root / "plot_one")
            with mock.patch(
                "src.audit.portfolio.verify_report", return_value=["bad pdf"]
            ), mock.patch(
                "src.audit.run_audit.main", return_value=0
            ) as audit_main, mock.patch(
                "src.audit.report.make_report.build_report", side_effect=_fake_build
            ):
                index, _output = _quiet(
                    portfolio.run_portfolio,
                    root,
                    root / "portfolio",
                    cfg=AuditConfig(),
                    reuse=True,
                    make_figures=False,
                )
            self.assertEqual(audit_main.call_count, 1)
            entry = index["entries"][0]
            self.assertFalse(entry["reused"])
            self.assertEqual(entry["verdict_state"], "likely_non_compliant")

    def test_missing_report_is_built(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_plot(root, "plot_one")
            with mock.patch(
                "src.audit.run_audit.main", return_value=0
            ) as audit_main, mock.patch(
                "src.audit.report.make_report.build_report", side_effect=_fake_build
            ):
                index, _output = _quiet(
                    portfolio.run_portfolio,
                    root,
                    root / "portfolio",
                    cfg=AuditConfig(),
                    reuse=True,
                    make_figures=False,
                )
            self.assertEqual(audit_main.call_count, 1)
            self.assertEqual(index["n_ok"], 1)
            self.assertFalse(index["entries"][0]["reused"])

    def test_entry_error_does_not_stop_other_plots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plot_a = _write_plot(root, "plot_one")
            _write_fake_report(plot_a)
            _write_plot(root, "plot_two")
            with mock.patch(
                "src.audit.portfolio.verify_report", return_value=[]
            ), mock.patch(
                "src.audit.run_audit.main", return_value=1
            ):
                index, output = _quiet(
                    portfolio.run_portfolio,
                    root,
                    root / "portfolio",
                    cfg=AuditConfig(),
                    reuse=True,
                    make_figures=False,
                )
            self.assertEqual(index["n_plots"], 2)
            self.assertEqual(index["n_ok"], 1)
            self.assertEqual(index["n_errors"], 1)
            self.assertIn("ERROR", output)
            errors = [entry for entry in index["entries"] if entry["error"]]
            self.assertEqual(len(errors), 1)
            self.assertIn("run_audit exited 1", errors[0]["error"])


class OverviewTests(unittest.TestCase):
    def test_overview_rows_are_passed_to_the_figure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plot_dir = _write_plot(root, "plot_one", name="Plot One")
            _write_fake_report(plot_dir, state="needs_field_verification", confidence=None)
            figure = mock.Mock(return_value=(Path("overview.png"), []))
            with mock.patch(
                "src.audit.portfolio.verify_report", return_value=[]
            ), mock.patch(
                "src.audit.portfolio.render_overview_figure", figure
            ):
                index, _output = _quiet(
                    portfolio.run_portfolio,
                    root,
                    root / "portfolio",
                    cfg=AuditConfig(),
                    reuse=True,
                    make_figures=True,
                )
            self.assertEqual(index["overview_status"], "ok")
            self.assertTrue(str(index["overview_png"]).endswith("overview.png"))
            rows = figure.call_args.kwargs["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], "needs_field_verification")
            self.assertIsNone(rows[0]["confidence"])

    def test_overview_failure_is_recorded_but_portfolio_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plot_dir = _write_plot(root, "plot_one")
            _write_fake_report(plot_dir)
            with mock.patch(
                "src.audit.portfolio.verify_report", return_value=[]
            ), mock.patch(
                "src.audit.portfolio.render_overview_figure",
                return_value=(None, ["CHART_FAILED: boom"]),
            ):
                index, _output = _quiet(
                    portfolio.run_portfolio,
                    root,
                    root / "portfolio",
                    cfg=AuditConfig(),
                    reuse=True,
                    make_figures=True,
                )
            self.assertEqual(index["n_errors"], 0)
            self.assertTrue(index["overview_status"].startswith("failed: CHART_FAILED"))
            self.assertIsNone(index["overview_png"])

    def test_real_overview_figure_renders(self):
        with tempfile.TemporaryDirectory() as tmp:
            png, warnings = render_overview_figure(
                Path(tmp) / "overview.png",
                rows=[
                    {
                        "plot_id": "a",
                        "name": "Alpha",
                        "state": "on_track",
                        "confidence": 0.8,
                        "synthetic": True,
                    },
                    {
                        "plot_id": "b",
                        "name": "Beta",
                        "state": "needs_field_verification",
                        "confidence": None,
                        "synthetic": True,
                    },
                    {
                        "plot_id": "c",
                        "name": "Gamma",
                        "state": "likely_non_compliant",
                        "confidence": 0.6,
                        "synthetic": False,
                    },
                ],
            )
            self.assertIsNotNone(png, warnings)
            self.assertEqual(warnings, [])
            self.assertTrue(Path(png).is_file())
            self.assertGreater(Path(png).stat().st_size, 1000)


class MarkdownTests(unittest.TestCase):
    def test_markdown_is_claim_safe(self):
        index = {
            "plots_dir": "plots",
            "out_dir": "out",
            "n_plots": 1,
            "n_ok": 1,
            "n_errors": 0,
            "n_synthetic": 1,
            "n_reused": 0,
            "state_counts": {"on_track": 1},
            "overview_png": None,
            "overview_status": "skipped",
            "entries": [
                {
                    "plot_id": "plot_one",
                    "name": "Plot One",
                    "synthetic": True,
                    "verdict_state": "on_track",
                    "confidence": 0.8,
                    "reused": False,
                    "pdf": None,
                    "error": None,
                }
            ],
        }
        text = portfolio._render_markdown(index).lower()
        self.assertNotIn("forest", text)
        self.assertNotIn("survival", text)
        self.assertNotIn("legal", text)
        self.assertIn("portfolio overview", text)


class CliTests(unittest.TestCase):
    def test_cli_reuse_no_figures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plot_dir = _write_plot(root, "plot_one")
            _write_fake_report(plot_dir)
            out_dir = root / "portfolio"
            with mock.patch(
                "src.audit.portfolio.verify_report", return_value=[]
            ):
                code, output = _quiet(
                    portfolio.main,
                    [
                        "--plots-dir",
                        str(root),
                        "--out-dir",
                        str(out_dir),
                        "--reuse",
                        "--no-figures",
                    ],
                )
            self.assertEqual(code, 0)
            self.assertIn("Portfolio:", output)
            data = json.loads((out_dir / "portfolio.json").read_text(encoding="utf-8"))
            self.assertEqual(data["overview_status"], "skipped")
            self.assertEqual(data["n_reused"], 1)

    def test_cli_bad_plots_dir_returns_two(self):
        missing = Path(tempfile.gettempdir()) / "gs_no_such_plots_dir"
        code, output = _quiet(portfolio.main, ["--plots-dir", str(missing)])
        self.assertEqual(code, 2)
        self.assertIn("Error building portfolio", output)


if __name__ == "__main__":
    unittest.main()
