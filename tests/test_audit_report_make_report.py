"""Phase 5B items 2-3 tests: PDF report package and report verifier.

Run with:
    python -m unittest tests.test_audit_report_make_report -v
    python -m pytest tests/test_audit_report_make_report.py -q

Figures are patched out for most tests so the suite stays fast and offline.
One integration test renders the real child-process figures.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.report import make_report
from src.audit.report.summary import validate_summary
from src.audit.report.verify_report import main as verify_main
from src.audit.report.verify_report import verify_report
from tests.test_audit_report_summary import _build_bundle

_FIGURE_TARGETS = (
    "src.audit.report.make_report.render_map_figure",
    "src.audit.report.make_report.render_trajectory_figure",
    "src.audit.report.make_report.render_did_figure",
)


def _patch_figures_ok():
    """Return patches that skip real rendering and use labelled placeholders."""
    patches = [
        mock.patch(target, return_value=(None, []))
        for target in _FIGURE_TARGETS
    ]
    return patches


class _FigurePatchMixin:
    def _build_fast(self, tmp):
        plot_dir, bundle_dir, info = _build_bundle(tmp)
        patches = _patch_figures_ok()
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        result = make_report.build_report(
            str(plot_dir), str(bundle_dir.name), out_root=str(plot_dir.parent)
        )
        return plot_dir, bundle_dir, info, result


class ReportPackageTests(_FigurePatchMixin, unittest.TestCase):
    def test_report_package_is_written_outside_the_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot_dir, bundle_dir, info, result = self._build_fast(tmp)

            self.assertEqual(result["exit_code"], 0)
            self.assertFalse(result["bundle_failed"])
            report_dir = Path(result["report_dir"])
            self.assertEqual(report_dir.parent, plot_dir / "reports")
            self.assertEqual(report_dir.name, bundle_dir.name)
            self.assertNotEqual(report_dir, bundle_dir)
            self.assertTrue((report_dir / "report.pdf").is_file())
            self.assertTrue((report_dir / "summary.json").is_file())
            self.assertTrue((report_dir / "report.json").is_file())
            self.assertTrue((report_dir / "figures").is_dir())

            # The bundle itself must be untouched by reporting.
            self.assertEqual(result["bundle_dir"], str(bundle_dir))

    def test_report_json_matches_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, info, result = self._build_fast(tmp)
            report_dir = Path(result["report_dir"])
            report_info = json.loads(
                (report_dir / "report.json").read_text(encoding="utf-8")
            )
            pdf_bytes = (report_dir / "report.pdf").read_bytes()

            self.assertEqual(report_info["schema_version"], "1.0")
            self.assertEqual(report_info["bundle_id"], bundle_dir.name)
            self.assertEqual(report_info["bundle_sha256"], info["bundle_sha256"])
            self.assertEqual(report_info["bytes"], len(pdf_bytes))
            self.assertRegex(report_info["pdf_sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(
                report_info["qr_payload"],
                r"^geospectra:v1:test_plot:%s:%s$"
                % (re.escape(bundle_dir.name), info["bundle_sha256"]),
            )
            self.assertEqual(
                set(report_info["figures_status"]), {"map", "trajectory", "did"}
            )
            self.assertEqual(
                set(report_info["figure_files"]), {"map", "trajectory", "did"}
            )

    def test_summary_json_in_package_is_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            summary = json.loads(
                (Path(result["report_dir"]) / "summary.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(validate_summary(summary), [])
            self.assertEqual(summary["plot_id"], "test_plot")

    def test_pdf_is_exactly_one_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            data = (Path(result["report_dir"]) / "report.pdf").read_bytes()
            self.assertTrue(data.startswith(b"%PDF"))
            pages = data.count(b"/Type /Page") - data.count(b"/Type /Pages")
            self.assertEqual(pages, 1)

    def test_synthetic_banner_is_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            texts = []
            # Rebuild with the collector so the exact drawn text is captured.
            result = make_report.build_report(
                str(Path(result["report_dir"]).parent.parent),
                str(Path(result["report_dir"]).name),
                texts=texts,
            )
            self.assertIn("SYNTHETIC / INJECTED TEST CASE", texts)

    def test_generated_text_has_no_forbidden_claims(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot_dir, bundle_dir, _info, _result = self._build_fast(tmp)
            texts = []
            make_report.build_report(
                str(plot_dir), str(bundle_dir.name), texts=texts
            )
            joined = "\n".join(texts)
            self.assertNotIn("survival", joined.lower())
            # "forest" is allowed only in the fixed second limitation line.
            forest_lines = [
                line for line in texts if "forest" in line.lower()
            ]
            self.assertTrue(forest_lines)
            for line in forest_lines:
                self.assertIn(line, make_report._FOOTER_LINE_2)
            legal_lines = [
                line for line in texts if "legal determination" in line.lower()
            ]
            for line in legal_lines:
                self.assertIn(line, make_report._FOOTER_LINE_1)

    def test_failed_figure_becomes_labelled_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot_dir, bundle_dir, _info = _build_bundle(tmp)
            failure = ["CHART_FAILED: synthetic test failure"]
            with mock.patch(
                "src.audit.report.make_report.render_map_figure",
                return_value=(None, failure),
            ), mock.patch(
                "src.audit.report.make_report.render_trajectory_figure",
                return_value=(None, failure),
            ), mock.patch(
                "src.audit.report.make_report.render_did_figure",
                return_value=(None, failure),
            ):
                texts = []
                result = make_report.build_report(
                    str(plot_dir), str(bundle_dir.name), texts=texts
                )
            self.assertEqual(result["exit_code"], 0)
            self.assertTrue((Path(result["report_dir"]) / "report.pdf").is_file())
            self.assertIn("MAP FIGURE CHART_FAILED", texts)
            self.assertIn("TRAJECTORY FIGURE CHART_FAILED", texts)
            self.assertIn("DiD FIGURE CHART_FAILED", texts)
            for status in result["report_info"]["figures_status"].values():
                self.assertTrue(status.startswith("failed: CHART_FAILED"))
            self.assertEqual(
                result["report_info"]["figure_files"],
                {"map": None, "trajectory": None, "did": None},
            )

    def test_tampered_bundle_still_produces_report_with_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot_dir, bundle_dir, _info, _result = self._build_fast(tmp)
            # Tamper after the first report so the bundle hash no longer matches.
            with (bundle_dir / "audit_result.json").open("ab") as handle:
                handle.write(b"\n")
            texts = []
            result = make_report.build_report(
                str(plot_dir), str(bundle_dir.name), texts=texts
            )
            self.assertEqual(result["exit_code"], 2)
            self.assertTrue(result["bundle_failed"])
            self.assertTrue(result["verification_problems"])
            self.assertTrue((Path(result["report_dir"]) / "report.pdf").is_file())
            self.assertIn(
                "BUNDLE VERIFICATION FAILED - DO NOT USE FOR DECISIONS", texts
            )

    def test_missing_bundle_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot_dir, _bundle_dir, _info = _build_bundle(tmp)
            result = make_report.build_report(
                str(plot_dir), "does_not_exist", out_root=str(plot_dir.parent)
            )
            self.assertEqual(result["exit_code"], 1)
            self.assertIn("error", result)

    def test_cli_main_returns_zero_and_prints_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot_dir, bundle_dir, _info = _build_bundle(tmp)
            patches = _patch_figures_ok()
            for patch in patches:
                patch.start()
                self.addCleanup(patch.stop)
            import contextlib
            import io

            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = make_report.main([
                    "--plot-dir", str(plot_dir),
                    "--bundle", bundle_dir.name,
                    "--out-root", str(plot_dir.parent),
                ])
            self.assertEqual(code, 0)
            self.assertIn("report.pdf", stream.getvalue())


class RealFigureIntegrationTests(unittest.TestCase):
    def test_real_child_process_figures_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot_dir, bundle_dir, _info = _build_bundle(tmp)
            result = make_report.build_report(
                str(plot_dir), str(bundle_dir.name), out_root=str(plot_dir.parent)
            )
            self.assertEqual(result["exit_code"], 0)
            for kind, path in result["report_info"]["figure_files"].items():
                self.assertIsNotNone(path, result["report_info"]["figures_status"])
                png = Path(result["report_dir"]) / path
                self.assertTrue(png.is_file(), kind)
                self.assertGreater(png.stat().st_size, 1000)


class VerifyReportTests(_FigurePatchMixin, unittest.TestCase):
    def test_fresh_report_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            report_dir = result["report_dir"]
            self.assertEqual(verify_report(report_dir), [])
            self.assertEqual(verify_main([report_dir]), 0)

    def test_tampered_pdf_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            report_dir = Path(result["report_dir"])
            with (report_dir / "report.pdf").open("ab") as handle:
                handle.write(b"\n")
            problems = verify_report(report_dir)
            self.assertTrue(any("pdf_sha256 mismatch" in p for p in problems))

    def test_tampered_report_json_bundle_hash_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            report_dir = Path(result["report_dir"])
            info = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
            info["bundle_sha256"] = "0" * 64
            (report_dir / "report.json").write_text(json.dumps(info), encoding="utf-8")
            problems = verify_report(report_dir)
            self.assertTrue(any("bundle_sha256 mismatch" in p for p in problems))

    def test_bad_qr_payload_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            report_dir = Path(result["report_dir"])
            info = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
            info["qr_payload"] = "not-a-geospectra-payload"
            (report_dir / "report.json").write_text(json.dumps(info), encoding="utf-8")
            problems = verify_report(report_dir)
            self.assertTrue(any("qr_payload" in p for p in problems))

    def test_tampered_bundle_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info, result = self._build_fast(tmp)
            with (bundle_dir / "audit_result.json").open("ab") as handle:
                handle.write(b"\n")
            problems = verify_report(result["report_dir"])
            self.assertTrue(problems)

    def test_missing_package_files_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, _bundle_dir, _info, result = self._build_fast(tmp)
            report_dir = Path(result["report_dir"])
            (report_dir / "report.pdf").unlink()
            self.assertEqual(verify_report(report_dir), ["report.pdf is missing"])
            (report_dir / "report.json").unlink()
            self.assertEqual(verify_report(report_dir), ["report.json is missing"])

    def test_missing_bundle_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info, result = self._build_fast(tmp)
            import shutil

            shutil.rmtree(bundle_dir)
            problems = verify_report(result["report_dir"])
            self.assertTrue(any("bundle" in p for p in problems))
            self.assertEqual(verify_main([result["report_dir"]]), 1)


if __name__ == "__main__":
    unittest.main()
