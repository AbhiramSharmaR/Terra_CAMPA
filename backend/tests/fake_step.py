"""Fake pipeline entry point used by fast Phase 2 runner tests.

Invoked by the runner as ``<python> -u backend/tests/fake_step.py <kind> ...``
so tests can exercise streaming, stage detection, cancellation and timeouts
without running the protected pipeline.  It prints the same stable markers the
real CLI emits.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path


def _workspace(value: str | None) -> Path:
    return Path(value) if value else Path.cwd()


def main(argv: list[str]) -> int:
    if not argv:
        print("Error: missing step kind", file=sys.stderr)
        return 2
    kind = argv[0]
    workspace = _workspace(argv[1] if len(argv) > 1 else None)

    if kind == "inspect_cache":
        print("Grid consistency: all cached rasters share the manifest grid.")
        return 0

    if kind == "build_series":
        analysis = workspace / "analysis" / "faketestkey0001"
        (analysis / "charts").mkdir(parents=True, exist_ok=True)
        (analysis / "series").mkdir(parents=True, exist_ok=True)
        (analysis / "charts" / "trajectory.png").write_bytes(b"\x89PNG-fake")
        (analysis / "series" / "s2_series.csv").write_text(
            "year,ndvi\n2022,0.5\n2023,0.6\n", encoding="utf-8"
        )
        audit_result = {
            "schema_version": "1.0",
            "plot": {"plot_id": "workspace"},
            "run": {"phase_completed": 4},
        }
        (workspace / "audit_result.json").write_text(
            json.dumps(audit_result), encoding="utf-8"
        )
        print("Analysis complete: %s" % analysis)
        return 0

    if kind == "build_series_chart_failed":
        analysis = workspace / "analysis" / "faketestkey0001"
        (analysis / "charts").mkdir(parents=True, exist_ok=True)
        print("CHART_FAILED: trajectory chart could not be rendered")
        print("Analysis complete: %s" % analysis)
        return 0

    if kind == "run_audit":
        verdict_dir = workspace / "analysis" / "faketestkey0001" / "verdict"
        verdict_dir.mkdir(parents=True, exist_ok=True)
        (verdict_dir / "verdict.json").write_text(
            json.dumps(
                {
                    "state": "needs_field_verification",
                    "confidence": None,
                    "confidence_label": "not_applicable",
                    "headline": "Field inspection required.",
                }
            ),
            encoding="utf-8",
        )
        bundle = workspace / "bundles" / "fakebundle0001"
        bundle.mkdir(parents=True, exist_ok=True)
        (bundle / "provenance.json").write_text("{}", encoding="utf-8")
        print("Verdict: needs_field_verification")
        print("  confidence: not applicable (not_applicable)")
        print("  headline: Field inspection required.")
        print("Bundle: %s" % bundle)
        print("  entry_sha256: deadbeef")
        return 0

    if kind == "verify_bundle":
        print("PASS: bundle fakebundle0001 is consistent.")
        return 0

    if kind == "fail":
        print("Error: deliberate failure", file=sys.stderr)
        return 3

    if kind == "sleep":
        seconds = float(argv[1]) if len(argv) > 1 else 30.0
        print("Sleeping for %s seconds" % seconds)
        time.sleep(seconds)
        print("Analysis complete: done")
        return 0

    print("Error: unknown step kind %r" % kind, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
