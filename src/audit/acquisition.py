"""Orchestration from a legal plot boundary to a cached data stack."""

from __future__ import annotations

import importlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .boundary import BoundaryResult, ingest_boundary, write_boundary_outputs
from .cache import (
    PlotPaths,
    build_grid_spec,
    compute_cache_key,
    is_complete,
    make_plot_mask,
    read_json,
    write_json_atomic,
    write_raster_atomic,
)
from .config import AuditConfig, acquisition_fingerprint, config_hash, load_config
from .schemas import MANIFEST_SCHEMA_VERSION, PlotInput, SchemaError
from .seasons import acquisition_window, warn_if_before_s2_reliable
from .versioning import get_code_version

SOURCE_ALIASES = {
    "s2": "s2",
    "sentinel2": "s2",
    "sentinel-2": "s2",
    "worldcover": "worldcover",
    "esa-worldcover": "worldcover",
    "hansen": "hansen",
    "chirps": "chirps",
    "s1": "s1",
    "sentinel1": "s1",
    "sentinel-1": "s1",
}
SOURCE_ORDER = ("s2", "worldcover", "hansen", "chirps", "s1")
SOURCE_KEYS = {
    "s2": "sentinel2",
    "worldcover": "worldcover",
    "hansen": "hansen",
    "chirps": "chirps",
    "s1": "sentinel1",
}
SOURCE_MODULES = {
    "s2": ("src.audit.sources.sentinel2", "run_sentinel2"),
    "worldcover": ("src.audit.sources.worldcover", "run_worldcover"),
    "hansen": ("src.audit.sources.hansen", "run_hansen"),
    "chirps": ("src.audit.sources.chirps", "run_chirps"),
    "s1": ("src.audit.sources.sentinel1", "run_sentinel1"),
}


class AcquisitionError(RuntimeError):
    """User-facing acquisition orchestration error."""


def parse_sources(value: str | Iterable[str] | None) -> list[str]:
    """Normalise source names and return them in priority order."""
    if value is None:
        selected = list(SOURCE_ORDER)
    elif isinstance(value, str):
        selected = [part.strip() for part in value.split(",") if part.strip()]
    else:
        selected = [str(part).strip() for part in value if str(part).strip()]
    if not selected:
        raise AcquisitionError("At least one source must be requested.")
    normalised: set[str] = set()
    for name in selected:
        key = SOURCE_ALIASES.get(name.lower())
        if key is None:
            raise AcquisitionError(
                "Unknown source %r. Choose from: s2, worldcover, hansen, chirps, s1."
                % name
            )
        normalised.add(key)
    return [name for name in SOURCE_ORDER if name in normalised]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _manifest_backup_path(manifest_path: Path) -> Path:
    """Backup sibling used while a new manifest is being built."""
    return manifest_path.with_name(manifest_path.name + ".prev")


def _recover_manifest(manifest_path: Path) -> bool:
    """Recover a manifest from ``.prev`` after an interrupted run.

    If the main manifest exists the backup is stale (the previous run reached
    its final atomic write) and is removed.  If only the backup exists it is
    promoted back to the canonical name.  Returns True when recovery occurred.
    """
    backup = _manifest_backup_path(manifest_path)
    if not backup.exists():
        return False
    if manifest_path.exists():
        try:
            backup.unlink()
        except OSError:
            pass
        return False
    os.replace(backup, manifest_path)
    return True


def _restore_manifest(manifest_path: Path, backup: Path) -> None:
    """Restore the pre-run manifest after a failed acquisition."""
    if not backup.exists():
        return
    try:
        os.replace(backup, manifest_path)
    except OSError:
        # Leave the .prev file in place; startup recovery will retry it.
        pass


def _discard_manifest_backup(backup: Path) -> None:
    if not backup.exists():
        return
    try:
        backup.unlink()
    except OSError:
        pass


def _load_plot_input(plot_input: PlotInput | Mapping[str, Any] | str | Path) -> PlotInput:
    if isinstance(plot_input, PlotInput):
        return plot_input
    if isinstance(plot_input, Mapping):
        return PlotInput.from_dict(plot_input)
    return PlotInput.from_file(plot_input)


def _source_skip(reason: str) -> dict[str, Any]:
    return {
        "status": "skipped",
        "error": None,
        "n_items": 0,
        "dir": None,
        "details": {"reason": reason},
    }


# Sources that must have n_items > 0 to be considered genuinely complete.
# All five produce items (scenes, tiles, rows), so this is the full set.
_ITEM_PRODUCING_SOURCES = frozenset(SOURCE_ORDER)

# Maps the internal short name to the PlotPaths attribute whose existence
# confirms that the source's output is still on disk.
_SOURCE_OUTPUT_ATTR: dict[str, str] = {
    "s2": "s2_dir",
    "worldcover": "worldcover_raster",
    "hansen": "hansen_raster",
    "chirps": "chirps_csv",
    "s1": "s1_dir",
}


def _stale_reason(
    name: str,
    entry: dict[str, Any],
    paths: PlotPaths,
) -> str | None:
    """Return a human-readable staleness reason, or None if the entry is reusable.

    An entry is reusable only when ALL of:
    - ``status == "ok"``
    - ``n_items > 0`` (for sources that must produce items)
    - the source output directory / file still exists on disk
    """
    if entry.get("status") != "ok":
        return "status is %r" % entry.get("status")

    if name in _ITEM_PRODUCING_SOURCES and int(entry.get("n_items") or 0) == 0:
        return "stale manifest entry (n_items=0)"

    attr = _SOURCE_OUTPUT_ATTR.get(name)
    if attr is not None:
        output_path = getattr(paths, attr, None)
        if output_path is not None and not Path(output_path).exists():
            return "files missing"

    return None


def _existing_source_status(paths: PlotPaths, source_key: str, cache_key: str) -> str | None:
    if not paths.manifest.is_file():
        return None
    try:
        payload = read_json(paths.manifest)
    except Exception:
        return None
    if payload.get("cache_key") != cache_key:
        return None
    entry = (payload.get("sources") or {}).get(source_key) or {}
    return entry.get("status")


def _run_source(
    name: str,
    cfg: AuditConfig,
    grid: Any,
    window: Sequence[Any],
    paths: PlotPaths,
    *,
    overwrite: bool,
    max_scenes: int | None,
) -> dict[str, Any]:
    module_name, function_name = SOURCE_MODULES[name]
    module = importlib.import_module(module_name)
    function = getattr(module, function_name)
    if name == "s2":
        result = function(
            cfg,
            grid,
            window,
            paths,
            max_scenes=max_scenes,
            overwrite=overwrite,
        )
    else:
        result = function(
            cfg,
            grid,
            window,
            paths,
            overwrite=overwrite,
        )
    if not isinstance(result, dict):
        raise AcquisitionError("Source %s returned an invalid result." % name)
    result.setdefault("status", "failed")
    result.setdefault("error", None)
    result.setdefault("n_items", 0)
    result.setdefault("dir", None)
    result.setdefault("details", {})
    return result


def _print_plan(
    plot: PlotInput,
    boundary: BoundaryResult,
    grid: Any,
    window: Sequence[Any],
    cache_key: str,
    paths: PlotPaths,
    sources: Sequence[str],
    max_scenes: int | None,
) -> None:
    report = boundary.report
    print("GeoSpectra audit acquisition plan (dry run)")
    print("  Plot: %s (%s)" % (plot.plot_id, plot.name))
    print("  Boundary: %.4f ha geodesic, UTM EPSG:%d" % (report.area_ha, report.utm_epsg))
    print(
        "  Window: %s to %s"
        % (window[0].isoformat(), window[1].isoformat())
    )
    print(
        "  Grid: %d x %d pixels at %.0f m, EPSG:%d"
        % (grid.width, grid.height, float(grid.resolution_m), int(grid.epsg))
    )
    print(
        "  Grid bounds UTM: %.1f %.1f %.1f %.1f"
        % tuple(float(v) for v in grid.bounds_utm)
    )
    print("  Cache key: %s" % cache_key)
    print("  Cache folder: %s" % paths.cache_dir)
    print("  Sources: %s" % ", ".join(sources))
    print("  max_scenes: %s" % (max_scenes if max_scenes is not None else "null"))
    print("  No files were written and no network requests were made (dry run).")


def prepare_plot(
    plot_input: PlotInput | Mapping[str, Any] | str | Path,
    cfg: AuditConfig | None = None,
    *,
    sources: str | Iterable[str] | None = None,
    out_root: str | Path = "data/audit",
    overwrite: bool = False,
    dry_run: bool = False,
    validate_only: bool = False,
    max_scenes: int | None = None,
) -> dict[str, Any]:
    """Validate, plan and (unless dry/validate-only) acquire one plot cache."""
    cfg = cfg or AuditConfig()
    if dry_run and validate_only:
        raise AcquisitionError("--dry-run and --validate-only are mutually exclusive.")
    plot = _load_plot_input(plot_input)
    selected = parse_sources(sources)
    if max_scenes is not None:
        if isinstance(max_scenes, bool) or int(max_scenes) <= 0:
            raise AcquisitionError("max_scenes must be a positive integer.")
        max_scenes = int(max_scenes)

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
        max_scenes,
    )
    paths = PlotPaths(Path(out_root), plot.plot_id, cache_key)
    warnings = list(plot.warnings) + list(boundary.report.warnings)
    warnings.extend(warn_if_before_s2_reliable(window[0], cfg))

    if dry_run:
        _print_plan(plot, boundary, grid, window, cache_key, paths, selected, max_scenes)
        return {
            "status": "dry_run",
            "plot_id": plot.plot_id,
            "cache_key": cache_key,
            "cache_dir": str(paths.cache_dir),
            "window": {"start": window[0].isoformat(), "end": window[1].isoformat()},
            "grid": grid.to_dict(),
            "sources": list(selected),
            "warnings": warnings,
        }

    paths.plot_dir.mkdir(parents=True, exist_ok=True)
    write_json_atomic(paths.plot_json, plot.to_absolute_dict())
    write_boundary_outputs(boundary, paths.plot_dir)

    if validate_only:
        print("Validated plot %s." % plot.plot_id)
        print("  Boundary: %.4f ha geodesic, UTM EPSG:%d" % (
            boundary.report.area_ha, boundary.report.utm_epsg
        ))
        print("  Window: %s to %s" % (window[0].isoformat(), window[1].isoformat()))
        print("  Grid: %d x %d pixels" % (grid.width, grid.height))
        print("  Cache key: %s" % cache_key)
        print("  Boundary outputs: %s" % paths.plot_dir)
        return {
            "status": "validated",
            "plot_id": plot.plot_id,
            "cache_key": cache_key,
            "cache_dir": str(paths.cache_dir),
            "window": {"start": window[0].isoformat(), "end": window[1].isoformat()},
            "grid": grid.to_dict(),
            "sources": list(selected),
            "warnings": warnings,
        }

    if _recover_manifest(paths.manifest):
        print("Recovered interrupted audit manifest: %s" % paths.manifest)

    existing_manifest = None
    if is_complete(paths.cache_dir):
        try:
            existing_manifest = read_json(paths.manifest)
        except Exception:
            existing_manifest = None
    if existing_manifest is not None and existing_manifest.get("cache_key") == cache_key and not overwrite:
        prior_sources = existing_manifest.get("sources") or {}
        # Only "ok" with n_items > 0 and output still on disk means a requested
        # source does not need to run. "skipped", "failed", n_items=0, or missing
        # files must trigger a re-run.
        stale_sources = []
        for name in selected:
            key = SOURCE_KEYS[name]
            entry = prior_sources.get(key) or {}
            reason = _stale_reason(name, entry, paths)
            if reason is not None:
                stale_sources.append((key, reason))
        if not stale_sources:
            # All selected sources are reusable.
            print("Audit cache is up to date: %s" % paths.cache_dir)
            return {
                "status": "up_to_date",
                "plot_id": plot.plot_id,
                "cache_key": cache_key,
                "cache_dir": str(paths.cache_dir),
                "manifest": str(paths.manifest),
                "warnings": warnings,
            }

    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    prior_sources = (existing_manifest or {}).get("sources") or {}
    manifest_backup = _manifest_backup_path(paths.manifest)
    if paths.manifest.exists():
        # Hide the old completion marker while rebuilding, but keep it as a
        # rollback copy.  A crash leaves only the .prev file; the next run
        # promotes it back before checking completeness.
        os.replace(paths.manifest, manifest_backup)
    write_json_atomic(paths.grid_json, grid.to_dict())
    mask, all_touched, n_mask_pixels = make_plot_mask(
        grid, boundary.geometry_utm, int(cfg.min_plot_pixels)
    )
    write_raster_atomic(
        paths.plot_mask,
        mask,
        grid,
        dtype="uint8",
        nodata=0,
        descriptions=("plot_mask",),
        predictor=1,
    )

    source_results: dict[str, dict[str, Any]] = {}
    source_actions: dict[str, str] = {}
    for name in SOURCE_ORDER:
        key = SOURCE_KEYS[name]
        if name not in selected:
            # Not requested: preserve the existing manifest entry so previously
            # acquired/fetched data is never lost. If there is no prior entry,
            # record it as not requested.
            prior_entry = prior_sources.get(key)
            if prior_entry is not None:
                source_results[key] = dict(prior_entry)
            else:
                source_results[key] = _source_skip("not requested")
            source_actions[key] = "not requested"
            continue
        prior_entry = prior_sources.get(key) or {}
        stale = _stale_reason(name, prior_entry, paths)
        if stale is None and not overwrite:
            # Reusable: status "ok", n_items > 0, output exists.
            source_results[key] = dict(prior_entry)
            source_results[key]["details"] = dict(prior_entry.get("details") or {})
            source_results[key]["details"]["reused_existing_status"] = True
            source_actions[key] = "reused"
            continue
        # Must run: stale entry or overwrite requested.
        if stale is not None:
            print("  %s: ran (%s)" % (key, stale))
        try:
            result = _run_source(
                name,
                cfg,
                grid,
                window,
                paths,
                overwrite=overwrite,
                max_scenes=max_scenes,
            )
        except BaseException as exc:
            if name == "s2":
                _restore_manifest(paths.manifest, manifest_backup)
                if not isinstance(exc, Exception):
                    raise
                raise AcquisitionError(
                    "Sentinel-2 acquisition failed: %s" % exc
                ) from exc
            if not isinstance(exc, Exception):
                # KeyboardInterrupt/SystemExit and other BaseExceptions must
                # not leave the old completion marker hidden in .prev.
                _restore_manifest(paths.manifest, manifest_backup)
                raise
            result = {
                "status": "failed",
                "error": "%s: %s" % (type(exc).__name__, exc),
                "n_items": 0,
                "dir": None,
                "details": {},
            }
        if name == "s2" and result.get("status") != "ok":
            _restore_manifest(paths.manifest, manifest_backup)
            raise AcquisitionError(
                "Sentinel-2 acquisition failed: %s"
                % (result.get("error") or "unknown error")
            )
        if result.get("status") == "failed":
            warnings.append(
                "Source %s failed and downstream phases must degrade "
                "gracefully: %s" % (key, result.get("error"))
            )
        # Forward any adapter-level warnings (e.g. ERDDAP beyond-coverage).
        for _w in result.pop("_warnings", []):
            if _w not in warnings:
                warnings.append(_w)
        # Strip internal bookkeeping keys that must not reach the manifest.
        result.pop("beyond", None)
        source_results[key] = result
        source_actions[key] = "ran"

    version = get_code_version()
    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "plot_id": plot.plot_id,
        "cache_key": cache_key,
        "created_utc": _utc_now(),
        "code_commit": version["commit"],
        "code_dirty": version["dirty"],
        "config_hash": config_hash(cfg),
        "acquisition_fingerprint": acquisition_fingerprint(cfg),
        "boundary_sha256": boundary.report.boundary_sha256,
        "window": {"start": window[0].isoformat(), "end": window[1].isoformat()},
        "grid": grid.to_dict(),
        "max_scenes": max_scenes,
        "plot_mask": {
            "all_touched": bool(all_touched),
            "n_pixels": int(n_mask_pixels),
        },
        "sources": source_results,
        "warnings": warnings,
    }
    try:
        write_json_atomic(paths.manifest, manifest)
    except BaseException:
        _restore_manifest(paths.manifest, manifest_backup)
        raise
    _discard_manifest_backup(manifest_backup)
    print("Audit cache complete: %s" % paths.cache_dir)
    for key in ("sentinel2", "worldcover", "hansen", "chirps", "sentinel1"):
        action = source_actions.get(key, "not requested")
        entry = source_results.get(key, {})
        print(
            "  %-10s %-9s items=%s%s"
            % (
                key,
                action,
                entry.get("n_items", 0),
                "" if not entry.get("error") else " error=%s" % entry["error"],
            )
        )
    return {
        "status": "complete",
        "plot_id": plot.plot_id,
        "cache_key": cache_key,
        "cache_dir": str(paths.cache_dir),
        "manifest": str(paths.manifest),
        "sources": source_results,
        "warnings": warnings,
    }
