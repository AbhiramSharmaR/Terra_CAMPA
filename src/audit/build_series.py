"""Phase 2 analysis CLI: python -m src.audit.build_series."""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .baseline import build_baseline, scenes_in_season, read_baseline_features
from .boundary import ingest_boundary
from .cache import (
    PlotPaths,
    build_grid_spec,
    compute_cache_key,
    read_json,
    write_json_atomic,
)
from .charts import (
    render_changes_chart,
    render_inference_chart,
    render_trajectory_chart,
)
from .changes import build_changes, compute_change_baseline
from .config import (
    ConfigError,
    acquisition_fingerprint,
    analysis_fingerprint,
    analysis_key,
    config_hash,
    load_config,
    register_inputs_digest,
)
from .control import select_control
from .cover import baseline_class_mix, build_cover_rows, write_cover_fractions
from .hashing import canonical_json_bytes, sha256_file, sha256_hex
from .inference import (
    run_inference,
    write_did_seasons,
    write_placebo_dids,
    write_placebo_summary,
)
from .inputs import (
    collect_lightweight_hashes,
    collect_scene_hashes,
    used_scene_paths,
    verify_lightweight_inputs,
    verify_scene_inputs,
)
from .persistence import build_persistence
from .regions import (
    build_regions,
    exclude_geometries_from_plot_dir,
    load_grid,
)
from .schemas import (
    PlotInput,
    SchemaError,
    new_audit_result_skeleton,
    validate_audit_result,
)
from .seasons import acquisition_window
from .timeseries import (
    build_annual_summary,
    build_composites,
    build_s1_series,
    build_s2_series,
    combined_seasons,
    read_rainfall,
    write_annual_summary,
    write_s1_series,
    write_s2_series,
)
from .versioning import get_code_version

ANALYSIS_SCHEMA_VERSION = "1.0"
ANALYSIS_MANIFEST = "analysis_manifest.json"


class AnalysisError(RuntimeError):
    """User-facing Phase 2 analysis error."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def planned_outputs(phase: int = 4) -> list[str]:
    outputs = [
        "baseline/baseline_features.tif",
        "baseline/baseline_summary.json",
        "control/control_pixels.tif",
        "control/control.geojson",
        "control/control_report.json",
        "series/s2_series.csv",
        "series/s1_series.csv",
        "series/annual_summary.csv",
        "composites/season_<year>.tif",
        "charts/trajectory.png",
    ]
    if int(phase) >= 3:
        outputs.extend(
            [
                "series/did_seasons.csv",
                "series/placebo_dids.csv",
                "persistence/persistence.json",
                "inference/placebo_summary.json",
                "charts/inference.png",
            ]
        )
    if int(phase) >= 4:
        outputs.extend(
            [
                "changes/change_class.tif",
                "changes/change_first_date.tif",
                "changes/persists.tif",
                "changes/changes.geojson",
                "changes/changes_summary.json",
                "series/cover_fractions.csv",
                "charts/changes.png",
            ]
        )
    return outputs


def resolve_paths(
    plot_path: str | Path,
    cfg: Any,
    out_root: str | Path,
) -> tuple[PlotInput, Any, PlotPaths]:
    plot = PlotInput.from_file(plot_path)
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
    grid = build_grid_spec(
        boundary.report.bbox_utm,
        cfg,
        epsg=boundary.report.utm_epsg,
    )
    cache_key = compute_cache_key(
        boundary.report.boundary_sha256,
        window,
        grid,
        acquisition_fingerprint(cfg),
        None,
    )
    paths = PlotPaths(Path(out_root), plot.plot_id, cache_key)
    return plot, boundary, paths


def _source_statuses(manifest: Mapping[str, Any]) -> dict[str, str]:
    statuses = {}
    for name in ("sentinel2", "worldcover", "sentinel1", "chirps", "hansen"):
        entry = (manifest.get("sources") or {}).get(name) or {}
        statuses[name] = str(entry.get("status", "skipped"))
    return statuses


def _relative(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _hash_outputs(analysis_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in sorted(analysis_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name == ANALYSIS_MANIFEST:
            continue
        hashes[_relative(path, analysis_dir)] = sha256_file(path)
    return hashes


def verify_analysis_manifest(analysis_dir: str | Path) -> list[str]:
    """Return problems with an analysis directory (empty means complete)."""
    folder = Path(analysis_dir)
    manifest_path = folder / ANALYSIS_MANIFEST
    if not manifest_path.is_file():
        return ["analysis_manifest.json is missing"]
    try:
        manifest = read_json(manifest_path)
    except Exception as exc:
        return ["analysis_manifest.json does not parse: %s" % exc]
    problems: list[str] = []
    hashes = manifest.get("file_hashes") or {}
    if not isinstance(hashes, Mapping) or not hashes:
        problems.append("analysis manifest has no file hashes")
        return problems
    for relative, expected in hashes.items():
        path = folder / str(relative)
        if not path.is_file():
            problems.append("missing output: %s" % relative)
            continue
        actual = sha256_file(path)
        if actual != expected:
            problems.append("hash mismatch: %s" % relative)
    return problems


def _manifest_is_complete(analysis_dir: Path) -> bool:
    return not verify_analysis_manifest(analysis_dir)


def _analysis_is_current(analysis_dir: Path, paths: PlotPaths, phase: int) -> bool:
    """Output hashes plus input digests plus heavy-file signatures."""
    if verify_analysis_manifest(analysis_dir):
        return False
    try:
        manifest = read_json(analysis_dir / ANALYSIS_MANIFEST)
    except Exception:
        return False
    if int(manifest.get("phase", 2)) < int(phase):
        return False
    if verify_lightweight_inputs(manifest, paths):
        return False
    if verify_scene_inputs(manifest, paths):
        return False
    return True


def _read_manifest(paths: PlotPaths) -> dict[str, Any]:
    if not paths.manifest.is_file():
        raise AnalysisError(
            "acquisition_manifest.json is missing under %s; run Phase 1 first."
            % paths.cache_dir
        )
    manifest = read_json(paths.manifest)
    sentinel2 = (manifest.get("sources") or {}).get("sentinel2") or {}
    if sentinel2.get("status") != "ok":
        raise AnalysisError(
            "Sentinel-2 acquisition status is %r; Phase 2 requires 'ok'."
            % sentinel2.get("status")
        )
    if manifest.get("cache_key") != paths.cache_key:
        raise AnalysisError("Acquisition manifest cache_key does not match the computed key.")
    return manifest


def _print_dry_run(
    plot: PlotInput,
    paths: PlotPaths,
    cfg: Any,
    manifest: Mapping[str, Any],
    statuses: Mapping[str, str],
    akey: str,
    phase: int = 4,
) -> None:
    print("GeoSpectra Phase %d analysis plan (dry run)" % int(phase))
    print("  Plot: %s (%s)" % (plot.plot_id, plot.name))
    print("  Cache dir: %s" % paths.cache_dir)
    print("  Cache key: %s" % paths.cache_key)
    print("  Analysis key: %s" % akey)
    print("  Analysis dir: %s" % (paths.plot_dir / "analysis" / akey))
    print("  Sources:")
    for name in ("sentinel2", "worldcover", "sentinel1", "chirps", "hansen"):
        print("    %-10s %s" % (name, statuses.get(name, "?")))
    index = read_json(paths.s2_index) if paths.s2_index.is_file() else {"scenes": []}
    scenes = list(index.get("scenes") or [])
    seasons = combined_seasons(plot, cfg)
    print("  Seasons (written scenes):")
    for season in seasons:
        selected = scenes_in_season(scenes, season["start"], season["end"])
        kind = "baseline" if season.get("is_baseline") else "audit"
        print(
            "    %s %s..%s %s: %d scene(s)"
            % (kind, season["start"], season["end"], season["year"], len(selected))
        )
    print("  Planned outputs:")
    for relative in planned_outputs(phase):
        print("    %s" % relative)
    print("  No files were written and no network requests were made (dry run).")


def _control_mask_from_report(report: Mapping[str, Any], shape: tuple[int, int]) -> np.ndarray:
    mask = report.get("_selected_mask")
    if isinstance(mask, np.ndarray):
        return mask.astype(bool)
    return np.zeros(shape, dtype=bool)


def _baseline_reference(seasons: Sequence[Mapping[str, Any]], region: str) -> float | None:
    values = []
    for season in seasons:
        if not season.get("is_baseline"):
            continue
        value = (season.get(region) or {}).get("ndvi_mean")
        if value is not None:
            values.append(float(value))
    if not values:
        return None
    return float(np.mean(values))


def _as_optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _season_entry_with_changes(
    season: Mapping[str, Any],
    plot_base: float | None,
    control_base: float | None,
) -> dict[str, Any]:
    plot_ndvi = _as_optional_float((season.get("plot") or {}).get("ndvi_mean"))
    control_ndvi = _as_optional_float((season.get("control") or {}).get("ndvi_mean"))
    plot_change = (
        plot_ndvi - plot_base
        if plot_ndvi is not None and plot_base is not None
        else None
    )
    control_change = (
        control_ndvi - control_base
        if control_ndvi is not None and control_base is not None
        else None
    )
    did = (
        plot_change - control_change
        if plot_change is not None and control_change is not None
        else None
    )
    rain = season.get("rain") or {}
    return {
        "year": int(season["year"]),
        "is_baseline": bool(season.get("is_baseline")),
        "complete": bool(season.get("complete")),
        "phase_mode": season.get("phase_mode"),
        "years_since_planting": season.get("years_since_planting"),
        "plot": dict(season.get("plot") or {}),
        "control": dict(season.get("control") or {}),
        "plot_ndvi_change_vs_baseline": plot_change,
        "control_ndvi_change_vs_baseline": control_change,
        "did_ndvi_point_estimate": did,
        "rain": {
            "window_mm": rain.get("window_mm"),
            "window_anom_pct": rain.get("window_anom_pct"),
            "prev_monsoon_mm": rain.get("prev_monsoon_mm"),
            "prev_monsoon_anom_pct": rain.get("prev_monsoon_anom_pct"),
        },
    }


def _control_section(report: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "method",
        "ring_inner_m",
        "ring_outer_m",
        "k",
        "caliper_std",
        "n_ring_pixels",
        "exclusions",
        "n_candidates",
        "n_selected",
        "n_plot_pixels_valid",
        "matched_plot_fraction",
        "smd_before",
        "smd_after",
        "quality",
        "warnings",
    )
    return {key: report.get(key) for key in keys}


def _baseline_section(summary: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "seasons",
        "n_scenes",
        "ndvi_mean",
        "ndvi_p10",
        "ndvi_p50",
        "ndvi_p90",
        "bsi_mean",
        "ndbi_mean",
        "valid_plot_pixels",
        "reliability",
    )
    payload = {key: summary.get(key) for key in keys}
    payload["class_mix"] = None
    return payload


def run_analysis(
    plot_path: str | Path,
    cfg: Any,
    *,
    out_root: str | Path = Path("data") / "audit",
    exclude_plots_dir: str | Path | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
    phase: int = 2,
) -> dict[str, Any]:
    """Run or plan the analysis for one plot.

    ``phase=2`` keeps the historical Phase 2 behaviour used by the existing
    test suite.  The CLI defaults to ``phase=4`` so one command produces every
    phase's outputs.
    """
    try:
        phase_number = int(phase)
    except (TypeError, ValueError) as exc:
        raise AnalysisError("phase must be 2, 3 or 4.") from exc
    if phase_number not in (2, 3, 4):
        raise AnalysisError("phase must be 2, 3 or 4.")
    plot, boundary, paths = resolve_paths(plot_path, cfg, out_root)
    manifest = _read_manifest(paths)
    statuses = _source_statuses(manifest)
    warnings: list[str] = list(manifest.get("warnings") or [])

    # The analysis key includes a digest of the lightweight inputs.  The dry
    # run computes it without writing the hash sidecar.
    lightweight_hashes, inputs_digest = collect_lightweight_hashes(
        paths, write_cache=not dry_run
    )
    register_inputs_digest(paths.cache_key, cfg, inputs_digest)
    akey = analysis_key(paths.cache_key, cfg, inputs_digest)
    analysis_dir = paths.plot_dir / "analysis" / akey

    if dry_run:
        _print_dry_run(plot, paths, cfg, manifest, statuses, akey, phase_number)
        return {
            "status": "dry_run",
            "plot_id": plot.plot_id,
            "cache_key": paths.cache_key,
            "cache_dir": str(paths.cache_dir),
            "analysis_key": akey,
            "inputs_digest": inputs_digest,
            "analysis_dir": str(analysis_dir),
            "sources_status": statuses,
        }

    if not overwrite and _analysis_is_current(analysis_dir, paths, phase_number):
        print("Analysis is up to date: %s" % analysis_dir)
        return {
            "status": "up_to_date",
            "plot_id": plot.plot_id,
            "cache_key": paths.cache_key,
            "analysis_key": akey,
            "inputs_digest": inputs_digest,
            "analysis_dir": str(analysis_dir),
            "manifest": str(analysis_dir / ANALYSIS_MANIFEST),
            "warnings": warnings,
        }

    if analysis_dir.exists():
        shutil.rmtree(analysis_dir)
    folders = ["baseline", "control", "series", "composites", "charts"]
    if phase_number >= 3:
        folders.extend(["persistence", "inference"])
    if phase_number >= 4:
        folders.append("changes")
    for folder in folders:
        (analysis_dir / folder).mkdir(parents=True, exist_ok=True)

    for name in ("worldcover", "sentinel1", "chirps", "hansen"):
        if statuses.get(name) != "ok":
            warnings.append(
                "Source %s status is %r; analysis output degrades gracefully."
                % (name, statuses.get(name))
            )

    baseline = build_baseline(
        paths, cfg, plot_input=plot, out_dir=analysis_dir
    )
    exclude_geometries = []
    if exclude_plots_dir is not None:
        exclude_geometries = exclude_geometries_from_plot_dir(
            exclude_plots_dir,
            cfg,
            load_grid(paths),
            skip_plot_id=plot.plot_id,
        )
    regions = build_regions(paths, cfg, exclude_geometries=exclude_geometries)
    control = select_control(
        paths,
        cfg,
        plot_input=plot,
        regions=regions,
        baseline_features=baseline["features"],
        out_dir=analysis_dir,
        write=True,
    )
    control_mask = _control_mask_from_report(control, regions.plot_mask.shape)
    control_for_result = {key: value for key, value in control.items() if not key.startswith("_")}

    s2_rows = build_s2_series(
        paths,
        cfg,
        plot_mask=regions.plot_mask,
        control_mask=control_mask,
        plot_id=plot.plot_id,
    )
    write_s2_series(analysis_dir / "series" / "s2_series.csv", s2_rows)

    s1_rows: list[dict[str, Any]] = []
    s1_written = False
    if paths.s1_index.is_file() and statuses.get("sentinel1") == "ok":
        try:
            s1_rows = build_s1_series(
                paths,
                cfg,
                plot_mask=regions.plot_mask,
                control_mask=control_mask,
                plot_id=plot.plot_id,
            )
            write_s1_series(analysis_dir / "series" / "s1_series.csv", s1_rows)
            s1_written = True
        except Exception as exc:
            warnings.append("Sentinel-1 series skipped: %s" % exc)
    else:
        warnings.append("Sentinel-1 series skipped: s1/index.json missing or source not ok.")

    composites = build_composites(
        paths, cfg, plot, out_dir=analysis_dir
    )
    for season in composites:
        if season.get("reason"):
            warnings.append(
                "Season %s has no composite: %s" % (season.get("year"), season["reason"])
            )

    season_entries, annual_rows = build_annual_summary(
        paths,
        cfg,
        composites,
        plot_mask=regions.plot_mask,
        control_mask=control_mask,
        out_dir=analysis_dir,
    )
    write_annual_summary(analysis_dir / "series" / "annual_summary.csv", annual_rows)

    rainfall = read_rainfall(paths)
    chart_warnings = render_trajectory_chart(
        analysis_dir / "charts" / "trajectory.png",
        s2_rows=s2_rows,
        s1_rows=s1_rows,
        seasons=season_entries,
        control_report=control_for_result,
        plantation_start_date=plot.plantation_start_date,
        rainfall=rainfall,
        study_window=manifest.get("window") or {},
    )
    warnings.extend(chart_warnings)

    plot_base = _baseline_reference(season_entries, "plot")
    control_base = _baseline_reference(season_entries, "control")
    trajectory_seasons = [
        _season_entry_with_changes(season, plot_base, control_base)
        for season in season_entries
    ]

    files = {
        "s2_series": _relative(analysis_dir / "series" / "s2_series.csv", paths.plot_dir),
        "s1_series": (
            _relative(analysis_dir / "series" / "s1_series.csv", paths.plot_dir)
            if s1_written
            else None
        ),
        "annual_summary": _relative(
            analysis_dir / "series" / "annual_summary.csv", paths.plot_dir
        ),
        "chart": _relative(analysis_dir / "charts" / "trajectory.png", paths.plot_dir),
    }

    version = get_code_version()
    audit_result = new_audit_result_skeleton(
        plot, boundary.report, cfg, paths.cache_key
    )
    audit_result["run"]["phase_completed"] = 2
    audit_result["baseline"] = _baseline_section(baseline["summary"])
    audit_result["control"] = _control_section(control_for_result)
    audit_result["trajectory"] = {
        "seasons": trajectory_seasons,
        "files": files,
    }
    scene_ids = [
        str(scene.get("scene_id"))
        for scene in (read_json(paths.s2_index).get("scenes") or [])
        if not scene.get("skipped")
    ]
    audit_result["data"] = {
        "cache_key": paths.cache_key,
        "acquisition_manifest_ref": "cache/%s/acquisition_manifest.json" % paths.cache_key[:16],
        "scene_ids": scene_ids,
        "sources_status": statuses,
    }

    did_rows: list[dict[str, Any]] = []
    placebo_rows: list[dict[str, Any]] = []
    persistence_section: dict[str, Any] | None = None
    inference_section: dict[str, Any] | None = None
    if phase_number >= 3:
        rng = np.random.default_rng(int(cfg.bootstrap_seed))
        inference_result = run_inference(
            paths,
            cfg,
            plot,
            analysis_dir=analysis_dir,
            baseline_features=baseline["features"],
            rng=rng,
        )
        did_rows = list(inference_result["rows"])
        placebo_rows = list(inference_result["placebo_rows"])
        write_did_seasons(analysis_dir / "series" / "did_seasons.csv", did_rows)
        write_placebo_dids(analysis_dir / "series" / "placebo_dids.csv", placebo_rows)
        placebo_summary_path = (
            analysis_dir / "inference" / "placebo_summary.json"
        )
        write_placebo_summary(placebo_summary_path, inference_result, cfg)
        persistence_section = build_persistence(
            paths,
            cfg,
            plot,
            analysis_dir=analysis_dir,
            inference_result=inference_result,
            rng=rng,
            plot_mask=regions.plot_mask,
        )
        inference_section = inference_result["audit_section"]
        warnings.extend(inference_result.get("warnings") or [])
        inference_warnings = render_inference_chart(
            analysis_dir / "charts" / "inference.png",
            rows=did_rows,
            placebo_rows=placebo_rows,
            persistence=persistence_section,
            cfg=cfg,
        )
        warnings.extend(inference_warnings)
        files.update(
            {
                "did_seasons": _relative(
                    analysis_dir / "series" / "did_seasons.csv", paths.plot_dir
                ),
                "placebo_dids": _relative(
                    analysis_dir / "series" / "placebo_dids.csv", paths.plot_dir
                ),
                "inference_chart": _relative(
                    analysis_dir / "charts" / "inference.png", paths.plot_dir
                ),
                "persistence": _relative(
                    analysis_dir / "persistence" / "persistence.json", paths.plot_dir
                ),
                "placebo_summary": _relative(
                    placebo_summary_path, paths.plot_dir
                ),
            }
        )
        audit_result["run"]["phase_completed"] = 3
        audit_result["inference"] = inference_section
        audit_result["persistence"] = persistence_section

    cover_rows: list[dict[str, Any]] = []
    if phase_number >= 4:
        change_baseline = compute_change_baseline(paths, cfg, plot)
        change_result = build_changes(
            paths,
            cfg,
            plot,
            analysis_dir=analysis_dir,
            baseline=change_baseline,
        )
        encroachment = change_result["encroachment"]
        warnings.extend(encroachment.get("warnings") or [])
        cover_rows = build_cover_rows(
            analysis_dir,
            cfg,
            plot,
            plot_mask=regions.plot_mask,
            control_mask=control_mask,
            plot_id=plot.plot_id,
        )
        write_cover_fractions(
            analysis_dir / "series" / "cover_fractions.csv", cover_rows
        )
        audit_result["baseline"]["class_mix"] = baseline_class_mix(
            change_baseline["ndvi"],
            change_baseline["bsi"],
            change_baseline["ndbi"],
            regions.plot_mask,
            cfg,
        )
        audit_result["encroachment"] = encroachment
        changes_chart_warnings = render_changes_chart(
            analysis_dir / "charts" / "changes.png",
            summary=change_result["summary"],
            cover_rows=cover_rows,
            cfg=cfg,
        )
        warnings.extend(changes_chart_warnings)
        files.update(
            {
                "change_class": _relative(
                    analysis_dir / "changes" / "change_class.tif", paths.plot_dir
                ),
                "change_first_date": _relative(
                    analysis_dir / "changes" / "change_first_date.tif",
                    paths.plot_dir,
                ),
                "persists": _relative(
                    analysis_dir / "changes" / "persists.tif", paths.plot_dir
                ),
                "changes_geojson": _relative(
                    analysis_dir / "changes" / "changes.geojson", paths.plot_dir
                ),
                "changes_summary": _relative(
                    analysis_dir / "changes" / "changes_summary.json",
                    paths.plot_dir,
                ),
                "cover_fractions": _relative(
                    analysis_dir / "series" / "cover_fractions.csv", paths.plot_dir
                ),
                "changes_chart": _relative(
                    analysis_dir / "charts" / "changes.png", paths.plot_dir
                ),
            }
        )
        audit_result["run"]["phase_completed"] = 4

    audit_result["run"]["code_commit"] = version["commit"]
    audit_result["run"]["code_dirty"] = version["dirty"]
    audit_result["run"]["config_hash"] = config_hash(cfg)
    problems = validate_audit_result(audit_result)
    if problems:
        raise AnalysisError("audit_result.json is invalid: %s" % problems[0])
    write_json_atomic(paths.plot_dir / "audit_result.json", audit_result)

    counts = {
        "scenes_used": {
            "sentinel2": len(scene_ids),
            "sentinel1": max(0, len(s1_rows) // 2),
        },
        "rows": {
            "s2_series": len(s2_rows),
            "s1_series": len(s1_rows),
            "annual_summary": len(annual_rows),
            "did_seasons": len(did_rows),
            "placebo_dids": len(placebo_rows),
        },
    }
    scene_files = collect_scene_hashes(
        paths,
        used_scene_paths(paths, include_sentinel1=bool(s1_written)),
    )
    file_hashes = _hash_outputs(analysis_dir)
    analysis_manifest = {
        "schema_version": ANALYSIS_SCHEMA_VERSION,
        "plot_id": plot.plot_id,
        "cache_key": paths.cache_key,
        "analysis_fingerprint": analysis_fingerprint(cfg),
        "analysis_key": akey,
        "phase": phase_number,
        "inputs_digest": inputs_digest,
        "input_hashes": lightweight_hashes,
        "scene_files": scene_files,
        "code_commit": version["commit"],
        "code_dirty": version["dirty"],
        "config_hash": config_hash(cfg),
        "generated_utc": _utc_now(),
        "counts": counts,
        "file_hashes": file_hashes,
        "sources_status": statuses,
        "warnings": warnings,
    }
    write_json_atomic(analysis_dir / ANALYSIS_MANIFEST, analysis_manifest)
    print("Analysis complete: %s" % analysis_dir)
    return {
        "status": "complete",
        "plot_id": plot.plot_id,
        "cache_key": paths.cache_key,
        "analysis_key": akey,
        "inputs_digest": inputs_digest,
        "phase": phase_number,
        "analysis_dir": str(analysis_dir),
        "manifest": str(analysis_dir / ANALYSIS_MANIFEST),
        "audit_result": str(paths.plot_dir / "audit_result.json"),
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.build_series",
        description="Build zonal series, baseline, control, inference and persistence outputs.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--phase",
        type=int,
        choices=(2, 3, 4),
        default=4,
        help=(
            "Analysis phase to produce (2 = descriptive only, 3 = Phase 2 plus "
            "inference, 4 = all phases plus change detection)."
        ),
    )
    parser.add_argument("--plot", required=True, help="Path to plot.json.")
    parser.add_argument("--config", default=None, help="Optional JSON config override.")
    parser.add_argument(
        "--out-root",
        default=str(Path("data") / "audit"),
        help="Audit output root (must contain the Phase 1 cache).",
    )
    parser.add_argument(
        "--exclude-plots-dir",
        default=None,
        help="Folder of plot.json files whose boundaries are excluded from the control.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Recompute even when a complete analysis manifest exists.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan by reading JSON/CSV metadata only.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
        result = run_analysis(
            args.plot,
            cfg,
            out_root=args.out_root,
            exclude_plots_dir=args.exclude_plots_dir,
            overwrite=bool(args.overwrite),
            dry_run=bool(args.dry_run),
            phase=int(args.phase),
        )
        if result.get("status") in {"complete", "up_to_date", "dry_run"}:
            return 0
        print("Error: analysis did not complete.", file=sys.stderr)
        return 1
    except (ConfigError, SchemaError, AnalysisError) as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 2
    except Exception as exc:
        print("Error: analysis failed: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
