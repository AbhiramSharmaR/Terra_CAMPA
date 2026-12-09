"""Phase 4 onboarding tests (blueprint 3.3/3.4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from geocam_api import onboard


def _square_geojson(path: Path) -> Path:
    payload = {
        "type": "Feature",
        "properties": {},
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [
                    [77.50, 12.90],
                    [77.51, 12.90],
                    [77.51, 12.91],
                    [77.50, 12.91],
                    [77.50, 12.90],
                ]
            ],
        },
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_init_copies_boundary_unchanged_and_preserves_nulls(tmp_path: Path) -> None:
    sites_dir = tmp_path / "sites"
    audit_root = tmp_path / "audit"
    boundary = _square_geojson(tmp_path / "site.geojson")

    result = onboard.init_site(
        sites_dir=sites_dir,
        audit_root=audit_root,
        site_id="TEST-SITE",
        boundary_path=boundary,
        values={"site_name": "Test Site", "reported_area_ha": 100.0},
    )

    site_dir = sites_dir / "TEST-SITE"
    site = json.loads((site_dir / "site.json").read_text(encoding="utf-8"))
    # Copied unchanged (byte-for-byte) and hashed.
    copied = site_dir / "boundary" / boundary.name
    assert copied.read_bytes() == boundary.read_bytes()
    assert site["original_boundary"]["checksum"] == onboard._sha256(copied)
    # Missing fields stay null, never invented.
    assert site["district"] is None
    assert site["plantation_date"] is None
    assert site["progress_status"] is None
    assert site["boundary_file"]["path"] == "boundary/boundary.geojson"
    # The derived boundary parses as the registry expects.
    derived = json.loads((site_dir / "boundary" / "boundary.geojson").read_text(encoding="utf-8"))
    assert derived["type"] == "Feature"
    assert result["plot_id"] == "campa_TEST-SITE"


def test_prepare_commands_are_printed_not_executed(tmp_path: Path) -> None:
    sites_dir = tmp_path / "sites"
    audit_root = tmp_path / "audit"
    boundary = _square_geojson(tmp_path / "site.geojson")

    result = onboard.init_site(
        sites_dir=sites_dir,
        audit_root=audit_root,
        site_id="TEST-SITE",
        boundary_path=boundary,
        values={"site_name": "Test Site"},
    )

    assert result["prepare_commands"], "prepare commands must be reported"
    for command in result["prepare_commands"]:
        assert "data/campa_sites/TEST-SITE/plot.json" in command
        assert "--out-root" in command
    # The draft plot.json carries plot_id campa_TEST-SITE, so running the
    # prepare command writes data/audit/campa_TEST-SITE/.
    plot = json.loads((sites_dir / "TEST-SITE" / "plot.json").read_text(encoding="utf-8"))
    assert plot["plot_id"] == "campa_TEST-SITE"
    # Nothing was executed: the new plot folder must not exist.
    assert not (audit_root / "campa_TEST-SITE").exists()


def test_init_refuses_existing_site(tmp_path: Path) -> None:
    sites_dir = tmp_path / "sites"
    (sites_dir / "TEST-SITE").mkdir(parents=True)
    boundary = _square_geojson(tmp_path / "site.geojson")
    with pytest.raises(onboard.OnboardingError, match="already exists"):
        onboard.init_site(
            sites_dir=sites_dir,
            audit_root=tmp_path / "audit",
            site_id="TEST-SITE",
            boundary_path=boundary,
            values={"site_name": "Test"},
        )


def test_init_refuses_existing_plot_folder(tmp_path: Path) -> None:
    sites_dir = tmp_path / "sites"
    audit_root = tmp_path / "audit"
    (audit_root / "campa_TEST-SITE").mkdir(parents=True)
    boundary = _square_geojson(tmp_path / "site.geojson")
    with pytest.raises(onboard.OnboardingError, match="plot folder already exists"):
        onboard.init_site(
            sites_dir=sites_dir,
            audit_root=audit_root,
            site_id="TEST-SITE",
            boundary_path=boundary,
            values={"site_name": "Test"},
        )


def test_finalize_writes_manifest_and_fills_cache_key(tmp_path: Path) -> None:
    sites_dir = tmp_path / "sites"
    audit_root = tmp_path / "audit"
    boundary = _square_geojson(tmp_path / "site.geojson")
    onboard.init_site(
        sites_dir=sites_dir,
        audit_root=audit_root,
        site_id="TEST-SITE",
        boundary_path=boundary,
        values={"site_name": "Test", "planted_area": None},
    )
    manifest_dir = audit_root / "campa_TEST-SITE" / "cache" / "abc123"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "acquisition_manifest.json").write_text(
        json.dumps(
            {
                "cache_key": "abc123",
                "status": "ready",
                "date_range": {"start": "2019-01-01", "end": "2024-04-30"},
                "scene_count": 40,
            }
        ),
        encoding="utf-8",
    )

    result = onboard.finalize_site(
        sites_dir=sites_dir, audit_root=audit_root, site_id="TEST-SITE", run_inspect=False
    )

    assert result["cache_key"] == "abc123"
    assert result["cache_manifest_written"] is True
    manifest = json.loads((sites_dir / "TEST-SITE" / "cache_manifest.json").read_text(encoding="utf-8"))
    assert manifest["cache_key"] == "abc123"
    import yaml

    config = yaml.safe_load((sites_dir / "TEST-SITE" / "config.yaml").read_text(encoding="utf-8"))
    assert config["pipeline"]["expected_cache_key"] == "abc123"
    assert config["pipeline"]["steps"], "pipeline steps must be present"
