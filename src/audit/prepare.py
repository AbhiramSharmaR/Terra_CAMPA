"""Command line entry point: python -m src.audit.prepare."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .acquisition import AcquisitionError, prepare_plot
from .boundary import BoundaryError
from .cache import CacheError
from .config import ConfigError, load_config
from .schemas import SchemaError
from .seasons import SeasonError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.prepare",
        description=(
            "Validate one audit plot and build a cached, analysis-ready "
            "Phase 1 data stack."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--plot", required=True, help="Path to plot.json.")
    parser.add_argument("--config", default=None, help="Optional JSON config override.")
    parser.add_argument(
        "--sources",
        default="s2,worldcover,hansen,chirps,s1",
        help="Comma-separated sources: s2,worldcover,hansen,chirps,s1.",
    )
    parser.add_argument(
        "--out-root",
        default=str(Path("data") / "audit"),
        help="Audit output root.",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate inputs and write boundary outputs only.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan without writes or network requests.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Rerun requested sources and replace the cache manifest.",
    )
    parser.add_argument(
        "--max-scenes",
        type=int,
        default=None,
        help="Debug limit applied after deduplication (part of the cache key).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
        result = prepare_plot(
            args.plot,
            cfg,
            sources=args.sources,
            out_root=args.out_root,
            overwrite=bool(args.overwrite),
            dry_run=bool(args.dry_run),
            validate_only=bool(args.validate_only),
            max_scenes=args.max_scenes,
        )
        if result.get("status") in {"complete", "up_to_date", "validated", "dry_run"}:
            return 0
        print("Error: audit preparation did not complete.", file=sys.stderr)
        return 1
    except (ConfigError, SchemaError, BoundaryError, AcquisitionError, CacheError, SeasonError) as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 2
    except Exception as exc:
        print("Error: audit preparation failed: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
