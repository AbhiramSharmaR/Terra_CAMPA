from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from geocam_api.main import create_app


def test_health() -> None:
    client = TestClient(create_app(sites_dir=Path("does-not-exist")))
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["service"] == "geocam-api"


def test_empty_registry_returns_empty_list(tmp_path: Path) -> None:
    client = TestClient(create_app(sites_dir=tmp_path))
    response = client.get("/api/v1/campa/sites")
    assert response.status_code == 200
    assert response.json() == []
    missing = client.get("/api/v1/campa/sites/NOPE")
    assert missing.status_code == 404


def test_fixture_list_and_detail(fixture_sites_dir: Path) -> None:
    client = TestClient(create_app(sites_dir=fixture_sites_dir))
    response = client.get("/api/v1/campa/sites")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["site_id"] == "FIXTURE-SITE-1"
    assert row["is_fixture"] is True
    assert row["readiness_grade"] == "A"
    assert row["cache_date_range"]["start"] == "2020-01-01"
    assert row["boundary_geometry"]["type"] == "Polygon"

    detail = client.get("/api/v1/campa/sites/FIXTURE-SITE-1")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["is_fixture"] is True
    assert payload["site"]["site_name"] == "Fixture CAMPA Site One"
    assert payload["site"]["source_url"] == "https://egreenwatch.nic.in/"
    assert payload["site"]["retrieved_date"] == "2026-12-01"
    assert payload["boundary"]["checksum_ok"] is True
    assert payload["cache"]["date_range"]["end"] == "2025-04-30"
    assert payload["validation"]["valid"] is True
    assert payload["readiness"]["grade"] == "A"


def test_detail_returns_validation_problems_for_invalid_boundary(
    tmp_path: Path, fixture_sites_dir: Path
) -> None:
    root = tmp_path / "campa_sites"
    shutil.copytree(fixture_sites_dir / "FIXTURE-SITE-1", root / "FIXTURE-SITE-1")
    (root / "FIXTURE-SITE-1" / "boundary" / "boundary.geojson").unlink()
    client = TestClient(create_app(sites_dir=root))
    detail = client.get("/api/v1/campa/sites/FIXTURE-SITE-1")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["validation"]["valid"] is False
    assert payload["readiness"]["grade"] == "C"


def test_openapi_contains_phase_one_paths(fixture_sites_dir: Path) -> None:
    client = TestClient(create_app(sites_dir=fixture_sites_dir))
    document = client.get("/openapi.json").json()
    paths = document["paths"]
    assert "/api/v1/health" in paths
    assert "/api/v1/campa/sites" in paths
    assert "/api/v1/campa/sites/{site_id}" in paths
    assert "SiteSummary" in document["components"]["schemas"]
    assert "SiteDetail" in document["components"]["schemas"]
