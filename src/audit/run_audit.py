"""Phase 5A run_audit CLI.

Usage:
    python -m src.audit.run_audit --plot PLOT [--config CFG] [--out-root DIR] [--overwrite]

Runs Phase 2-4 analysis (via build_series.run_analysis), runs the verdict
engine, writes verdict.json, updates audit_result.json, and creates a
tamper-evident provenance bundle.

Exit codes: 0 success, 1 analysis error, 2 schema/config error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))


def _format_confidence(confidence, confidence_label: str) -> str:
    """Format a verdict confidence for console output.

    Data-sufficiency-gated verdicts intentionally use ``None``; those must
    print a clear "not applicable" message instead of raising TypeError.
    """
    if confidence is None:
        return "not applicable (%s)" % confidence_label
    return "%.3f (%s)" % (confidence, confidence_label)


def _print_verdict_summary(verdict_dict) -> None:
    """Print the verdict summary shown by the CLI."""
    print("Verdict: %s" % verdict_dict["state"])
    print(
        "  confidence: %s"
        % _format_confidence(
            verdict_dict["confidence"],
            verdict_dict["confidence_label"],
        )
    )
    print("  headline: %s" % verdict_dict["headline"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.run_audit",
        description=(
            "Run Phases 2-4 analysis, verdict engine and provenance bundle "
            "for one plot.  Fully offline after Phase 1 acquisition."
        ),
    )
    parser.add_argument("--plot", required=True, help="Path to plot.json.")
    parser.add_argument("--config", default=None, help="Optional JSON config override.")
    parser.add_argument(
        "--out-root",
        default=str(Path("data") / "audit"),
        help="Analysis output root (default: data/audit).",
    )
    parser.add_argument("--overwrite", action="store_true", help="Force reanalysis.")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    from .build_series import run_analysis
    from .cache import read_json
    from .config import load_config, AuditConfig
    from .provenance import create_bundle
    from .schemas import validate_audit_result
    from .verdict import run_verdict, verdict_for_audit_result, write_verdict

    # Load config
    try:
        cfg = load_config(args.config) if args.config else AuditConfig()
    except Exception as exc:
        print("Error loading config: %s" % exc, file=sys.stderr)
        return 2

    # Run Phase 2-4 analysis
    try:
        result = run_analysis(
            args.plot,
            cfg,
            out_root=args.out_root,
            phase=4,
            overwrite=args.overwrite,
        )
    except Exception as exc:
        print("Error: analysis failed: %s" % exc, file=sys.stderr)
        return 1

    if result.get("status") not in ("complete", "up_to_date"):
        print("Error: unexpected analysis status: %s" % result.get("status"), file=sys.stderr)
        return 1

    analysis_dir = Path(result["analysis_dir"])
    plot_dir = analysis_dir.parent.parent  # analysis/<key> -> analysis -> plot_dir

    # Load audit_result
    audit_result_path = plot_dir / "audit_result.json"
    if not audit_result_path.is_file():
        print("Error: audit_result.json not found at %s" % audit_result_path, file=sys.stderr)
        return 1
    try:
        audit_result = read_json(audit_result_path)
    except Exception as exc:
        print("Error reading audit_result.json: %s" % exc, file=sys.stderr)
        return 1

    # Validate
    problems = validate_audit_result(audit_result)
    if problems:
        print("Error: audit_result.json is invalid: %s" % problems[0], file=sys.stderr)
        return 2

    # Run verdict
    try:
        verdict_dict = run_verdict(audit_result, cfg)
    except Exception as exc:
        print("Error running verdict engine: %s" % exc, file=sys.stderr)
        return 1

    # Write verdict.json
    verdict_path = write_verdict(verdict_dict, analysis_dir)
    _print_verdict_summary(verdict_dict)

    # Update audit_result.json with frozen verdict keys + additive Phase 5A keys
    audit_result["verdict"] = verdict_for_audit_result(audit_result, cfg)
    audit_result["run"]["phase_completed"] = 5

    problems = validate_audit_result(audit_result)
    if problems:
        print("Error: audit_result.json invalid after verdict: %s" % problems[0], file=sys.stderr)
        return 2

    from .cache import write_json_atomic
    write_json_atomic(audit_result_path, audit_result)

    # Create provenance bundle
    try:
        bundle_result = create_bundle(
            plot_dir=plot_dir,
            analysis_dir=analysis_dir,
            cfg=cfg,
            audit_result=audit_result,
            verdict_dict=verdict_dict,
        )
    except Exception as exc:
        print("Error creating bundle: %s" % exc, file=sys.stderr)
        return 1

    print("Bundle: %s" % bundle_result["bundle_dir"])
    print("  entry_sha256: %s" % bundle_result["entry_sha256"])
    if bundle_result.get("dirty_warning"):
        print("  %s" % bundle_result["dirty_warning"])

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
