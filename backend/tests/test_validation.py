from __future__ import annotations

import json
from pathlib import Path

from geocam_api.sites.registry import SiteRegistry


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def test_fixture_registry_is_valid(fixture_sites_dir: Path) -> None:
    registry = SiteRegistry(fixture_sites_dir)
    bundle = registry.load("FIXTURE-SITE-1")
    assert bundle is not None
    assert bundle.valid
    assert bundle.is_fixture is True
    assert bundle.readiness is not None
    assert bundle.readiness.grade == "A"
    assert bundle.boundary is not None
    assert bundle.boundary.checksum_ok is True
    assert bundle.boundary.geometry_valid is True
    assert bundle.boundary.area_ha_projected is not None
    assert abs(bundle.boundary.area_ha_projected - 12.311) < 0.05


def test_unknown_schema_key_fails(copied_site: Path) -> None:
    site_path = copied_site / "site.json"
    payload = json.loads(site_path.read_text(encoding="utf-8"))
    payload["unexpected_field"] = "should fail"
    _write_json(site_path, payload)
    bundle = SiteRegistry(copied_site.parent).load("FIXTURE-SITE-1")
    assert bundle is not None
    assert not bundle.valid
    assert any("unexpected_field" in problem for problem in bundle.problems)


def test_missing_boundary_fails(copied_site: Path) -> None:
    (copied_site / "boundary" / "boundary.geojson").unlink()
    bundle = SiteRegistry(copied_site.parent).load("FIXTURE-SITE-1")
    assert bundle is not None
    assert not bundle.valid
    assert any("boundary file is missing" in problem for problem in bundle.problems)
    assert bundle.readiness is not None
    assert bundle.readiness.grade == "C"


def test_boundary_checksum_mismatch_fails(copied_site: Path) -> None:
    site_path = copied_site / "site.json"
    payload = json.loads(site_path.read_text(encoding="utf-8"))
    payload["boundary_file"]["checksum"] = "sha256:" + ("0" * 64)
    _write_json(site_path, payload)
    bundle = SiteRegistry(copied_site.parent).load("FIXTURE-SITE-1")
    assert bundle is not None
    assert any("checksum mismatch" in problem for problem in bundle.problems)


def test_invalid_geometry_fails(copied_site: Path) -> None:
    import hashlib

    boundary_path = copied_site / "boundary" / "boundary.geojson"
    bowtie = {
        "type": "Feature",
        "properties": {"site_id": "FIXTURE-SITE-1"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[77.59, 12.84], [77.60, 12.85], [77.60, 12.84], [77.59, 12.85], [77.59, 12.84]]],
        },
    }
    boundary_path.write_text(json.dumps(bowtie), encoding="utf-8")
    digest = hashlib.sha256(boundary_path.read_bytes()).hexdigest()
    site_path = copied_site / "site.json"
    payload = json.loads(site_path.read_text(encoding="utf-8"))
    payload["boundary_file"]["checksum"] = "sha256:" + digest
    _write_json(site_path, payload)
    bundle = SiteRegistry(copied_site.parent).load("FIXTURE-SITE-1")
    assert bundle is not None
    assert any("geometry is invalid" in problem for problem in bundle.problems)
    assert bundle.readiness is not None
    assert bundle.readiness.grade == "C"


def test_incomplete_coverage_grades_b(copied_site: Path) -> None:
    cache_path = copied_site / "cache_manifest.json"
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    payload["date_range"]["end"] = "2022-01-01"
    _write_json(cache_path, payload)
    bundle = SiteRegistry(copied_site.parent).load("FIXTURE-SITE-1")
    assert bundle is not None
    assert bundle.readiness is not None
    assert bundle.readiness.grade == "B"
    assert bundle.readiness.complete_post_seasons == 0


def test_missing_imagery_grades_c(copied_site: Path) -> None:
    (copied_site / "cache_manifest.json").unlink()
    site_path = copied_site / "site.json"
    payload = json.loads(site_path.read_text(encoding="utf-8"))
    payload["satellite_period"] = None
    _write_json(site_path, payload)
    bundle = SiteRegistry(copied_site.parent).load("FIXTURE-SITE-1")
    assert bundle is not None
    assert bundle.readiness is not None
    assert bundle.readiness.grade == "C"
    assert any("cache_manifest.json is missing" in problem for problem in bundle.problems)
