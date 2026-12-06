"""Offline cache inspector: python -m src.audit.inspect_cache <plot_dir>."""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path
from typing import Mapping, Sequence

import rasterio

from .cache import read_json
from .schemas import GridSpec

import src.data.download_data as dd


def _raster_paths(cache_dir: Path) -> list[Path]:
    paths: list[Path] = []
    for name in ("plot_mask.tif",):
        candidate = cache_dir / name
        if candidate.is_file():
            paths.append(candidate)
    for folder in ("s2", "s1", "worldcover", "hansen"):
        base = cache_dir / folder
        if base.is_dir():
            paths.extend(sorted(base.glob("*.tif")))
    return paths


def _check_grid(path: Path, grid: GridSpec) -> str | None:
    try:
        with rasterio.open(path) as source:
            signature = dd.grid_signature(
                source.crs, source.transform, source.width, source.height
            )
            expected = dd.grid_signature(
                grid.crs, grid.affine, grid.width, grid.height
            )
            if not dd.grids_match(expected, signature):
                return "grid mismatch: %s" % signature
    except Exception as exc:
        return "cannot read raster: %s" % exc
    return None


def inspect_plot(plot_dir: str | Path) -> int:
    folder = Path(plot_dir)
    manifest_path = None
    candidates = sorted(folder.glob("cache/*/acquisition_manifest.json"))
    backups = sorted(folder.glob("cache/*/acquisition_manifest.json.prev"))
    if len(candidates) == 1:
        manifest_path = candidates[0]
    elif len(candidates) > 1:
        print("Inconsistency: multiple cache manifests found under %s." % folder)
        return 1
    if manifest_path is None:
        if backups:
            print(
                "Note: only acquisition_manifest.json.prev exists under %s. "
                "The previous run was interrupted; re-run acquisition to "
                "recover it, or inspect %s directly."
                % (folder, backups[0])
            )
        else:
            print("Error: no acquisition_manifest.json found under %s." % folder)
        return 2
    try:
        manifest = read_json(manifest_path)
    except Exception as exc:
        print("Error: manifest does not parse: %s" % exc)
        return 1
    cache_dir = manifest_path.parent
    if backups:
        print(
            "Note: backup manifest present at %s; it is ignored because the "
            "canonical manifest exists." % backups[0]
        )
    grid_path = cache_dir / "grid.json"
    if not grid_path.is_file():
        print("Inconsistency: grid.json is missing from %s." % cache_dir)
        return 1
    try:
        grid = GridSpec.from_dict(read_json(grid_path))
    except Exception as exc:
        print("Inconsistency: grid.json does not parse: %s" % exc)
        return 1

    print("Plot: %s" % manifest.get("plot_id", "?"))
    print("Cache: %s" % cache_dir)
    print("Cache key: %s" % manifest.get("cache_key", "?"))
    print("Window: %s to %s" % (
        (manifest.get("window") or {}).get("start", "?"),
        (manifest.get("window") or {}).get("end", "?"),
    ))
    report_path = folder / "boundary_report.json"
    if report_path.is_file():
        report = read_json(report_path)
        print(
            "Boundary: %.4f ha geodesic, %.4f ha UTM, EPSG:%s, parts=%s, "
            "invalid=%s"
            % (
                float(report.get("area_ha", 0.0)),
                float(report.get("area_ha_utm", 0.0)),
                report.get("utm_epsg"),
                report.get("n_parts"),
                report.get("geometry_was_invalid"),
            )
        )
        for warning in report.get("warnings") or []:
            print("  boundary warning: %s" % warning)
    print(
        "Grid: %d x %d, EPSG:%d, %.0f m"
        % (grid.width, grid.height, grid.epsg, grid.resolution_m)
    )
    print(
        "Bounds UTM: %.1f %.1f %.1f %.1f"
        % tuple(float(v) for v in grid.bounds_utm)
    )

    print("Sources:")
    for name in ("sentinel2", "worldcover", "sentinel1", "chirps", "hansen"):
        entry = (manifest.get("sources") or {}).get(name) or {}
        line = "  %-10s status=%-7s items=%s dir=%s" % (
            name,
            entry.get("status", "?"),
            entry.get("n_items", 0),
            entry.get("dir"),
        )
        if entry.get("error"):
            line += " error=%s" % entry["error"]
        print(line)

    s2_index_path = cache_dir / "s2" / "index.json"
    if s2_index_path.is_file():
        try:
            index = read_json(s2_index_path)
            scenes = index.get("scenes") or []
        except Exception as exc:
            print("Inconsistency: s2/index.json does not parse: %s" % exc)
            return 1
        per_year: dict[str, list[int]] = {}
        fractions: list[float] = []
        for scene in scenes:
            year = str(scene.get("datetime_utc", ""))[:4] or "unknown"
            counts = per_year.setdefault(year, [0, 0])
            if scene.get("skipped"):
                counts[1] += 1
            else:
                counts[0] += 1
                fractions.append(float(scene.get("valid_fraction_plot", 0.0)))
        print("Sentinel-2 scenes by year (written/skipped):")
        for year in sorted(per_year):
            print("  %s: %d/%d" % (year, per_year[year][0], per_year[year][1]))
        if fractions:
            print("Median valid_fraction_plot: %.4f" % statistics.median(fractions))
        else:
            print("Median valid_fraction_plot: n/a (no written scenes)")

    problems: list[str] = []
    for raster in _raster_paths(cache_dir):
        problem = _check_grid(raster, grid)
        if problem:
            problems.append("%s: %s" % (raster.relative_to(cache_dir), problem))
    if problems:
        print("Inconsistency detected:")
        for problem in problems:
            print("  %s" % problem)
        return 1
    print("Grid consistency: all cached rasters share the manifest grid.")
    sources = manifest.get("sources") or {}
    skipped = sorted(
        name for name, entry in sources.items()
        if isinstance(entry, Mapping) and entry.get("status") == "skipped"
    )
    failed = sorted(
        name for name, entry in sources.items()
        if isinstance(entry, Mapping) and entry.get("status") == "failed"
    )
    if skipped or failed:
        print(
            "Note: cache is not fully complete -- skipped sources: %s; "
            "failed sources: %s."
            % (", ".join(skipped) or "none", ", ".join(failed) or "none")
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.inspect_cache",
        description="Inspect a Phase 1 audit cache without network access.",
    )
    parser.add_argument("plot_dir", help="Path such as data/audit/<plot_id>.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return inspect_plot(args.plot_dir)
    except Exception as exc:
        print("Error: cache inspection failed: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
