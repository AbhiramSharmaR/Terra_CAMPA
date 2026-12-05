"""Phase 5A verify_bundle CLI.

Usage:
    python -m src.audit.verify_bundle <bundle_dir> [--log LOG]

Recomputes every file hash, the core hash, the bundle hash and entry hash.
Verifies the log chain end-to-end.
Recomputes the boundary hash from boundary.geojson and compares with
provenance.json AND plot.json.

Reports PASS or a precise list of failures.
Exits nonzero on any failure.

What the hashes prove:
  Tamper-evidence of the bundle and log chain relative to a copy of the log
  someone else holds.  They do NOT prove the imagery is authentic.  There is
  no signing key (signing is future work).  This is NOT a blockchain.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.verify_bundle",
        description=(
            "Verify a GeoSpectra provenance bundle directory. "
            "Reports PASS or a precise list of failures. "
            "Exits nonzero on failure."
        ),
    )
    parser.add_argument("bundle_dir", help="Path to the bundle directory.")
    parser.add_argument(
        "--log",
        default=None,
        help="Path to audit_log.jsonl (defaults to ../../../audit_log.jsonl).",
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    from .provenance import verify_bundle

    bundle_dir = Path(args.bundle_dir)
    if not bundle_dir.is_dir():
        print("Error: bundle directory not found: %s" % bundle_dir, file=sys.stderr)
        return 1

    log_path = args.log
    problems = verify_bundle(bundle_dir, log_path=log_path)

    if not problems:
        print("PASS: bundle %s is consistent." % bundle_dir.name)
        return 0
    else:
        print("FAIL: bundle %s has %d problem(s):" % (bundle_dir.name, len(problems)))
        for problem in problems:
            print("  - %s" % problem)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
