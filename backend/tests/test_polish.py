"""Polish-pass backend tests: example presentation, thumbnails and monitoring."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from PIL import Image
from rasterio.transform import from_origin

from geocam_api.jobs.models import Job, Run, RunRequest, StepResult, utc_now
from geocam_api.jobs.store import RunStore
from geocam_api.jobs.ulid import ulid
from geocam_api.main import create_app
from geocam_api.previews.thumbnail import get_thumbnail
from geocam_api.sites.registry import SiteRegistry, _derive_site_kind

_BANDS = ["B02", "B03", "B04"]


def _write_scene(path: Path, size: int = 60) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Placed to contain the synthetic boundary used by the presentation tests.
    transform = from_origin(782000.0, 1422200.0, 10.0, 10.0)
    data = np.zeros((len(_BANDS), size, size), dtype="uint16")
    for index in range(len(_BANDS)):
        data[index] = 1000 + index * 400
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=size,
        height=size,
        count=len(_BANDS),
        dtype="uint16",
        crs="EPSG:32643",
        transform=transform,
        nodata=0,
    ) as dataset:
        dataset.write(data)
        for index, name in enumerate(_BANDS, start=1):
            dataset.set_band_description(index, name)


def _make_example_site(root: Path, name: str, site_id: str, *, start: str, end: str) -> Path:
    site_dir = root / name
    site_dir.mkdir(parents=True)
    (site_dir / ".geocam_fixture").write_text("", encoding="utf-8")
    boundary_dir = site_dir / "boundary"
    boundary_dir.mkdir()
    (boundary_dir / "boundary.geojson").write_text(
        json.dumps(
            {
                "type": "Feature",
                "properties": {},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [77.59907, 12.84910],
                            [77.60091, 12.84908],
                            [77.60092, 12.85089],
                            [77.59908, 12.85091],
                            [77.59907, 12.84910],
                        ]
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    import hashlib

    checksum = hashlib.sha256((boundary_dir / "boundary.geojson").read_bytes()).hexdigest()
    (site_dir / "site.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "site_id": site_id,
                "site_name": "Example Plot %s" % name,
                "boundary_file": {
                    "path": "boundary/boundary.geojson",
                    "checksum": "sha256:" + checksum,
                    "format": "geojson",
                },
            }
        ),
        encoding="utf-8",
    )
    (site_dir / "cache_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "site_id": site_id,
                "cache_key": "a" * 64,
                "status": "ready",
                "date_range": {"start": start, "end": end},
                "scene_count": 46,
            }
        ),
        encoding="utf-8",
    )
    (site_dir / "config.yaml").write_text(
        "site_id: %s\nplot_id: %s\n" % (site_id, name.lower()), encoding="utf-8"
    )
    return site_dir


def _make_run(
    store: RunStore,
    *,
    run_id: str,
    site_id: str,
    steps: list[StepResult],
    created_at: datetime,
) -> None:
    job = Job(
        run_id=run_id,
        status="completed",
        created_at=created_at,
        updated_at=created_at,
        finished_at=created_at,
        steps=steps,
    )
    run = Run(
        run_id=run_id,
        site_id=site_id,
        request=RunRequest(site_id=site_id),
        workspace=str(store.run_dir(run_id) / "workspace"),
        job=job,
    )
    store.create(run)


def test_derive_site_kind() -> None:
    assert (
        _derive_site_kind(site_id="DEV-EXAMPLE", site_name="X", plot_id=None, is_fixture=True)
        == "example"
    )
    assert (
        _derive_site_kind(
            site_id="CAMPA-1", site_name="Real Site", plot_id="camp", is_fixture=True
        )
        == "campa"
    )
    # A real (non-fixture) record is never an example, even if named so.
    assert (
        _derive_site_kind(
            site_id="DEV-EXAMPLE", site_name="X", plot_id=None, is_fixture=False
        )
        == "campa"
    )


def test_example_display_name_centroid_and_area(tmp_path: Path) -> None:
    root = tmp_path / "campa_sites"
    _make_example_site(root, "EXAMPLE-A", "EXAMPLE-A", start="2022-01-01", end="2023-04-30")
    _make_example_site(root, "EXAMPLE-B", "EXAMPLE-B", start="2019-01-01", end="2025-04-30")

    registry = SiteRegistry(root)
    summaries = {summary.site_id: summary for summary in registry.list()}

    first = summaries["EXAMPLE-A"]
    assert first.site_kind == "example"
    assert first.display_name == "Example plot A · 2022–2023"
    assert first.boundary_centroid is not None
    assert first.boundary_area_ha is not None and first.boundary_area_ha > 0
    assert first.example is not None
    assert first.example.imagery_window.start.year == 2022

    second = summaries["EXAMPLE-B"]
    assert second.display_name == "Example plot B · 2019–2025"


def test_thumbnail_native_full_grid(tmp_path: Path) -> None:
    source = tmp_path / "source"
    scene_dir = source / "cache" / "k" / "s2"
    scene_dir.mkdir(parents=True)
    _write_scene(scene_dir / "S2A_MSIL2A_20230418T050659_test.tif")
    (source / "cache" / "k" / "acquisition_manifest.json").write_text(
        json.dumps(
            {
                "window": {"start": "2022-01-01", "end": "2023-04-30"},
                "grid": {"width": 20, "height": 20, "resolution_m": 10.0},
            }
        ),
        encoding="utf-8",
    )

    png, meta = get_thumbnail(
        site_id="EXAMPLE-A",
        source_dir=source,
        cache_root=tmp_path / "cache_root",
        bbox_lonlat=[77.59907, 12.84908, 77.60092, 12.85091],
        accent_color="#1F3D2B",
    )
    assert png is not None
    assert meta.available is True
    # Full cached grid at native resolution: no cropping, no upscaling.
    assert meta.width == 60 and meta.height == 60
    assert meta.resolution_m == pytest.approx(10.0)
    assert meta.coverage_km == pytest.approx(0.6)
    assert meta.corners is not None and len(meta.corners) == 4

    import io

    image = Image.open(io.BytesIO(png))
    assert image.size == (60, 60)


def test_thumbnail_nearest_neighbour_crispness(tmp_path: Path) -> None:
    """Nearest resampling must not blend distinct stretch levels together."""
    source = tmp_path / "source"
    scene_dir = source / "cache" / "k" / "s2"
    scene_dir.mkdir(parents=True)
    # Half the scene is band value A, half band value B (a hard edge).
    path = scene_dir / "S2A_MSIL2A_20230418T050659_edge.tif"
    path.parent.mkdir(parents=True, exist_ok=True)
    transform = from_origin(779900.0, 1424280.0, 10.0, 10.0)
    data = np.zeros((len(_BANDS), 20, 20), dtype="uint16")
    for index in range(len(_BANDS)):
        data[index, :, :10] = 500
        data[index, :, 10:] = 3000
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=20,
        height=20,
        count=len(_BANDS),
        dtype="uint16",
        crs="EPSG:32643",
        transform=transform,
        nodata=0,
    ) as dataset:
        dataset.write(data)
        for index, name in enumerate(_BANDS, start=1):
            dataset.set_band_description(index, name)
    (source / "cache" / "k" / "acquisition_manifest.json").write_text(
        json.dumps({"window": {"start": "2023-01-01", "end": "2023-04-30"}}),
        encoding="utf-8",
    )

    png, meta = get_thumbnail(
        site_id="EDGE",
        source_dir=source,
        cache_root=tmp_path / "cache_root",
        bbox_lonlat=None,
        accent_color=None,
    )
    assert png is not None and meta.available
    import io

    array = np.asarray(Image.open(io.BytesIO(png)).convert("RGB"))
    middle = array[:, 9:11, :]
    # With nearest resampling both sides of the seam stay at their own level.
    assert not np.array_equal(middle[:, 0, :], middle[:, 1, :])


def test_monitoring_picks_latest_completed_verified(tmp_path: Path, fixture_sites_dir: Path) -> None:
    store = RunStore(tmp_path / "runs")
    base = datetime(2026, 12, 1, 12, 0, 0)

    verified_steps = [
        StepResult(stage="run_audit", status="completed", bundle_id="bundle-1"),
        StepResult(stage="verify_bundle", status="completed"),
    ]
    unverified_steps = [
        StepResult(stage="run_audit", status="completed", bundle_id="bundle-2"),
        StepResult(stage="verify_bundle", status="failed"),
    ]

    # A completed+verified run for a second site (must not leak into the first).
    _make_run(
        store,
        run_id=ulid(),
        site_id="OTHER-SITE",
        steps=verified_steps,
        created_at=base - timedelta(days=2),
    )
    # Earlier verified run for the fixture site.
    _make_run(
        store,
        run_id=ulid(),
        site_id="FIXTURE-SITE-1",
        steps=verified_steps,
        created_at=base - timedelta(days=1),
    )
    # Completed but unverified run (later): must never be chosen.
    unverified_id = ulid()
    _make_run(
        store,
        run_id=unverified_id,
        site_id="FIXTURE-SITE-1",
        steps=unverified_steps,
        created_at=base + timedelta(days=1),
    )
    # Latest verified run (latest of all): the one that must win.
    latest_id = ulid()
    _make_run(
        store,
        run_id=latest_id,
        site_id="FIXTURE-SITE-1",
        steps=verified_steps,
        created_at=base + timedelta(days=2),
    )

    summaries = {summary.run_id: summary for summary in store.list()}
    assert summaries[latest_id].bundle_verified is True
    assert summaries[unverified_id].bundle_verified is False

    app = create_app(
        sites_dir=fixture_sites_dir,
        runs_dir=store.root,
        log_summary=False,
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/monitoring")
    assert response.status_code == 200
    entries = {entry["site_id"]: entry for entry in response.json()}
    assert "FIXTURE-SITE-1" in entries
    assert entries["FIXTURE-SITE-1"]["run_id"] == latest_id
    assert entries["FIXTURE-SITE-1"]["bundle_verified"] is True
    assert "OTHER-SITE" in entries
