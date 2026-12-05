"""Offline Phase 2 analysis inspector.

Usage: python -m src.audit.inspect_analysis data/audit/<plot_id>
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from .cache import PlotPaths, read_json
from .build_series import ANALYSIS_MANIFEST, verify_analysis_manifest


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _analysis_dirs(plot_dir: Path) -> list[Path]:
    base = plot_dir / "analysis"
    if not base.is_dir():
        return []
    return sorted(
        [path for path in base.iterdir() if (path / ANALYSIS_MANIFEST).is_file()],
        key=lambda path: path.name,
    )


def _newest_analysis(plot_dir: Path) -> Path | None:
    candidates = []
    for folder in _analysis_dirs(plot_dir):
        try:
            manifest = _load_json(folder / ANALYSIS_MANIFEST)
        except Exception:
            continue
        candidates.append((str(manifest.get("generated_utc", "")), folder.name, folder))
    if not candidates:
        return None
    candidates.sort()
    return candidates[-1][2]


def _rows(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _float(value: Any) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _check_sorted(rows: Sequence[Mapping[str, Any]], name: str) -> list[str]:
    problems = []
    keys = [
        (str(row.get("datetime_utc", "")), str(row.get("scene_id", "")), str(row.get("region", "")))
        for row in rows
    ]
    if keys != sorted(keys):
        problems.append("%s rows are not sorted by (datetime_utc, scene_id, region)." % name)
    return problems


def _check_scene_ids(
    rows: Sequence[Mapping[str, Any]],
    index_path: Path,
    name: str,
) -> list[str]:
    if not index_path.is_file():
        return ["%s scene index is missing: %s" % (name, index_path)]
    index = _load_json(index_path)
    known = {str(scene.get("scene_id")) for scene in index.get("scenes") or []}
    problems = []
    for row in rows:
        scene_id = str(row.get("scene_id", ""))
        if scene_id not in known:
            problems.append("%s row refers to unknown scene_id %s." % (name, scene_id))
            break
    return problems


def _print_control(report: Mapping[str, Any]) -> None:
    print("Control:")
    print(
        "  method=%s quality=%s selected=%s candidates=%s plot_valid=%s"
        % (
            report.get("method"),
            report.get("quality"),
            report.get("n_selected"),
            report.get("n_candidates"),
            report.get("n_plot_pixels_valid"),
        )
    )
    print(
        "  ring=%s px, matched_plot_fraction=%s"
        % (report.get("n_ring_pixels"), report.get("matched_plot_fraction"))
    )
    print(
        "  exclusions=%s"
        % json.dumps(report.get("exclusions") or {}, sort_keys=True)
    )
    print(
        "  smd_before=%s smd_after=%s"
        % (
            json.dumps(report.get("smd_before") or {}, sort_keys=True),
            json.dumps(report.get("smd_after") or {}, sort_keys=True),
        )
    )
    for warning in report.get("warnings") or []:
        print("  warning: %s" % warning)


def _print_baseline(summary: Mapping[str, Any]) -> None:
    print("Baseline:")
    print(
        "  reliability=%s scenes=%s valid_plot_pixels=%s"
        % (
            summary.get("reliability"),
            summary.get("n_scenes"),
            summary.get("valid_plot_pixels"),
        )
    )
    print(
        "  NDVI mean/p10/p50/p90 = %s / %s / %s / %s"
        % (
            summary.get("ndvi_mean"),
            summary.get("ndvi_p10"),
            summary.get("ndvi_p50"),
            summary.get("ndvi_p90"),
        )
    )
    print(
        "  BSI mean=%s NDBI mean=%s"
        % (summary.get("bsi_mean"), summary.get("ndbi_mean"))
    )


def _rows_by_year_region(rows: Sequence[Mapping[str, Any]]) -> None:
    counts: dict[tuple[str, str], int] = {}
    for row in rows:
        year = str(row.get("date", ""))[:4] or "unknown"
        region = str(row.get("region", "?"))
        counts[(year, region)] = counts.get((year, region), 0) + 1
    for (year, region), count in sorted(counts.items()):
        print("    %s %-7s %d" % (year, region, count))


def _annual_table(rows: Sequence[Mapping[str, Any]]) -> None:
    by_season: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("season_start"))
        by_season.setdefault(key, {})[str(row.get("region"))] = row
    baseline_plot: list[float] = []
    baseline_control: list[float] = []
    for key, regions in by_season.items():
        row = regions.get("plot")
        if row and str(row.get("is_baseline")) == "true":
            value = _float(row.get("ndvi_mean"))
            if value is not None:
                baseline_plot.append(value)
        row = regions.get("control")
        if row and str(row.get("is_baseline")) == "true":
            value = _float(row.get("ndvi_mean"))
            if value is not None:
                baseline_control.append(value)
    plot_base = sum(baseline_plot) / len(baseline_plot) if baseline_plot else None
    control_base = sum(baseline_control) / len(baseline_control) if baseline_control else None

    print("Annual summary (descriptive, no inference):")
    print(
        "  %-10s %-9s %-10s %-10s %-10s %-10s %-10s"
        % ("season", "phase", "plotNDVI", "ctrlNDVI", "DiD", "rainAnom%", "monsoon%")
    )
    for key in sorted(by_season):
        regions = by_season[key]
        plot_row = regions.get("plot") or {}
        control_row = regions.get("control") or {}
        is_baseline = str(plot_row.get("is_baseline")) == "true"
        phase = "baseline" if is_baseline else str(plot_row.get("phase_mode") or "audit")
        plot_ndvi = _float(plot_row.get("ndvi_mean"))
        control_ndvi = _float(control_row.get("ndvi_mean"))
        did = None
        if (
            plot_ndvi is not None
            and control_ndvi is not None
            and plot_base is not None
            and control_base is not None
        ):
            did = (plot_ndvi - plot_base) - (control_ndvi - control_base)
        print(
            "  %-10s %-9s %-10s %-10s %-10s %-10s %-10s"
            % (
                key,
                phase,
                "n/a" if plot_ndvi is None else "%.4f" % plot_ndvi,
                "n/a" if control_ndvi is None else "%.4f" % control_ndvi,
                "n/a" if did is None else "%+.4f" % did,
                plot_row.get("rain_window_anom_pct") or "n/a",
                plot_row.get("rain_prev_monsoon_anom_pct") or "n/a",
            )
        )


def inspect_analysis(plot_dir: str | Path) -> int:
    folder = Path(plot_dir)
    if not folder.is_dir():
        print("Error: plot directory not found: %s" % folder, file=sys.stderr)
        return 2
    analysis_dir = _newest_analysis(folder)
    if analysis_dir is None:
        print("Error: no complete analysis manifest under %s." % folder, file=sys.stderr)
        return 2
    problems = verify_analysis_manifest(analysis_dir)
    if problems:
        print("Inconsistency detected in %s:" % analysis_dir, file=sys.stderr)
        for problem in problems:
            print("  %s" % problem, file=sys.stderr)
        return 1
    manifest = _load_json(analysis_dir / ANALYSIS_MANIFEST)
    plot_id = str(manifest.get("plot_id"))
    cache_key = str(manifest.get("cache_key"))
    paths = PlotPaths(folder.parent, plot_id, cache_key)

    print("Plot: %s" % plot_id)
    print("Analysis: %s" % analysis_dir)
    print("Analysis key: %s" % manifest.get("analysis_key"))
    print("Cache key: %s" % cache_key)
    print("Generated: %s" % manifest.get("generated_utc"))
    print("Sources: %s" % json.dumps(manifest.get("sources_status") or {}, sort_keys=True))

    control_path = analysis_dir / "control" / "control_report.json"
    if not control_path.is_file():
        print("Inconsistency: control_report.json is missing.", file=sys.stderr)
        return 1
    _print_control(_load_json(control_path))

    baseline_path = analysis_dir / "baseline" / "baseline_summary.json"
    if not baseline_path.is_file():
        print("Inconsistency: baseline_summary.json is missing.", file=sys.stderr)
        return 1
    _print_baseline(_load_json(baseline_path))

    consistency: list[str] = []
    s2_path = analysis_dir / "series" / "s2_series.csv"
    if not s2_path.is_file():
        consistency.append("series/s2_series.csv is missing")
    else:
        s2_rows = _rows(s2_path)
        print("Sentinel-2 rows by year and region:")
        _rows_by_year_region(s2_rows)
        consistency.extend(_check_sorted(s2_rows, "Sentinel-2 series"))
        consistency.extend(
            _check_scene_ids(s2_rows, paths.s2_index, "Sentinel-2")
        )
    s1_path = analysis_dir / "series" / "s1_series.csv"
    if s1_path.is_file():
        s1_rows = _rows(s1_path)
        print("Sentinel-1 rows by year and region:")
        _rows_by_year_region(s1_rows)
        consistency.extend(_check_sorted(s1_rows, "Sentinel-1 series"))
        consistency.extend(_check_scene_ids(s1_rows, paths.s1_index, "Sentinel-1"))
    else:
        print("Sentinel-1 series: not present (source degraded).")

    annual_path = analysis_dir / "series" / "annual_summary.csv"
    if not annual_path.is_file():
        consistency.append("series/annual_summary.csv is missing")
    else:
        _annual_table(_rows(annual_path))

    chart_path = analysis_dir / "charts" / "trajectory.png"
    chart_failed = any(
        str(warning).startswith("CHART_FAILED")
        for warning in manifest.get("warnings") or []
    )
    if chart_path.is_file():
        print("Chart: %s" % chart_path)
    elif chart_failed:
        print("Chart: missing (a chart failure is recorded in the manifest).")
    else:
        print("Chart: %s (missing)" % chart_path)
        consistency.append("charts/trajectory.png is missing")

    if consistency:
        print("Inconsistency detected:", file=sys.stderr)
        for problem in consistency:
            print("  %s" % problem, file=sys.stderr)
        return 1
    print("All analysis outputs and series references are consistent.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.inspect_analysis",
        description="Inspect a Phase 2 analysis directory without network access.",
    )
    parser.add_argument("plot_dir", help="Path such as data/audit/<plot_id>.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return inspect_analysis(args.plot_dir)
    except Exception as exc:
        print("Error: analysis inspection failed: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
