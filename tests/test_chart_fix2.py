"""Fix 2 regression tests: validation chart savefig format.

Verifies:
 - Temporary filenames end in .tmp.png (not .png.tmp).
 - format="png" is passed to savefig.
 - charts.py also passes format="png" to its three savefig calls.

Offline only.  Does NOT import matplotlib.pyplot in-process.
"""

from __future__ import annotations

import ast
import inspect
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _get_savefig_calls_in_source(source: str) -> list[ast.Call]:
    """Return all savefig Call AST nodes in the source."""
    tree = ast.parse(source)
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "savefig":
                calls.append(node)
    return calls


def _get_with_name_string_args(source: str) -> list[str]:
    """Return all string arguments passed to .with_name() calls."""
    tree = ast.parse(source)
    results = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "with_name":
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        results.append(arg.value)
    return results


def _get_mkstemp_suffix_values(source: str) -> list[str]:
    """Return all string values of 'suffix' kwargs passed to mkstemp() calls."""
    tree = ast.parse(source)
    results = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "mkstemp":
                for kw in node.keywords:
                    if kw.arg == "suffix" and isinstance(kw.value, ast.Constant):
                        results.append(str(kw.value.value))
    return results


def _savefig_format_kwargs(source: str) -> list[str | None]:
    """Return the format= kwarg value for each savefig call found."""
    calls = _get_savefig_calls_in_source(source)
    formats = []
    for call in calls:
        fmt = None
        for kw in call.keywords:
            if kw.arg == "format" and isinstance(kw.value, ast.Constant):
                fmt = str(kw.value.value)
        formats.append(fmt)
    return formats


class TestValidationChartWorkerSuffix(unittest.TestCase):
    """_chart_worker_validation.py: temp suffix must end with .tmp.png."""

    def setUp(self):
        from src.audit.validation import _chart_worker_validation
        self.source = inspect.getsource(_chart_worker_validation)

    def test_mkstemp_suffix_ends_with_tmp_png(self):
        suffixes = _get_mkstemp_suffix_values(self.source)
        self.assertTrue(
            len(suffixes) >= 1,
            "No mkstemp(suffix=...) call found in _chart_worker_validation.py",
        )
        for suffix in suffixes:
            self.assertTrue(
                suffix.endswith(".tmp.png"),
                "mkstemp suffix %r does not end with .tmp.png" % suffix,
            )

    def test_savefig_called_with_format_png(self):
        formats = _savefig_format_kwargs(self.source)
        self.assertTrue(
            len(formats) >= 1,
            "No savefig() call found in _chart_worker_validation.py",
        )
        for fmt in formats:
            self.assertEqual(
                fmt, "png",
                "savefig called with format=%r, expected 'png'" % fmt,
            )


class TestChartsTrajectorySuffix(unittest.TestCase):
    """charts.py: all three savefig calls must pass format='png'."""

    def setUp(self):
        from src.audit import charts
        self.source = inspect.getsource(charts)

    def test_all_savefig_calls_pass_format_png(self):
        formats = _savefig_format_kwargs(self.source)
        self.assertTrue(
            len(formats) >= 3,
            "Expected >= 3 savefig calls in charts.py, found %d" % len(formats),
        )
        for i, fmt in enumerate(formats):
            self.assertEqual(
                fmt, "png",
                "savefig call %d has format=%r, expected 'png'" % (i, fmt),
            )

    def test_with_name_args_end_with_tmp_png(self):
        # charts.py uses: target.with_name(target.name + ".tmp.png")
        # The string literal ".tmp.png" should appear in the source.
        self.assertIn(
            '".tmp.png"',
            self.source,
            "Expected '.tmp.png' string literal in charts.py for temp filename suffix",
        )
        # Should NOT contain ".png.tmp" (the wrong suffix)
        self.assertNotIn(
            '".png.tmp"',
            self.source,
            "Found '.png.tmp' in charts.py — should be '.tmp.png'",
        )


class TestValidationChartWorkerSavefigMocked(unittest.TestCase):
    """Static source check: format='png' present in _chart_worker_validation."""

    def test_format_png_in_source(self):
        """'format=\"png\"' must appear in _chart_worker_validation.py source."""
        from src.audit.validation import _chart_worker_validation
        source = inspect.getsource(_chart_worker_validation)
        self.assertIn(
            'format="png"',
            source,
            "format='png' not found in _chart_worker_validation.py",
        )

    def test_no_png_tmp_suffix_in_source(self):
        """'.png.tmp' must NOT appear in _chart_worker_validation.py (wrong order)."""
        from src.audit.validation import _chart_worker_validation
        source = inspect.getsource(_chart_worker_validation)
        self.assertNotIn(
            ".png.tmp",
            source,
            "Found wrong suffix '.png.tmp' in _chart_worker_validation.py",
        )

    def test_tmp_png_suffix_in_source(self):
        """'.tmp.png' must appear in _chart_worker_validation.py."""
        from src.audit.validation import _chart_worker_validation
        source = inspect.getsource(_chart_worker_validation)
        self.assertIn(
            ".tmp.png",
            source,
            "Expected '.tmp.png' suffix in _chart_worker_validation.py",
        )


if __name__ == "__main__":
    unittest.main()
