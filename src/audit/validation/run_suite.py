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
        "--cache-root", default=None,
        help=(
            "Root directory containing per-plot caches (default: data/audit). "
            "The cache is looked up at <cache-root>/<plot_id>/cache/<key16>. "
            "Ignored when --source-cache-dir is given explicitly."
        ),
    )
    parser.add_argument(
        "--source-cache-dir", default=None,
        help=(
            "Explicit path to the Phase 1 cache directory (cache/<key16>/ inside the "
            "plot dir).  Takes priority over --cache-root auto-detection."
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
    parser.add_argument(
        "--injection-date",
        default=None,
        help=(
            "Explicit ISO injection date (YYYY-MM-DD) applied to every scenario. "
            "Must be after the plantation start and leave at least 6 valid scenes."
        ),
    )
    parser.add_argument("--keep", action="store_true", help="Keep injected plot directories.")
    parser.add_argument("--max-runs", type=int, default=None, help="Maximum total runs.")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print the plan and estimated disk use without writing.",
    )
    return parser


def _resolve_cache_dir(
    source_plot_path: str,
    cache_root: str | None,
    cfg_path: str | None,
) -> str | None:
    """Resolve the Phase 1 cache directory from the plot and config.

    Resolution logic:
      1. Compute the cache key using existing Phase 1 functions.
      2. Look for <cache-root>/<plot_id>/cache/<key16>.
      3. Fall back to searching <cache-root>/<plot_id>/cache/<any 16-hex dir>.

    Returns the resolved path string, or None if not found (with error details
    printed to stderr).
    """
    from ..config import load_config, AuditConfig, acquisition_fingerprint
    from ..schemas import PlotInput
    from ..boundary import ingest_boundary
    from ..seasons import acquisition_window
    from ..cache import build_grid_spec, compute_cache_key

    effective_cache_root = cache_root if cache_root is not None else str(Path("data") / "audit")

    try:
        cfg = load_config(cfg_path) if cfg_path else AuditConfig()
        plot = PlotInput.from_file(source_plot_path)
        plot_id = plot.plot_id

        # Compute cache key (matches the acquisition pipeline)
        boundary = ingest_boundary(
            plot.boundary_source,
            plot_id=plot.plot_id,
            reported_area_ha=plot.reported_area_ha,
            cfg=cfg,
        )
        window = acquisition_window(
            plot.plantation_start_date,
            plot.audit_end_date,
            cfg.baseline_years,
            cfg.seasonal_window,
        )
        grid = build_grid_spec(boundary.report.bbox_utm, cfg, epsg=boundary.report.utm_epsg)
        cache_key = compute_cache_key(
            boundary.report.boundary_sha256,
            window,
            grid,
            acquisition_fingerprint(cfg),
            None,
        )
        key16 = cache_key[:16]

        # Primary location: <cache-root>/<plot_id>/cache/<key16>
        primary = Path(effective_cache_root) / plot_id / "cache" / key16
        if primary.is_dir():
            return str(primary)

        # Fallback: scan <cache-root>/<plot_id>/cache/ for any 16-hex dirs
        cache_base = Path(effective_cache_root) / plot_id / "cache"
        fallback_dirs = []
        if cache_base.is_dir():
            for entry in cache_base.iterdir():
                if entry.is_dir() and len(entry.name) == 16:
                    fallback_dirs.append(entry)

        searched = [str(primary)]
        if fallback_dirs:
            fallback_dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            searched.extend(str(d) for d in fallback_dirs)
            print(
                "Warning: cache key dir %s not found; using most recent: %s"
                % (key16, fallback_dirs[0]),
                file=sys.stderr,
            )
            return str(fallback_dirs[0])

        print(
            "Error: cannot find source cache dir.\n"
            "  Computed key16: %s\n"
            "  Searched:\n%s\n"
            "  Pass --source-cache-dir to override."
            % (key16, "\n".join("    %s" % p for p in searched)),
            file=sys.stderr,
        )
        return None

    except Exception as exc:
        print(
            "Error resolving source cache dir: %s\n"
            "  Pass --source-cache-dir to override." % exc,
            file=sys.stderr,
        )
        return None


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    from ..config import load_config
    from ..schemas import PlotInput
    from .suite import run_suite

    # Resolve source cache dir
    source_cache_dir = args.source_cache_dir
    if source_cache_dir is None:
        source_cache_dir = _resolve_cache_dir(
            args.source_plot,
            args.cache_root,
            args.config,
        )
        if source_cache_dir is None:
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
            injection_date=args.injection_date,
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
