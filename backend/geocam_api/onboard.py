"""Interactive CAMPA site onboarding (blueprint 3.3/3.4; Phase 4 Part B).

``python -m geocam_api.onboard`` registers a real site from an official
KML/KMZ and a ``record.json`` (or interactive prompts).  It copies the original
boundary unchanged, writes a derived GeoJSON plus ``site.json``, a draft
``config.yaml`` and a draft ``plot.json``, and **prints** (never runs) the
pipeline commands that prepare the site's cache.

``python -m geocam_api.onboard finalize {site_id}`` then verifies the prepared
cache with the pipeline's own ``inspect_cache``, writes ``cache_manifest.json``,
fills the config's pipeline block and prints the readiness grade.

It never touches an existing plot folder, and refuses a ``site_id`` that
collides with an existing site or plot folder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import zipfile
from datetime import date
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import numpy as np
import yaml
from pyproj import Geod, Transformer
from shapely import transform as shapely_transform
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from .models import BoundaryFileRef, SiteRecord
from .sites.registry import SiteRegistry, default_sites_dir

_SITE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")
_PIPELINE_STEPS = [
    {
        "stage": "inspect_cache",
        "command": ["-m", "src.audit.inspect_cache", "{workspace}"],
        "markers": ["Grid consistency: all cached rasters share the manifest grid."],
        "outputs": [],
        "warning_markers": [],
        "blueprint_stages": ["Verify cached source coverage"],
    },
    {
        "stage": "build_series",
        "command": [
            "-m", "src.audit.build_series", "--phase", "4",
            "--plot", "{workspace}/plot.json", "--out-root", "{run_dir}",
        ],
        "markers": ["Analysis complete:"],
        "outputs": ["analysis"],
        "warning_markers": ["CHART_FAILED"],
        "blueprint_stages": [
            "Build seasonal series",
            "Calculate vegetation indicators",
            "Compare control",
            "Spatial change analysis",
            "Generate charts",
        ],
    },
    {
        "stage": "run_audit",
        "command": [
            "-m", "src.audit.run_audit", "--plot", "{workspace}/plot.json",
            "--out-root", "{run_dir}",
        ],
        "markers": ["Verdict:", "Bundle:"],
        "outputs": ["verdict", "bundle"],
        "warning_markers": ["CHART_FAILED"],
        "blueprint_stages": ["Evaluate evidence gates", "Build provenance bundle"],
    },
    {
        "stage": "verify_bundle",
        "command": ["-m", "src.audit.verify_bundle", "{workspace}/bundles/{bundle_id}"],
        "markers": ["PASS:"],
        "outputs": [],
        "warning_markers": [],
        "blueprint_stages": ["Verify bundle"],
    },
]

#: Every blueprint 3.4 field that the interactive prompt offers.
PROMPT_FIELDS = [
    "site_name", "state", "district", "division", "range", "work_type",
    "fca_project_id", "activity_type", "reported_work_year", "plantation_date",
    "reported_area_ha", "reported_area_source_value", "source_url", "retrieved_date",
]


class OnboardingError(Exception):
    """User-facing onboarding problem."""


# ---------------------------------------------------------------------------
# Boundary parsing (GeoJSON, KML, KMZ) -- stdlib + shapely only
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _kml_coordinates(element: ET.Element | None) -> list[tuple[float, float]]:
    if element is None or not (element.text or "").strip():
        return []
    points: list[tuple[float, float]] = []
    for token in element.text.replace("\n", " ").split():
        parts = token.split(",")
        if len(parts) < 2:
            raise OnboardingError("KML coordinate %r is not 'lon,lat[,alt]'" % token)
        try:
            points.append((float(parts[0]), float(parts[1])))
        except ValueError as exc:
            raise OnboardingError("KML coordinate %r is not numeric" % token) from exc
    return points


def _kml_polygons(payload: bytes, source_name: str):
    from shapely.geometry import Polygon

    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise OnboardingError("%s is not valid XML: %s" % (source_name, exc)) from exc
    polygons = []
    for placemark in [el for el in root.iter() if _local(el.tag) == "Placemark"]:
        for poly in [el for el in placemark.iter() if _local(el.tag) == "Polygon"]:
            outer = None
            for child in poly.iter():
                if _local(child.tag) in {"outerBoundaryIs", "exterior"}:
                    outer = child
                    break
            outer_coords = _kml_coordinates(
                next((el for el in (outer or poly).iter() if _local(el.tag) == "coordinates"), None)
            )
            if len(outer_coords) < 4:
                raise OnboardingError("KML polygon has fewer than four outer coordinates.")
            rings = [outer_coords]
            for inner in [el for el in poly.iter() if _local(el.tag) == "innerBoundaryIs"]:
                holes = _kml_coordinates(
                    next((el for el in inner.iter() if _local(el.tag) == "coordinates"), None)
                )
                if holes:
                    rings.append(holes)
            try:
                polygons.append(Polygon(rings[0], rings[1:]))
            except Exception as exc:  # pragma: no cover - defensive
                raise OnboardingError("KML polygon coordinates are invalid: %s" % exc) from exc
    if not polygons:
        raise OnboardingError("%s contains no polygon Placemarks." % source_name)
    return unary_union(polygons)


def load_boundary_geometry(boundary_path: str | Path):
    """Return ``(geometry_4326, source_format)`` for a KML/KMZ/GeoJSON file."""

    path = Path(boundary_path)
    if not path.is_file():
        raise OnboardingError("boundary file not found: %s" % path)
    suffix = path.suffix.lower()
    if suffix in {".geojson", ".json"}:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise OnboardingError("boundary GeoJSON is not valid JSON: %s" % exc) from exc
        kind = payload.get("type") if isinstance(payload, dict) else None
        if kind == "Feature":
            geometry = shape(payload["geometry"])
        elif kind == "FeatureCollection":
            geometries = [shape(f["geometry"]) for f in payload.get("features", []) if f.get("geometry")]
            if not geometries:
                raise OnboardingError("FeatureCollection has no usable geometry.")
            geometry = unary_union(geometries)
        elif kind in {"Polygon", "MultiPolygon", "GeometryCollection"}:
            geometry = shape(payload)
        else:
            raise OnboardingError("unsupported GeoJSON geometry type: %r" % kind)
        return geometry, "geojson"
    if suffix == ".kml":
        return _kml_polygons(path.read_bytes(), path.name), "kml"
    if suffix == ".kmz":
        try:
            with zipfile.ZipFile(path) as archive:
                names = [n for n in archive.namelist() if n.lower().endswith(".kml")]
                if not names:
                    raise OnboardingError("KMZ contains no .kml document.")
                payload = archive.read(sorted(names)[0])
        except zipfile.BadZipFile as exc:
            raise OnboardingError("KMZ is not a valid zip archive.") from exc
        return _kml_polygons(payload, path.name), "kml"
    raise OnboardingError("unsupported boundary type %r (use GeoJSON, KML or KMZ)." % suffix)


def _utm_epsg(lon: float, lat: float) -> str:
    zone = int(math.floor((lon + 180.0) / 6.0)) + 1
    zone = min(60, max(1, zone))
    return "EPSG:%d" % (32600 + zone if lat >= 0 else 32700 + zone)


def measure_area_ha(geometry) -> tuple[float | None, float | None, str | None]:
    """Return ``(geodesic_ha, projected_ha, projected_crs)``."""

    if geometry.is_empty:
        return None, None, None
    geod = Geod(ellps="WGS84")
    geodesic_area, _ = geod.geometry_area_perimeter(geometry)
    centroid = geometry.centroid
    crs = _utm_epsg(float(centroid.x), float(centroid.y))
    transformer = Transformer.from_crs("EPSG:4326", crs, always_xy=True)

    def _project(coords: "np.ndarray") -> "np.ndarray":
        lon, lat = coords[:, 0], coords[:, 1]
        east, north = transformer.transform(lon, lat)
        return np.column_stack([east, north])

    projected = shapely_transform(geometry, _project)
    return abs(float(geodesic_area)) / 10000.0, abs(float(projected.area)) / 10000.0, crs


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Record / plot / config construction
# ---------------------------------------------------------------------------


def _clean(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return value


def build_site_record(
    *,
    site_id: str,
    values: dict[str, Any],
    original_path: Path,
    original_rel: str,
    derived_path: Path,
    derived_rel: str,
    geometry,
    area_ha: float | None,
) -> dict[str, Any]:
    """Assemble a SiteRecord dict, preserving nulls (never inventing values)."""

    record: dict[str, Any] = {
        "schema_version": "1.0",
        "site_id": site_id,
        "site_name": values.get("site_name") or site_id,
        "state": _clean(values.get("state")),
        "district": _clean(values.get("district")),
        "division": _clean(values.get("division")),
        "range": _clean(values.get("range")),
        "work_type": _clean(values.get("work_type")),
        "fca_project_id": _clean(values.get("fca_project_id")),
        "activity_type": _clean(values.get("activity_type")),
        "reported_work_year": _clean(values.get("reported_work_year")),
        "registration_date": _clean(values.get("registration_date")),
        "plantation_date": _clean(values.get("plantation_date")),
        "completion_date": _clean(values.get("completion_date")),
        "reported_area_ha": _clean(values.get("reported_area_ha")),
        "reported_area_source_value": _clean(values.get("reported_area_source_value")),
        "boundary_file": {
            "path": derived_rel,
            "checksum": _sha256(derived_path),
            "original_filename": original_path.name,
            "format": "geojson",
        },
        "original_boundary": {
            "path": original_rel,
            "checksum": _sha256(original_path),
            "original_filename": original_path.name,
            "format": original_path.suffix.lower().lstrip("."),
        },
        "progress_status": _clean(values.get("progress_status")),
        "supporting_documents": values.get("supporting_documents") or [],
        "satellite_period": _clean(values.get("satellite_period")),
        "readiness_grade": _clean(values.get("readiness_grade")),
        "readiness_explanation": _clean(values.get("readiness_explanation")),
        "limitations": values.get("limitations") or [],
        "source_url": _clean(values.get("source_url")),
        "retrieved_date": _clean(values.get("retrieved_date")),
    }
    if area_ha is not None and record["reported_area_ha"] is None:
        record["limitations"] = list(record["limitations"]) + [
            "No reported area in the source record; mapped area is %.4f ha." % area_ha
        ]
    return record


def build_plot_json(site_record: dict[str, Any], *, boundary_repo_path: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "plot_id": "campa_%s" % site_record["site_id"],
        "name": site_record.get("site_name") or site_record["site_id"],
        "boundary": {"path": boundary_repo_path},
        "plantation_start_date": site_record.get("plantation_date"),
        "audit_end_date": (site_record.get("satellite_period") or {}).get("end"),
        "reported_area_ha": site_record.get("reported_area_ha"),
        "synthetic": False,
        "source_note": site_record.get("source_url"),
        "expected_verdict": None,
        "metadata": {"onboarded": True, "original_boundary": site_record.get("original_boundary", {}).get("path")},
    }


def build_config_yaml(site_record: dict[str, Any], *, source_dir: str, plot_id: str) -> str:
    payload = {
        "site_id": site_record["site_id"],
        "plot_id": plot_id,
        "pipeline": {
            "source_dir": source_dir,
            "plot_id": plot_id,
            "expected_cache_key": None,
            "steps": _PIPELINE_STEPS,
        },
    }
    return yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)


def prepare_commands(site_id: str, *, audit_root: str = "data/audit") -> list[str]:
    plot = "data/campa_sites/%s/plot.json" % site_id
    return [
        "python -m src.audit.prepare --plot %s --out-root %s" % (plot, audit_root),
        "python -m src.audit.build_series --phase 4 --plot %s --out-root %s" % (plot, audit_root),
    ]


# ---------------------------------------------------------------------------
# Collision checks
# ---------------------------------------------------------------------------


def _assert_no_collision(sites_dir: Path, audit_root: Path, site_id: str) -> None:
    if not _SITE_ID_RE.fullmatch(site_id or ""):
        raise OnboardingError("invalid site_id %r" % site_id)
    if (sites_dir / site_id).exists():
        raise OnboardingError("a site named %r already exists in %s" % (site_id, sites_dir))
    plot_dir = audit_root / ("campa_%s" % site_id)
    if plot_dir.exists():
        raise OnboardingError("plot folder already exists: %s" % plot_dir)


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------


def init_site(
    *,
    sites_dir: str | Path,
    audit_root: str | Path,
    site_id: str,
    boundary_path: str | Path,
    values: dict[str, Any],
    interactive: bool = False,
) -> dict[str, Any]:
    raw_audit_root = str(audit_root)
    sites_dir = Path(sites_dir).expanduser().resolve()
    audit_root = Path(audit_root).expanduser().resolve()
    _assert_no_collision(sites_dir, audit_root, site_id)

    geometry, source_format = load_boundary_geometry(boundary_path)
    if not geometry.is_valid:
        from shapely.validation import explain_validity

        raise OnboardingError("boundary geometry is invalid: %s" % explain_validity(geometry))
    geodesic, projected, crs = measure_area_ha(geometry)
    reported = values.get("reported_area_ha")
    discrepancy = None
    if reported and projected:
        discrepancy = (projected - float(reported)) / float(reported) * 100.0

    site_dir = sites_dir / site_id
    boundary_dir = site_dir / "boundary"
    boundary_dir.mkdir(parents=True, exist_ok=True)

    original = boundary_dir / Path(boundary_path).name
    original.write_bytes(Path(boundary_path).read_bytes())
    derived = boundary_dir / "boundary.geojson"
    derived.write_text(
        json.dumps(
            {"type": "Feature", "properties": {"site_id": site_id}, "geometry": mapping(geometry)},
            indent=2,
            ensure_ascii=True,
        )
        + "\n",
        encoding="utf-8",
    )

    record = build_site_record(
        site_id=site_id,
        values=values,
        original_path=original,
        original_rel=("boundary/%s" % original.name),
        derived_path=derived,
        derived_rel="boundary/boundary.geojson",
        geometry=geometry,
        area_ha=projected,
    )
    plot_id = "campa_%s" % site_id
    site_record = SiteRecord.model_validate(record)
    (site_dir / "site.json").write_text(
        json.dumps(site_record.model_dump(mode="json"), indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    boundary_repo_path = "data/campa_sites/%s/boundary/boundary.geojson" % site_id
    (site_dir / "plot.json").write_text(
        json.dumps(build_plot_json(record, boundary_repo_path=boundary_repo_path), indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    source_dir = "../../audit/campa_%s" % site_id
    (site_dir / "config.yaml").write_text(
        build_config_yaml(record, source_dir=source_dir, plot_id=plot_id), encoding="utf-8"
    )
    sources = values.get("sources")
    if isinstance(sources, dict):
        (site_dir / "sources.json").write_text(
            json.dumps(sources, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
        )

    return {
        "site_id": site_id,
        "site_dir": str(site_dir),
        "original_boundary": str(original),
        "derived_boundary": str(derived),
        "source_format": source_format,
        "geometry_valid": True,
        "area_ha_geodesic": geodesic,
        "area_ha_projected": projected,
        "area_crs": crs,
        "reported_area_ha": reported,
        "area_discrepancy_pct": discrepancy,
        "plot_id": plot_id,
        "prepare_commands": prepare_commands(site_id, audit_root=raw_audit_root),
    }


# ---------------------------------------------------------------------------
# finalize
# ---------------------------------------------------------------------------


def _run_inspect_cache(audit_root: Path, site_id: str) -> tuple[bool, str]:
    """Run the pipeline's inspect_cache; never raise on failure."""

    from .jobs.pipeline_config import pipeline_python
    from . import settings

    settings.ensure_env_loaded()
    plot_dir = audit_root / ("campa_%s" % site_id)
    import os
    import subprocess

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    repo_root = Path(__file__).resolve().parents[2]
    env["PYTHONPATH"] = str(repo_root) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        completed = subprocess.run(
            [pipeline_python(), "-m", "src.audit.inspect_cache", str(plot_dir)],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except Exception as exc:
        return False, str(exc)
    return completed.returncode == 0, (completed.stdout or completed.stderr or "").strip()


def _read_cache_manifest(audit_root: Path, site_id: str) -> dict[str, Any] | None:
    plot_dir = audit_root / ("campa_%s" % site_id)
    cache_root = plot_dir / "cache"
    if not cache_root.is_dir():
        return None
    for child in sorted(cache_root.iterdir()):
        manifest = child / "acquisition_manifest.json"
        if manifest.is_file():
            try:
                payload = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(payload, dict):
                return payload
    return None


def finalize_site(
    *,
    sites_dir: str | Path,
    audit_root: str | Path,
    site_id: str,
    run_inspect: bool = True,
) -> dict[str, Any]:
    sites_dir = Path(sites_dir).expanduser().resolve()
    audit_root = Path(audit_root).expanduser().resolve()
    site_dir = sites_dir / site_id
    if not (site_dir / "site.json").is_file():
        raise OnboardingError("no onboarded site named %r in %s" % (site_id, sites_dir))

    inspect_ok = None
    inspect_output = ""
    if run_inspect:
        inspect_ok, inspect_output = _run_inspect_cache(audit_root, site_id)

    cache_manifest = _read_cache_manifest(audit_root, site_id)
    plot_id = "campa_%s" % site_id
    cache_key = None
    if cache_manifest:
        cache_key = cache_manifest.get("cache_key")
        manifest_path = site_dir / "cache_manifest.json"
        manifest = {
            "schema_version": "1.0",
            "site_id": site_id,
            "cache_key": cache_key,
            "status": "ready" if inspect_ok else str(cache_manifest.get("status") or "unknown"),
            "prepared_utc": cache_manifest.get("prepared_utc"),
            "date_range": cache_manifest.get("date_range"),
            "scene_count": cache_manifest.get("scene_count"),
            "valid_observation_count": cache_manifest.get("valid_observation_count"),
            "sources": cache_manifest.get("sources") or [],
            "notes": ["Derived by geocam_api.onboard finalize."],
        }
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
        )

    # Fill the pipeline block's expected cache key without disturbing the steps.
    config_path = site_dir / "config.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    if not isinstance(config, dict):
        config = {}
    pipeline = config.get("pipeline") if isinstance(config.get("pipeline"), dict) else {}
    pipeline.setdefault("source_dir", "../../audit/%s" % plot_id)
    pipeline.setdefault("plot_id", plot_id)
    pipeline.setdefault("steps", _PIPELINE_STEPS)
    if cache_key:
        pipeline["expected_cache_key"] = cache_key
    config["pipeline"] = pipeline
    config.setdefault("site_id", site_id)
    config.setdefault("plot_id", plot_id)
    config_path.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")

    registry = SiteRegistry(sites_dir)
    bundle = registry.load(site_id)
    grade = bundle.readiness.grade if bundle and bundle.readiness else "C"
    reasons = list(bundle.readiness.reasons) if bundle and bundle.readiness else ["site record could not be loaded"]
    missing = [check.label for check in (bundle.readiness.checks if bundle and bundle.readiness else []) if not check.passed]

    return {
        "site_id": site_id,
        "inspect_cache_ok": inspect_ok,
        "inspect_cache_output": inspect_output,
        "cache_key": cache_key,
        "cache_manifest_written": cache_manifest is not None,
        "readiness_grade": grade,
        "readiness_reasons": reasons,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _prompt(values: dict[str, Any]) -> dict[str, Any]:
    print("Enter each field (blank = null). Source URL / retrieval date are stored in sources.json.")
    result = dict(values)
    sources: dict[str, Any] = dict(values.get("sources") or {})
    for field in PROMPT_FIELDS:
        current = result.get(field)
        try:
            answer = input("%s [%s]: " % (field, current if current is not None else "null")).strip()
        except EOFError:
            break
        if answer:
            result[field] = answer
        url = input("  source URL for %s (blank to skip): " % field).strip()
        retrieved = input("  retrieval date (YYYY-MM-DD, blank to skip): ").strip()
        if url or retrieved:
            sources[field] = {"source_url": url or None, "retrieved_date": retrieved or None}
    result["sources"] = sources
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m geocam_api.onboard",
        description="Onboard a real CAMPA site (blueprint 3.3/3.4).",
    )
    parser.add_argument("command", nargs="?", default="init", choices=["init", "finalize"])
    parser.add_argument("site_id", nargs="?", help="Site id (required for finalize).")
    parser.add_argument("--boundary", help="Official KML/KMZ/GeoJSON path.")
    parser.add_argument("--record", help="Filled record.json describing the site.")
    parser.add_argument("--sites-dir", default=None, help="Registry root (default data/campa_sites).")
    parser.add_argument("--audit-root", default="data/audit", help="Audit output root.")
    parser.add_argument("--no-inspect", action="store_true", help="finalize: skip the pipeline inspect_cache call.")
    args = parser.parse_args(argv)

    sites_dir = Path(args.sites_dir).expanduser().resolve() if args.sites_dir else default_sites_dir()

    try:
        if args.command == "finalize":
            if not args.site_id:
                parser.error("finalize requires a site_id")
            result = finalize_site(
                sites_dir=sites_dir,
                audit_root=args.audit_root,
                site_id=args.site_id,
                run_inspect=not args.no_inspect,
            )
            print(json.dumps(result, indent=2))
            return 0

        if not args.boundary or not args.site_id:
            parser.error("init requires --boundary and a site_id")
        values: dict[str, Any] = {}
        if args.record:
            values = json.loads(Path(args.record).read_text(encoding="utf-8"))
        elif sys.stdin is not None and not sys.stdin.isatty():
            values = json.loads(sys.stdin.read() or "{}")
        else:
            values = _prompt(values)
        values.setdefault("site_name", args.site_id)
        result = init_site(
            sites_dir=sites_dir,
            audit_root=args.audit_root,
            site_id=args.site_id,
            boundary_path=args.boundary,
            values=values,
        )
        print(json.dumps(result, indent=2))
        print("\nPrepare the cache while online by running (never run automatically):")
        for command in result["prepare_commands"]:
            print("  %s" % command)
        print("\nThen run: python -m geocam_api.onboard finalize %s" % args.site_id)
        return 0
    except OnboardingError as exc:
        print("Onboarding error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
