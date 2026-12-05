"""CLI: python -m src.audit.validation.run_suite

Runs the injection validation suite.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(ROOT))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.validation.run_suite",
        description=(
            "Run the GeoSpectra Phase 5A injection validation suite. "
            "Injects known effects into copies of a real Phase 1 cache and "
            "measures detection performance.  Fully offline."
        ),
    )
    parser.add_argument("--source-plot", required=True, help="Path to source plot.json.")
    parser.add_argument(
        "--config", default=None, help="Optional JSON config override for analysis."
    )
    parser.add_argument(
        "--out-root", required=True, help="Output root directory for injected plots and results."
    )
    parser.add_argument(
        "--source-cache-dir", default=None,
        help=(
            "Path to the Phase 1 cache directory (cache/<key16>/ inside the plot dir). "
            "Defaults to auto-detection from the plot.json."
        ),
    )
    parser.add_argument(
        "--scenarios", nargs="*", default=None,
        help="Scenario names to run (default: all).",
    )
    parser.add_argument(
        "--reps", type=int, default=3, help="Repetitions per scenario x parameter (default 3)."
    )
    parser.add_argument("--quick", action="store_true", help="Use reduced parameter grid.")
    parser.add_argument("--keep", action="store_true", help="Keep injected plot directories.")
    parser.add_argument("--max-runs", type=int, default=None, help="Maximum total runs.")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print the plan and estimated disk use without writing.",
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    from ..config import load_config
    from ..schemas import PlotInput
    from .suite import run_suite

    # Resolve source cache dir
    source_cache_dir = args.source_cache_dir
    if source_cache_dir is None:
        # Auto-detect: find the most recent acquisition_manifest.json
        try:
            plot = PlotInput.from_file(args.source_plot)
            plot_dir = Path(args.source_plot).parent
            # Find cache dirs
            cache_base = plot_dir / "cache"
            if not cache_base.is_dir():
                # Try out-root style
                from ..config import load_config as _lc, acquisition_fingerprint, AuditConfig
                from ..boundary import ingest_boundary
                from ..seasons import acquisition_window
                from ..cache import build_grid_spec, compute_cache_key

                cfg0 = _lc(args.config) if args.config else AuditConfig()
                boundary0 = ingest_boundary(
                    plot.boundary_source, plot_id=plot.plot_id,
                    reported_area_ha=plot.reported_area_ha, cfg=cfg0,
                )
                window0 = acquisition_window(
                    plot.plantation_start_date, plot.audit_end_date,
                    cfg0.baseline_years, cfg0.seasonal_window,
                )
                from ..cache import build_grid_spec as _bgs
                grid0 = _bgs(boundary0.report.bbox_utm, cfg0, epsg=boundary0.report.utm_epsg)
                ck = compute_cache_key(
                    boundary0.report.boundary_sha256, window0, grid0,
                    acquisition_fingerprint(cfg0), None,
                )
                cache_base = plot_dir / "cache" / ck[:16]
            if cache_base.is_dir():
                source_cache_dir = str(cache_base)
            else:
                print(
                    "Error: cannot auto-detect source cache dir; pass --source-cache-dir.",
                    file=sys.stderr,
                )
                return 2
        except Exception as exc:
            print("Error: %s" % exc, file=sys.stderr)
            return 2

    try:
        cfg = load_config(args.config) if args.config else None
        from ..config import AuditConfig
        if cfg is None:
            cfg = AuditConfig()
    except Exception as exc:
        print("Error loading config: %s" % exc, file=sys.stderr)
        return 2

    try:
        result = run_suite(
            source_plot_json=args.source_plot,
            source_cache_dir=source_cache_dir,
            out_root=args.out_root,
            cfg=cfg,
            scenarios=args.scenarios,
            reps=args.reps,
            quick=args.quick,
            keep=args.keep,
            max_runs=args.max_runs,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        print("Error: suite failed: %s" % exc, file=sys.stderr)
        return 1

    if args.dry_run:
        return 0

    print("Suite complete: %s" % result.get("out_dir"))
    print("  runs: %d" % result.get("n_runs", 0))
    if result.get("chart_warning"):
        print("  warning: %s" % result["chart_warning"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
