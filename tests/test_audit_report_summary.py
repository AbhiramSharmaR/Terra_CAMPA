"""Phase 5B item 1 tests: the frozen ``summary.json`` contract.

Run with:
    python -m unittest tests.test_audit_report_summary -v
    python -m pytest tests/test_audit_report_summary.py -q

Offline only.  Every bundle is built in a temporary directory; the real
``data/audit`` tree is only read (never written).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.config import AuditConfig
from src.audit.provenance import create_bundle
from src.audit.report.summary import (
    SCHEMA_VERSION,
    build_summary,
    validate_summary,
)
from tests.test_audit_phase5a import _build_minimal_audit_result

EXAMPLES = ROOT / "src" / "audit" / "examples"

_REQUIRED_TOP_KEYS = (
    "schema_version", "plot_id", "name", "synthetic", "injection",
    "source_note", "verdict", "phase_mode", "boundary", "key_metrics",
    "seasons", "hashes", "code", "files", "warnings", "limitations",
    "generated_utc",
)


def _verdict(**overrides):
    verdict = {
        "schema_version": "1.0",
        "state": "on_track",
        "confidence": 0.7,
        "confidence_label": "medium",
        "headline": "Test headline",
        "reasons": ["reason one"],
        "data_sufficiency": {"complete_post_seasons": 2},
        "evidence_summary": {"n_items": 1},
        "evidence": [
            {
                "id": "did",
                "type": "inference",
                "supports": "on_track",
                "statement": "seasonal DiD is positive",
                "value": 0.06,
                "interval": [0.01, 0.11],
                "source_file": "audit_result.json",
                "source_key": "inference.seasons[-1].did",
            }
        ],
        "phase_mode": "greening_trajectory",
        "limitations": ["field verification remains required"],
    }
    verdict.update(overrides)
    return verdict


def _build_bundle(
    tmp: str | Path,
    *,
    audit_result: dict | None = None,
    verdict: dict | None = None,
    write_verdict: bool = True,
    synthetic: bool = True,
    injection: dict | None = None,
):
    """Create a real provenance bundle in a temp plot directory."""
    plot_dir = Path(tmp) / "plot"
    analysis_dir = plot_dir / "analysis" / "key1"
    (analysis_dir / "verdict").mkdir(parents=True, exist_ok=True)

    result = audit_result if audit_result is not None else _build_minimal_audit_result()
    if result.get("verdict") is None:
        result["verdict"] = verdict if verdict is not None else _verdict()
    (plot_dir / "audit_result.json").write_text(
        json.dumps(result), encoding="utf-8"
    )

    boundary = {
        "type": "Feature",
        "properties": {"plot_id": "test_plot"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[77.008, 13.008], [77.008, 13.012],
                              [77.012, 13.012], [77.012, 13.008],
                              [77.008, 13.008]]],
        },
    }
    (plot_dir / "boundary.geojson").write_text(
        json.dumps(boundary), encoding="utf-8"
    )

    plot_json = {
        "schema_version": "1.0",
        "plot_id": "test_plot",
        "name": "Test Plot",
        "boundary": {"path": "boundary.geojson"},
        "plantation_start_date": "2022-01-01",
        "audit_end_date": "2025-04-30",
        "reported_area_ha": 4.0,
        "synthetic": synthetic,
        "source_note": "synthetic test fixture",
        "expected_verdict": None,
        "metadata": {"injection": injection} if injection is not None else {},
    }
    (plot_dir / "plot.json").write_text(
        json.dumps(plot_json), encoding="utf-8"
    )

    manifest = {
        "schema_version": "1.0",
        "analysis_key": "key1",
        "inputs_digest": "b" * 64,
    }
    (analysis_dir / "analysis_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    if write_verdict:
        (analysis_dir / "verdict" / "verdict.json").write_text(
            json.dumps(verdict if verdict is not None else _verdict()),
            encoding="utf-8",
        )

    info = create_bundle(plot_dir, analysis_dir, AuditConfig())
    return plot_dir, Path(info["bundle_dir"]), info


class SummaryExampleTests(unittest.TestCase):
    def test_example_file_is_valid_and_frozen(self):
        path = EXAMPLES / "summary.example.json"
        self.assertTrue(path.is_file(), "summary.example.json is missing")
        summary = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(validate_summary(summary), [])
        self.assertEqual(summary["schema_version"], SCHEMA_VERSION)
        for key in _REQUIRED_TOP_KEYS:
            self.assertIn(key, summary)
        # The example must stay small enough to live with the source tree.
        self.assertLess(path.stat().st_size, 50_000)


class SummaryBuildTests(unittest.TestCase):
    def test_bundle_summary_matches_contract_and_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, info = _build_bundle(tmp)
            summary = build_summary(bundle_dir)

            self.assertEqual(validate_summary(summary), [])
            self.assertEqual(summary["schema_version"], SCHEMA_VERSION)
            self.assertEqual(summary["plot_id"], "test_plot")
            self.assertEqual(summary["name"], "Test Plot")
            self.assertIs(summary["synthetic"], True)
            self.assertEqual(summary["source_note"], "synthetic test fixture")
            self.assertEqual(summary["phase_mode"], "greening_trajectory")
            self.assertEqual(summary["hashes"]["bundle_sha256"], info["bundle_sha256"])
            self.assertEqual(
                summary["hashes"]["result_core_sha256"],
                info["result_core_sha256"],
            )
            self.assertIn("audit_result.json", summary["files"])
            self.assertIn("verdict.json", summary["files"])
            self.assertRegex(
                summary["generated_utc"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
            )
            self.assertEqual(summary["verdict"]["state"], "on_track")
            self.assertEqual(summary["verdict"]["evidence"][0]["id"], "did")

    def test_empty_bundle_gives_nulls_never_invented_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "empty_bundle"
            bundle_dir.mkdir()
            summary = build_summary(bundle_dir)

            self.assertEqual(validate_summary(summary), [])
            self.assertIsNone(summary["plot_id"])
            self.assertIsNone(summary["name"])
            self.assertIsNone(summary["synthetic"])
            self.assertIsNone(summary["injection"])
            self.assertIsNone(summary["phase_mode"])
            self.assertEqual(summary["seasons"], [])
            self.assertEqual(summary["files"], [])
            self.assertEqual(summary["warnings"], [])
            self.assertIsNone(summary["limitations"])
            self.assertIsNone(summary["verdict"]["state"])
            self.assertIsNone(summary["verdict"]["confidence"])
            self.assertIsNone(summary["verdict"]["headline"])
            self.assertIsNone(summary["verdict"]["evidence"])
            self.assertIsNone(summary["boundary"]["area_ha"])
            self.assertEqual(summary["key_metrics"]["n_post_seasons"], 0)
            self.assertIsNone(summary["key_metrics"]["latest_season"])
            self.assertIsNone(summary["key_metrics"]["did"])

    def test_missing_verdict_file_is_null_not_invented(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info = _build_bundle(
                tmp, write_verdict=False
            )
            summary = build_summary(bundle_dir)
            self.assertEqual(validate_summary(summary), [])
            self.assertIsNone(summary["verdict"]["state"])
            self.assertIsNone(summary["verdict"]["confidence_label"])
            self.assertIsNone(summary["verdict"]["reasons"])
            self.assertIsNone(summary["phase_mode"])

    def test_injection_truth_comes_from_plot_metadata(self):
        injection = {
            "name": "decline_from_2022",
            "seed": 1234,
            "parameters": {"start_year": 2022, "magnitude": 0.12},
        }
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info = _build_bundle(
                tmp, synthetic=True, injection=injection
            )
            summary = build_summary(bundle_dir)
            self.assertEqual(summary["injection"], injection)

    def test_non_synthetic_plot_has_null_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info = _build_bundle(
                tmp,
                synthetic=False,
                injection={"name": "ignored", "seed": 1, "parameters": {}},
            )
            summary = build_summary(bundle_dir)
            self.assertIs(summary["synthetic"], False)
            self.assertIsNone(summary["injection"])

    def test_post_seasons_mirror_verdict_gate(self):
        audit_result = _build_minimal_audit_result(n_post_seasons=3)
        # Season 1: baseline, Season 2: incomplete, Season 3: complete post.
        audit_result["inference"]["seasons"][0]["is_baseline"] = True
        audit_result["inference"]["seasons"][0]["years_since_planting"] = 0.0
        audit_result["inference"]["seasons"][1]["complete"] = False
        audit_result["inference"]["seasons"][2]["years_since_planting"] = 2.0
        audit_result["inference"]["seasons"][2]["did"] = 0.09
        audit_result["inference"]["seasons"][2]["ci_low"] = 0.02
        audit_result["inference"]["seasons"][2]["ci_high"] = 0.16
        audit_result["inference"]["placebo"]["seasons"] = {
            "2024": {
                "available": True,
                "robust": {"p05": -0.03, "p95": 0.07},
            }
        }
        audit_result["trajectory"]["seasons"] = [
            {"year": 2024, "plot": {"ndvi_mean": 0.41},
             "control": {"ndvi_mean": 0.33}},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info = _build_bundle(
                tmp, audit_result=audit_result
            )
            summary = build_summary(bundle_dir)

            self.assertEqual(summary["key_metrics"]["n_post_seasons"], 1)
            self.assertEqual(summary["key_metrics"]["latest_season"], 2024)
            self.assertAlmostEqual(summary["key_metrics"]["did"], 0.09)
            self.assertAlmostEqual(summary["key_metrics"]["ci_low"], 0.02)
            self.assertAlmostEqual(summary["key_metrics"]["ci_high"], 0.16)
            self.assertAlmostEqual(summary["key_metrics"]["placebo_p95"], 0.07)
            self.assertAlmostEqual(summary["key_metrics"]["years_since_planting"], 2.0)
            self.assertEqual(len(summary["seasons"]), 1)
            season = summary["seasons"][0]
            self.assertEqual(season["year"], 2024)
            self.assertAlmostEqual(season["did"], 0.09)
            self.assertAlmostEqual(season["plot_ndvi"], 0.41)
            self.assertAlmostEqual(season["control_ndvi"], 0.33)
            self.assertIs(season["rain_confounded"], False)

    def test_change_area_and_control_metrics(self):
        audit_result = _build_minimal_audit_result(enc_area_ha=1.5)
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info = _build_bundle(
                tmp, audit_result=audit_result
            )
            summary = build_summary(bundle_dir)
            self.assertEqual(summary["key_metrics"]["control_quality"], "acceptable")
            self.assertAlmostEqual(
                summary["key_metrics"]["matched_plot_fraction"], 1.0
            )
            class_area = summary["key_metrics"]["change_area_ha_by_class"]
            self.assertAlmostEqual(class_area["built_up_like"], 0.9)
            self.assertAlmostEqual(class_area["bare_or_cleared"], 0.6)

    def test_build_summary_does_not_modify_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plot_dir, bundle_dir, _info = _build_bundle(tmp)

            def snapshot():
                return {
                    path.relative_to(bundle_dir).as_posix():
                        (path.stat().st_size, path.stat().st_mtime_ns)
                    for path in bundle_dir.rglob("*") if path.is_file()
                }

            before = snapshot()
            build_summary(bundle_dir)
            build_summary(bundle_dir)
            self.assertEqual(snapshot(), before)


class SummaryValidationTests(unittest.TestCase):
    def test_missing_top_level_key_is_reported(self):
        summary = build_summary(Path(tempfile.gettempdir()) / "does_not_exist")
        summary.pop("hashes")
        problems = validate_summary(summary)
        self.assertTrue(any("hashes" in problem for problem in problems))

    def test_bad_confidence_is_reported(self):
        summary = build_summary(Path(tempfile.gettempdir()) / "does_not_exist")
        summary["verdict"]["confidence"] = 1.5
        problems = validate_summary(summary)
        self.assertTrue(any("confidence" in problem for problem in problems))

    def test_non_object_summary_is_reported(self):
        self.assertEqual(validate_summary([]), ["summary is not a JSON object"])


if __name__ == "__main__":
    unittest.main()
