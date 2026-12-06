"""Regression tests for run_audit console confidence reporting.

Phase 5A data-sufficiency-gated verdicts use ``confidence=None`` with
``confidence_label="not_applicable"``.  The CLI must print that clearly
instead of formatting None with ``%.3f``.
"""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.run_audit import _format_confidence, _print_verdict_summary  # noqa: E402


class TestRunAuditConfidenceReporting(unittest.TestCase):

    def test_numeric_confidence_format_is_unchanged(self):
        self.assertEqual(_format_confidence(0.87654, "high"), "0.877 (high)")

    def test_null_confidence_formats_as_not_applicable(self):
        self.assertEqual(
            _format_confidence(None, "not_applicable"),
            "not applicable (not_applicable)",
        )

    def test_numeric_confidence_console_output(self):
        verdict = {
            "state": "on_track",
            "confidence": 0.8124,
            "confidence_label": "medium",
            "headline": "Trajectory is consistent with the expected outcome.",
        }
        out = io.StringIO()
        with redirect_stdout(out):
            _print_verdict_summary(verdict)

        self.assertEqual(
            out.getvalue(),
            "Verdict: on_track\n"
            "  confidence: 0.812 (medium)\n"
            "  headline: Trajectory is consistent with the expected outcome.\n",
        )

    def test_null_confidence_console_output(self):
        verdict = {
            "state": "needs_field_verification",
            "confidence": None,
            "confidence_label": "not_applicable",
            "headline": "Insufficient data for a confident verdict.",
        }
        out = io.StringIO()
        with redirect_stdout(out):
            _print_verdict_summary(verdict)

        self.assertEqual(
            out.getvalue(),
            "Verdict: needs_field_verification\n"
            "  confidence: not applicable (not_applicable)\n"
            "  headline: Insufficient data for a confident verdict.\n",
        )


if __name__ == "__main__":
    unittest.main()
