"""Command line interface for the CAMPA site registry.

Usage:
    python -m geocam_api.sites validate
    python -m geocam_api.sites validate --sites-dir path/to/campa_sites
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .registry import SiteRegistry, default_sites_dir


def _validate(args: argparse.Namespace) -> int:
    root = Path(args.sites_dir).expanduser().resolve() if args.sites_dir else default_sites_dir()
    registry = SiteRegistry(root)
    site_ids = registry.site_ids()
    rows = []
    failed = False
    for site_id in site_ids:
        bundle = registry.load(site_id)
        if bundle is None:
            rows.append({"site_id": site_id, "valid": False, "problems": ["site could not be loaded"]})
            failed = True
            continue
        valid = bundle.record is not None and not bundle.problems
        failed = failed or not valid
        rows.append(
            {
                "site_id": site_id,
                "valid": valid,
                "grade": bundle.readiness.grade if bundle.readiness else None,
                "problems": list(bundle.problems),
                "warnings": list(bundle.warnings),
            }
        )

    if args.json:
        print(json.dumps({"sites_dir": str(root), "sites": rows}, indent=2, ensure_ascii=True))
    else:
        print("Sites directory: %s" % root)
        if not rows:
            print("No registered sites found.")
        for row in rows:
            print(
                "%s: %s%s"
                % (
                    row["site_id"],
                    "PASS" if row["valid"] else "FAIL",
                    " (grade %s)" % row["grade"] if row.get("grade") else "",
                )
            )
            for problem in row["problems"]:
                print("  - %s" % problem)
            for warning in row["warnings"]:
                print("  warning: %s" % warning)
    return 1 if failed else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m geocam_api.sites",
        description="Validate the read-only GeoCAM CAMPA site registry.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate", help="Validate every registered site.")
    validate.add_argument(
        "--sites-dir",
        default=None,
        help="Registry root (default: GEOCAM_SITES_DIR or data/campa_sites).",
    )
    validate.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    validate.set_defaults(func=_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
