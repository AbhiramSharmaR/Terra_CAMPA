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
from .inputs import verify_lightweight_inputs, verify_scene_inputs
from .schemas import COVER_COLUMNS, COVER_STATES, DID_COLUMNS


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
    """Return the newest complete analysis, or the newest manifest-bearing one.

    Phase 2 and Phase 3 directories only differ by the fields in their
    manifest, so both remain readable.  A complete directory is one whose output
    hashes verify; if none verify, the newest manifest-bearing directory is
    returned so the inspector can report the exact inconsistency.
    """
    candidates = []
    for folder in _analysis_dirs(plot_dir):
        try:
            manifest = _load_json(folder / ANALYSIS_MANIFEST)
        except Exception:
            continue
        candidates.append((str(manifest.get("generated_utc", "")), folder.name, folder))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    for _, _, folder in candidates:
        if not verify_analysis_manifest(folder):
            return folder
    return candidates[0][2]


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


def _fmt_optional(value: Any, digits: int = 4) -> str:
    number = _float(value)
    if number is None:
        return "n/a"
    return ("%+." + str(int(digits)) + "f") % number


def _print_inference(plot_dir: Path, manifest: Mapping[str, Any]) -> None:
    """Print the Phase 3 DiD, placebo, pre-trend and persistence summary."""
    result_path = plot_dir / "audit_result.json"
    if not result_path.is_file():
        print("Inference: audit_result.json is missing.")
        return
    try:
        result = _load_json(result_path)
    except Exception as exc:
        print("Inference: audit_result.json does not parse (%s)." % exc)
        return
    inference = result.get("inference")
    if not isinstance(inference, Mapping):
        print("Inference: not present (Phase 2 analysis).")
        return
    print("Inference:")
    print(
        "  method=%s metric=%s ci=%.2f n_boot=%s seed=%s block=%s px"
        % (
            inference.get("method"),
            inference.get("metric"),
            float(inference.get("ci_level") or 0.0),
            inference.get("n_boot"),
            inference.get("seed"),
            inference.get("block_size_px"),
        )
    )
    print(
        "  %-6s %-8s %-8s %-8s %-8s %-6s %-6s %-6s %-6s"
        % ("season", "DiD", "se", "ci_low", "ci_high", "p>0", "plc_p", "mde80", "rain")
    )
    for row in inference.get("seasons") or []:
        if not isinstance(row, Mapping):
            continue
        rain = row.get("rain") or {}
        flag = rain.get("confounded")
        rain_flag = "n/a" if flag is None else ("FLAG" if flag else "ok")
        print(
            "  %-6s %-8s %-8s %-8s %-8s %-6s %-6s %-6s %-6s"
            % (
                row.get("season_year"),
                _fmt_optional(row.get("did")),
                _fmt_optional(row.get("se")),
                _fmt_optional(row.get("ci_low")),
                _fmt_optional(row.get("ci_high")),
                _fmt_optional(row.get("p_boot_gt0"), 3),
                _fmt_optional(row.get("placebo_p"), 3),
                _fmt_optional(row.get("mde_80")),
                rain_flag,
            )
        )
        if rain.get("anomaly_diff_vs_baseline_pp") is not None:
            print(
                "         rain_diff=%s pp metric=%s baseline=%s"
                % (
                    _fmt_optional(rain.get("anomaly_diff_vs_baseline_pp")),
                    rain.get("metric"),
                    rain.get("baseline_year"),
                )
            )
    pretrend = inference.get("pretrend") or {}
    if pretrend.get("available"):
        print(
            "  pretrend: DiD=%s CI=[%s, %s] violation=%s (%s..%s)"
            % (
                _fmt_optional(pretrend.get("did")),
                _fmt_optional(pretrend.get("ci_low")),
                _fmt_optional(pretrend.get("ci_high")),
                pretrend.get("violation"),
                pretrend.get("first_season_year"),
                pretrend.get("last_season_year"),
            )
        )
    else:
        print("  pretrend: unavailable (%s)" % pretrend.get("reason", "unknown"))
    placebo = inference.get("placebo") or {}
    for year, stats in sorted((placebo.get("seasons") or {}).items(), key=lambda item: str(item[0])):
        if not isinstance(stats, Mapping):
            continue
        print(
            "  placebo %s: n_used=%s p=%s sd=%s%s"
            % (
                year,
                stats.get("n_used"),
                _fmt_optional(stats.get("p_two_sided"), 4),
                _fmt_optional(stats.get("sd")),
                "" if stats.get("available") else " (unavailable: %s)" % stats.get("reason"),
            )
        )
    warnings = inference.get("warnings") or []
    for warning in warnings:
        print("  inference warning: %s" % warning)

    persistence = result.get("persistence")
    if isinstance(persistence, Mapping):
        print("Persistence:")
        trend = persistence.get("trend") or {}
        if trend.get("available"):
            print(
                "  trend: slope=%s/yr CI=[%s, %s] MK S=%s tau=%s p=%s (%s)"
                % (
                    _fmt_optional(trend.get("slope_per_year"), 5),
                    _fmt_optional(trend.get("slope_ci_low"), 5),
                    _fmt_optional(trend.get("slope_ci_high"), 5),
                    trend.get("mk_S"),
                    _fmt_optional(trend.get("mk_tau"), 3),
                    _fmt_optional(trend.get("mk_p"), 4),
                    trend.get("mk_method"),
                )
            )
        else:
            print("  trend: unavailable (%s)" % trend.get("reason", "unknown"))
        print(
            "  sustained_share=%s positive_share=%s"
            % (
                _fmt_optional(persistence.get("sustained_share"), 3),
                _fmt_optional(persistence.get("positive_share"), 3),
            )
        )
        for decline in persistence.get("declines") or []:
            print(
                "  decline %s->%s: drop=%s p_drop=%s flagged=%s"
                % (
                    decline.get("from_year"),
                    decline.get("to_year"),
                    _fmt_optional(decline.get("drop")),
                    _fmt_optional(decline.get("p_drop"), 3),
                    decline.get("flagged"),
                )
            )
        changepoint = persistence.get("changepoint") or {}
        if changepoint.get("available"):
            print(
                "  changepoint: split_year=%s shift=%s p=%s"
                % (
                    changepoint.get("split_year"),
                    _fmt_optional(changepoint.get("shift")),
                    _fmt_optional(changepoint.get("p"), 4),
                )
            )
        else:
            print("  changepoint: unavailable (%s)" % changepoint.get("reason", "unknown"))
        hansen = persistence.get("hansen") or {}
        if hansen.get("available"):
            print(
                "  hansen: loss_after_planting=%s px (%.4f ha), planting_year=%s px, "
                "mean_treecover2000=%s"
                % (
                    hansen.get("loss_pixels_after_planting"),
                    float(hansen.get("area_ha") or 0.0),
                    hansen.get("planting_year_loss_pixels"),
                    _fmt_optional(hansen.get("mean_treecover2000"), 2),
                )
            )
            print("  hansen by_year: %s" % json.dumps(hansen.get("by_year") or {}, sort_keys=True))
        else:
            print("  hansen: unavailable (%s)" % hansen.get("reason", "unknown"))


def _print_cover(rows: list[dict[str, Any]]) -> None:
    """Print the Phase 4 cover-state fractions table."""
    plot_rows = [
        row
        for row in rows
        if isinstance(row, Mapping) and str(row.get("region")) == "plot"
    ]
    plot_rows.sort(key=lambda row: int(row.get("season_year", 0)))
    if not plot_rows:
        print("Cover: no cover-state rows found.")
        return
    print("Cover-state mix (plot):")
    print(
        "  %-7s %-22s %-22s %-22s %-22s %-22s %-22s"
        % ("season", "dense", "moderate", "sparse", "bare_soil", "built_up", "other")
    )
    for row in plot_rows:
        print(
            "  %-7s %-22s %-22s %-22s %-22s %-22s %-22s"
            % (
                row.get("season_year"),
                _fmt_optional(row.get("dense_vegetation_fraction")),
                _fmt_optional(row.get("moderate_vegetation_fraction")),
                _fmt_optional(row.get("sparse_vegetation_fraction")),
                _fmt_optional(row.get("bare_soil_fraction")),
                _fmt_optional(row.get("built_up_fraction")),
                _fmt_optional(row.get("other_fraction")),
            )
        )


def _polygons_inside_plot(geojson_path: Path) -> list[str]:
    """Return problem messages for change polygons in changes.geojson."""
    problems: list[str] = []
    import json

    from shapely.geometry import shape

    try:
        collection = json.loads(geojson_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return ["could not parse changes.geojson: %s" % exc]
    features = collection.get("features") or []
    for index, feature in enumerate(features):
        if not isinstance(feature, Mapping):
            continue
        geometry = feature.get("geometry")
        if not geometry:
            continue
        try:
            polygon = shape(geometry)
        except Exception:
            problems.append("changes.geojson feature %d has invalid geometry" % index)
            continue
        if polygon.is_empty:
            continue
        properties = feature.get("properties") or {}
        if properties.get("change_class") not in (
            "built_up_like",
            "bare_or_cleared",
            "vegetation_loss_other",
        ):
            problems.append(
                "changes.geojson feature %d has unknown change_class" % index
            )
        if properties.get("n_pixels") is not None:
            try:
                if int(properties["n_pixels"]) <= 0:
                    problems.append("changes.geojson feature %d has zero pixels" % index)
            except (TypeError, ValueError):
                problems.append("changes.geojson feature %d has non-integer n_pixels" % index)
    return problems


def _print_changes(audit_result: Mapping[str, Any], analysis_dir: Path) -> None:
    """Print the Phase 4 encroachment/changes summary and checks."""
    encroachment = audit_result.get("encroachment")
    if not isinstance(encroachment, Mapping):
        print("Changes: not present (Phase < 4 analysis).")
        return
    print("Changes (Phase 4):")
    summary = encroachment.get("summary") or {}
    totals = summary.get("totals") or {}
    cleaning = summary.get("cleaning") or {}
    persistence = summary.get("persistence") or {}
    calibration = summary.get("calibration") or {}
    print(
        "  available=%s method=%s n_polygons=%s change_pixels=%s change_area_ha=%s"
        % (
            encroachment.get("available"),
            encroachment.get("method"),
            cleaning.get("n_polygons"),
            totals.get("change_pixels"),
            totals.get("change_area_ha"),
        )
    )
    classes_list = summary.get("classes") or []
    print(
        "  classes=%s persistence_min=%s recovery=%s min_patch=%s"
        % (
            len(classes_list) if classes_list else "n/a",
            persistence.get("min_consecutive"),
            persistence.get("recovery_consecutive"),
            cleaning.get("min_patch_px"),
        )
    )
    print(
        "  calibration: n_accepted=%s observed_fraction=%s percentile=%s available=%s"
        % (
            calibration.get("n_accepted"),
            _fmt_optional(calibration.get("observed_fraction")),
            _fmt_optional(calibration.get("observed_percentile_in_placebo")),
            calibration.get("available"),
        )
    )
    s1 = summary.get("s1") or {}
    hansen = summary.get("hansen") or {}
    print(
        "  s1_available=%s s1_seasons=%s hansen_available=%s hansen_loss_px=%s"
        % (
            s1.get("available"),
            s1.get("seasons"),
            hansen.get("available"),
            hansen.get("total_loss_pixels_after_planting"),
        )
    )
    for warning in encroachment.get("warnings") or []:
        print("  changes warning: %s" % warning)
    geojson_path = analysis_dir / "changes" / "changes.geojson"
    if geojson_path.is_file():
        try:
            collection = json.loads(geojson_path.read_text(encoding="utf-8"))
            n_features = len(collection.get("features") or [])
        except Exception:
            n_features = -1
        problems = _polygons_inside_plot(geojson_path)
        if problems:
            print("  polygon checks:")
            for problem in problems:
                print("    %s" % problem)
        elif n_features >= 0:
            print("  changes.geojson: %d feature(s) parsed OK" % n_features)
    else:
        print("  changes.geojson: missing")


def _print_verdict(audit_result: Mapping[str, Any]) -> None:
    """Print the Phase 5 verdict summary if present."""
    verdict = audit_result.get("verdict")
    if not isinstance(verdict, Mapping):
        return
    state = verdict.get("state")
    if state is None:
        return
    print("Verdict (Phase 5):")
    conf = verdict.get("confidence")
    conf_str = "null" if conf is None else str(conf)
    print(
        "  state=%s confidence=%s label=%s phase_mode=%s"
        % (
            state,
            conf_str,
            verdict.get("confidence_label"),
            verdict.get("phase_mode"),
        )
    )
    # Data sufficiency summary
    ds = verdict.get("data_sufficiency")
    if isinstance(ds, Mapping):
        print(
            "  data_sufficiency: passed=%s failed_gates=%s"
            % (ds.get("passed"), ds.get("failed_gates") or [])
        )
    headline = verdict.get("headline")
    if headline:
        print("  headline: %s" % headline)
    for reason in verdict.get("reasons") or []:
        print("  reason: %s" % reason)
    evidence = verdict.get("evidence") or []
    for item in evidence[:5]:
        if not isinstance(item, Mapping):
            continue
        print(
            "  evidence [%s/%s]: %s = %s"
            % (
                item.get("type"),
                item.get("supports"),
                item.get("statement"),
                item.get("value"),
            )
        )
    trace = verdict.get("decision_trace") or []
    if trace:
        print("  decision_trace (%d checks):" % len(trace))
        for entry in trace:
            if not isinstance(entry, Mapping):
                continue
            print(
                "    [%s] %s: %s"
                % (
                    "PASS" if entry.get("passed") else "FAIL",
                    entry.get("check"),
                    entry.get("reason") or entry.get("value"),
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

    input_problems = verify_lightweight_inputs(manifest, paths, write_cache=False)
    input_problems.extend(verify_scene_inputs(manifest, paths, write_cache=False))
    if input_problems:
        print("Inconsistency detected in %s:" % analysis_dir, file=sys.stderr)
        for problem in input_problems:
            print("  %s" % problem, file=sys.stderr)
        return 1

    print("Plot: %s" % plot_id)
    print("Analysis: %s" % analysis_dir)
    print("Analysis key: %s" % manifest.get("analysis_key"))
    print("Phase: %s" % manifest.get("phase", 2))
    print("Inputs digest: %s" % (manifest.get("inputs_digest") or "not recorded (Phase 2)"))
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

    if int(manifest.get("phase", 2)) >= 3:
        did_path = analysis_dir / "series" / "did_seasons.csv"
        if not did_path.is_file():
            consistency.append("series/did_seasons.csv is missing")
        else:
            with did_path.open("r", encoding="utf-8", newline="") as handle:
                header = next(csv.reader(handle), [])
            if tuple(header) != DID_COLUMNS:
                consistency.append("series/did_seasons.csv has the wrong header")
        if not (analysis_dir / "series" / "placebo_dids.csv").is_file():
            consistency.append("series/placebo_dids.csv is missing")
        if not (analysis_dir / "persistence" / "persistence.json").is_file():
            consistency.append("persistence/persistence.json is missing")
        inference_chart = analysis_dir / "charts" / "inference.png"
        inference_failed = any(
            str(warning).startswith("CHART_FAILED")
            and "inference" in str(warning).lower()
            for warning in manifest.get("warnings") or []
        )
        if not inference_chart.is_file() and not inference_failed:
            consistency.append("charts/inference.png is missing")
    if int(manifest.get("phase", 2)) >= 4:
        cover_path = analysis_dir / "series" / "cover_fractions.csv"
        if not cover_path.is_file():
            consistency.append("series/cover_fractions.csv is missing")
        else:
            with cover_path.open("r", encoding="utf-8", newline="") as handle:
                header = next(csv.reader(handle), [])
            if tuple(header) != COVER_COLUMNS:
                consistency.append("series/cover_fractions.csv has the wrong header")
        for relative in (
            "changes/change_class.tif",
            "changes/change_first_date.tif",
            "changes/persists.tif",
            "changes/changes.geojson",
            "changes/changes_summary.json",
        ):
            if not (analysis_dir / relative).is_file():
                consistency.append("%s is missing" % relative)
        changes_chart = analysis_dir / "charts" / "changes.png"
        changes_failed = any(
            str(warning).startswith("CHART_FAILED")
            and "changes" in str(warning).lower()
            for warning in manifest.get("warnings") or []
        )
        if not changes_chart.is_file() and not changes_failed:
            consistency.append("charts/changes.png is missing")
    _print_inference(folder, manifest)

    cover_rows: list[dict[str, Any]] = []
    cover_path = analysis_dir / "series" / "cover_fractions.csv"
    if cover_path.is_file():
        cover_rows = _rows(cover_path)
    _print_cover(cover_rows)

    result_path = folder / "audit_result.json"
    audit_result: Mapping[str, Any] = {}
    if result_path.is_file():
        try:
            audit_result = _load_json(result_path)
        except Exception:
            audit_result = {}
    _print_changes(audit_result, analysis_dir)

    # Print verdict if present (Phase 5).
    _print_verdict(audit_result)

    chart_path = analysis_dir / "charts" / "trajectory.png"
    chart_failed = any(
        str(warning).startswith("CHART_FAILED")
        and "trajectory" in str(warning).lower()
        for warning in manifest.get("warnings") or []
    )
    # Also match generic CHART_FAILED that doesn't name a specific chart.
    chart_failed_generic = any(
        str(warning).startswith("CHART_FAILED")
        and "inference" not in str(warning).lower()
        and "changes" not in str(warning).lower()
        for warning in manifest.get("warnings") or []
    )
    if chart_path.is_file():
        print("Chart (trajectory): %s" % chart_path)
    elif chart_failed or chart_failed_generic:
        print("Chart (trajectory): missing (CHART_FAILED recorded in manifest).")
    else:
        print("Chart (trajectory): %s (missing)" % chart_path)
        consistency.append("charts/trajectory.png is missing")

    if int(manifest.get("phase", 2)) >= 3:
        inference_chart = analysis_dir / "charts" / "inference.png"
        inference_chart_failed = any(
            str(warning).startswith("CHART_FAILED")
            and "inference" in str(warning).lower()
            for warning in manifest.get("warnings") or []
        )
        if inference_chart.is_file():
            print("Chart (inference): %s" % inference_chart)
        elif inference_chart_failed:
            print("Chart (inference): missing (CHART_FAILED recorded in manifest).")

    if int(manifest.get("phase", 2)) >= 4:
        changes_chart = analysis_dir / "charts" / "changes.png"
        changes_chart_failed = any(
            str(warning).startswith("CHART_FAILED")
            and "changes" in str(warning).lower()
            for warning in manifest.get("warnings") or []
        )
        if changes_chart.is_file():
            print("Chart (changes): %s" % changes_chart)
        elif changes_chart_failed:
            print("Chart (changes): missing (CHART_FAILED recorded in manifest).")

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
