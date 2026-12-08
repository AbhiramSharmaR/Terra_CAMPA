"""Read-only artifact catalogue builder (Phase 3, B1).

Prints a JSON summary of every indexed artifact under a plot directory so the
written catalogue in ``docs/phases/ARTIFACT_CATALOGUE.md`` can be reproduced.

Usage::

    backend\\.venv\\Scripts\\python.exe scripts/geocam/build_catalogue.py \
        --plot-dir data/audit/example --analysis 9afb527323e3c52e
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from geocam_api.rasters import raster_metadata  # noqa: E402


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _producing_step(relative: str) -> str:
    if relative.startswith("cache/"):
        return "prepare (Phase 1 cache, copied into the run workspace)"
    if relative.startswith("analysis/") and "/baseline/" in relative:
        return "build_series: baseline"
    if relative.startswith("analysis/") and "/control/" in relative:
        return "build_series: control matching"
    if relative.startswith("analysis/") and "/composites/" in relative:
        return "build_series: seasonal composites"
    if relative.startswith("analysis/") and "/series/" in relative:
        return "build_series: series"
    if relative.startswith("analysis/") and "/inference/" in relative:
        return "build_series: inference"
    if relative.startswith("analysis/") and "/persistence/" in relative:
        return "build_series: persistence"
    if relative.startswith("analysis/") and "/changes/" in relative:
        return "build_series: spatial change"
    if relative.startswith("analysis/") and "/charts/" in relative:
        return "build_series: charts (child process)"
    if relative.startswith("analysis/") and "/verdict/" in relative:
        return "run_audit: verdict engine"
    if relative.startswith("analysis/") and relative.endswith("analysis_manifest.json"):
        return "build_series: manifest"
    if relative.startswith("bundles/"):
        return "run_audit: provenance bundle"
    if relative == "boundary.geojson" or relative == "plot.json":
        return "prepare/workspace: validated input"
    if relative == "boundary_report.json":
        return "prepare: boundary report"
    if relative == "audit_result.json":
        return "build_series + run_audit: aggregated result"
    if relative == "audit_log.jsonl":
        return "run_audit: append-only log"
    if relative.startswith("reports/"):
        return "make_report: PDF report"
    return "other"


def _csv_summary(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        columns = reader.fieldnames or []
    dtypes: dict[str, str] = {}
    for column in columns:
        values = [row.get(column, "") for row in rows if row.get(column, "") not in ("", None)]
        if not values:
            dtypes[column] = "empty"
            continue
        is_int = all(_is_int(value) for value in values)
        is_float = all(_is_float(value) for value in values)
        dtypes[column] = "int" if is_int else ("float" if is_float else "string")
    date_columns = [
        column
        for column in columns
        if column.lower() in {"date", "datetime_utc", "season_start", "season_end"}
        or column.lower().endswith("_date")
    ]
    empty_cells = sum(
        1 for row in rows for column in columns if row.get(column, "") in ("", None)
    )
    return {
        "columns": columns,
        "dtypes": dtypes,
        "rows": len(rows),
        "date_columns": date_columns,
        "empty_cells": empty_cells,
        "missing_representation": "empty CSV fields (blank string), never interpolated",
    }


def _is_int(value: str) -> bool:
    try:
        int(value)
        return True
    except ValueError:
        return False


def _is_float(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def _geojson_summary(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        features = []
    geometry_types = sorted(
        {
            (feature.get("geometry") or {}).get("type")
            for feature in features
            if isinstance(feature, dict)
        }
        - {None}
    )
    property_keys: set[str] = set()
    for feature in features:
        if isinstance(feature, dict) and isinstance(feature.get("properties"), dict):
            property_keys.update(feature["properties"].keys())
    return {
        "crs": "EPSG:4326 (GeoJSON default; pipeline reprojects to WGS84)",
        "features": len(features),
        "geometry_types": geometry_types,
        "property_keys": sorted(property_keys),
    }


def _json_summary(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return {"keys": [], "type": type(payload).__name__}
    result: dict[str, Any] = {"keys": sorted(payload.keys())}
    name = path.name
    if name == "verdict.json":
        result.update(
            {
                "state": payload.get("state"),
                "confidence": payload.get("confidence"),
                "confidence_label": payload.get("confidence_label"),
                "headline": payload.get("headline"),
                "reasons": payload.get("reasons"),
                "data_sufficiency": payload.get("data_sufficiency"),
                "decision_trace_checks": [
                    {"check": t.get("check"), "passed": t.get("passed"), "reason": t.get("reason")}
                    for t in payload.get("decision_trace", [])
                ],
                "confidence_structure": {
                    "value": payload.get("confidence"),
                    "label": payload.get("confidence_label"),
                    "not_applicable_when": "confidence is null and confidence_label is 'not_applicable'",
                },
            }
        )
    return result


def catalogue(plot_dir: Path, analysis_key: str | None) -> dict[str, Any]:
    plot_dir = plot_dir.resolve()
    analysis_dirs = (
        [plot_dir / "analysis" / analysis_key]
        if analysis_key
        else sorted(
            [p for p in (plot_dir / "analysis").glob("*") if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
        )
    )
    roots = [plot_dir] + analysis_dirs
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        relative = path.relative_to(plot_dir).as_posix()
        if relative in seen:
            return
        seen.add(relative)
        suffix = path.suffix.lower()
        entry: dict[str, Any] = {
            "path": relative,
            "bytes": path.stat().st_size,
            "sha256": _sha256(path),
            "producing_step": _producing_step(relative),
        }
        try:
            if suffix in {".tif", ".tiff"}:
                entry["kind"] = "raster"
                entry["raster"] = raster_metadata(path, compute_range=True)
            elif suffix == ".csv":
                entry["kind"] = "csv"
                entry["csv"] = _csv_summary(path)
            elif suffix == ".geojson":
                entry["kind"] = "geojson"
                entry["geojson"] = _geojson_summary(path)
            elif suffix == ".json":
                entry["kind"] = "json"
                entry["json"] = _json_summary(path)
            elif suffix == ".png":
                entry["kind"] = "png"
            else:
                entry["kind"] = "other"
        except Exception as exc:  # pragma: no cover - defensive
            entry["error"] = str(exc)
        entries.append(entry)

    # Inputs (boundary, plot, audit result) and bundles.
    for name in ("plot.json", "boundary.geojson", "boundary_report.json", "audit_result.json"):
        path = plot_dir / name
        if path.is_file():
            add(path)
    for bundle in sorted((plot_dir / "bundles").glob("*")):
        if bundle.is_dir():
            for path in sorted(bundle.rglob("*")):
                if path.is_file():
                    add(path)
    # Analysis root for the selected key(s).
    for analysis in analysis_dirs:
        if not analysis.is_dir():
            continue
        for path in sorted(analysis.rglob("*")):
            if path.is_file():
                add(path)
    # Cache inputs (raster metadata only; no hashing of every scene here).
    cache_entries: list[dict[str, Any]] = []
    for cache_dir in sorted((plot_dir / "cache").glob("*")):
        if not cache_dir.is_dir():
            continue
        for pattern in ("plot_mask.tif", "s2/*.tif", "s1/*.tif", "worldcover/*.tif", "hansen/*.tif"):
            for path in sorted(cache_dir.glob(pattern)):
                cache_entries.append(
                    {
                        "path": path.relative_to(plot_dir).as_posix(),
                        "bytes": path.stat().st_size,
                        "raster": raster_metadata(path, compute_range=False),
                    }
                )
    return {
        "plot_dir": str(plot_dir),
        "analysis": [a.name for a in analysis_dirs],
        "artifacts": entries,
        "cache_raster_count": len(cache_entries),
        "cache_rasters": cache_entries[:8],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plot-dir", required=True)
    parser.add_argument("--analysis", default=None)
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)
    payload = catalogue(Path(args.plot_dir), args.analysis)
    text = json.dumps(payload, indent=2, ensure_ascii=True)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print("Wrote %s" % args.output)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())