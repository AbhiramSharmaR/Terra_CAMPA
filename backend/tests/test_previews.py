"""Preview service tests (synthetic rasters; no scientific production data)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from fastapi.testclient import TestClient

from geocam_api.jobs.artifact_index import build_artifact_index
from geocam_api.jobs.store import RunStore
from geocam_api.jobs.models import Job, Run, RunRequest, utc_now
from geocam_api.main import create_app
from geocam_api.previews import (
    build_candidates,
    build_charts,
    build_previews,
    build_timeseries,
    sample_artifact,
)
from geocam_api.previews.stretch import (
    band_stretch,
    load_or_compute_site_stretch,
    stretch_for_bands,
)
from geocam_api.previews.thumbnail import choose_scene

_BANDS = ["B02", "B03", "B04", "B08", "B11", "B12"]


def _write_scene(path: Path, *, date_seed: int = 0, valid: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    width = height = 20
    transform = from_origin(782100.0, 1422100.0, 10.0, 10.0)
    data = np.zeros((len(_BANDS), height, width), dtype="uint16")
    for index in range(len(_BANDS)):
        data[index] = 1000 + index * 100 + date_seed
    if not valid:
        data[:, :, :] = 0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=len(_BANDS),
        dtype="uint16",
        crs="EPSG:32643",
        transform=transform,
        nodata=0,
    ) as dataset:
        dataset.write(data)
        for index, name in enumerate(_BANDS, start=1):
            dataset.set_band_description(index, name)


def _write_index_raster(path: Path, *, nodata_corner: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    width = height = 20
    transform = from_origin(782100.0, 1422100.0, 10.0, 10.0)
    data = np.full((1, height, width), 0.4, dtype="float32")
    if nodata_corner:
        data[0, :3, :3] = np.nan
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=1,
        dtype="float32",
        crs="EPSG:32643",
        transform=transform,
        nodata=np.nan,
    ) as dataset:
        dataset.write(data)
        dataset.set_band_description(1, "ndvi")


def _workspace(tmp_path: Path, name: str = "workspace") -> Path:
    return tmp_path / "run" / name


def test_preview_corners_match_independent_pyproj(tmp_path: Path) -> None:
    from pyproj import Transformer
    from rasterio.warp import transform_bounds

    workspace = _workspace(tmp_path)
    scene = workspace / "cache" / "key" / "s2" / "S2A_MSIL2A_20220101T000000_test.tif"
    _write_scene(scene)
    source = tmp_path / "source"
    (source / "cache" / "key" / "s2").mkdir(parents=True)
    (source / "cache" / "key" / "s2" / scene.name).write_bytes(scene.read_bytes())
    (source / "cache" / "key" / "s2" / "index.json").write_text("{}", encoding="utf-8")

    index = build_previews(
        run_id="01RUN", site_id="SITE", workspace=workspace, source_dir=source,
        cache_root=tmp_path / "cache_root",
    )
    sample = next(p for p in index.previews if p.role == "input" and p.kind == "true_colour")
    assert len(sample.corners) == 4

    with rasterio.open(scene) as dataset:
        left, bottom, right, top = transform_bounds(
            dataset.crs, "EPSG:3857", *dataset.bounds, densify_pts=21
        )
    transformer = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)
    expected = [
        transformer.transform(left, top),
        transformer.transform(right, top),
        transformer.transform(right, bottom),
        transformer.transform(left, bottom),
    ]
    for got, want in zip(sample.corners, expected):
        assert got[0] == pytest.approx(want[0], abs=1e-4)
        assert got[1] == pytest.approx(want[1], abs=1e-4)


def test_build_previews_uses_newest_analysis(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    old_dir = workspace / "analysis" / "aaa0000000000000"
    new_dir = workspace / "analysis" / "zzz0000000000000"
    _write_index_raster(old_dir / "baseline" / "baseline_features.tif")
    _write_index_raster(new_dir / "baseline" / "baseline_features.tif")
    (old_dir / "analysis_manifest.json").write_text(
        json.dumps({"generated_utc": "2026-01-01T00:00:00Z"}), encoding="utf-8"
    )
    (new_dir / "analysis_manifest.json").write_text(
        json.dumps({"generated_utc": "2026-02-01T00:00:00Z"}), encoding="utf-8"
    )
    index = build_previews(
        run_id="01RUN", site_id="SITE", workspace=workspace,
        source_dir=tmp_path / "src", cache_root=tmp_path / "cache_root",
    )
    outputs = [p.source_path for p in index.previews if p.role == "output"]
    assert outputs == ["analysis/zzz0000000000000/baseline/baseline_features.tif"]


def test_nodata_becomes_transparent(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    _write_index_raster(workspace / "analysis" / "k" / "baseline" / "baseline_features.tif", nodata_corner=True)
    # rename description to ndvi so it is rendered
    index = build_previews(
        run_id="01RUN", site_id="SITE", workspace=workspace, source_dir=tmp_path / "src",
        cache_root=tmp_path / "cache_root",
    )
    record = next(p for p in index.previews if p.role == "output")
    from PIL import Image

    png = Image.open(workspace.parent / "previews" / Path(record.relative_path).name)
    alpha = np.array(png)[..., 3]
    assert alpha.min() == 0 and alpha.max() == 255


def test_stretch_is_stable_and_shared(tmp_path: Path) -> None:
    source = tmp_path / "source"
    scene_dir = source / "cache" / "k" / "s2"
    scene_dir.mkdir(parents=True)
    _write_scene(scene_dir / "S2A_MSIL2A_20220101T000000_test.tif")
    (source / "cache" / "k" / "s2" / "index.json").write_text("{}", encoding="utf-8")
    first = load_or_compute_site_stretch(source, "SITE", tmp_path / "cache")
    second = load_or_compute_site_stretch(source, "SITE", tmp_path / "cache")
    assert stretch_for_bands(first, ["B04", "B03", "B02"]) == stretch_for_bands(
        second, ["B04", "B03", "B02"]
    )
    assert band_stretch(first, "B04") == band_stretch(second, "B04")


def test_preview_hash_regression(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    _write_index_raster(workspace / "analysis" / "k" / "baseline" / "baseline_features.tif")
    common = dict(site_id="SITE", workspace=workspace, source_dir=tmp_path / "src", cache_root=tmp_path / "cache")
    first = build_previews(run_id="01RUN", **common)
    again = build_previews(run_id="01RUN", **common)
    other = build_previews(run_id="02RUN", **common)
    ids_first = {p.preview_id for p in first.previews}
    ids_again = {p.preview_id for p in again.previews}
    ids_other = {p.preview_id for p in other.previews}
    assert ids_first == ids_again  # rebuild identical
    assert ids_first.isdisjoint(ids_other)  # different runs differ
    hashes_first = {p.preview_id: p.sha256 for p in first.previews}
    hashes_again = {p.preview_id: p.sha256 for p in again.previews}
    assert hashes_first == hashes_again
    # Same underlying raster -> identical PNG bytes (content-addressed).
    assert {p.png_sha256 for p in first.previews} == {p.png_sha256 for p in other.previews}


def test_timeseries_passthrough_and_missing_rows(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    series = workspace / "analysis" / "k" / "series"
    series.mkdir(parents=True)
    header = (
        "plot_id,season_year,season_start,season_end,is_baseline,complete,phase_mode,"
        "years_since_planting,region,ndvi_mean,ndvi_p10,ndvi_p50,ndvi_p90,bsi_mean,ndbi_mean,"
        "n_scenes_used,median_nobs,n_valid_pixels,n_region_pixels,rain_window_mm,"
        "rain_window_anom_pct,rain_prev_monsoon_mm,rain_prev_monsoon_anom_pct\n"
    )
    rows = [
        "w,2021,2021-01-01,2021-04-30,true,true,,,plot,0.31,0,0,0,0,0,10,5,100,400,50,-5,900,10\n",
        "w,2021,2021-01-01,2021-04-30,true,true,,,control,0.30,0,0,0,0,0,10,5,200,400,50,-5,900,10\n",
        "w,2023,2023-01-01,2023-04-30,false,true,,,plot,0.42,0,0,0,0,0,10,5,150,400,60,1,910,11\n",
        "w,2023,2023-01-01,2023-04-30,false,true,,,control,0.35,0,0,0,0,0,10,5,250,400,60,1,910,11\n",
    ]
    (series / "annual_summary.csv").write_text(header + "".join(rows), encoding="utf-8")
    response = build_timeseries("01RUN", workspace)
    assert response.available is True
    points = {p.season_year: p for p in response.series}
    assert points[2021].plot["ndvi_mean"] == pytest.approx(0.31)
    assert points[2023].control["ndvi_mean"] == pytest.approx(0.35)
    assert points[2022].missing is True  # explicit gap between 2021 and 2023
    assert response.missing_periods[0].season_year == 2022


def test_candidates_not_produced(tmp_path: Path) -> None:
    response = build_candidates("01RUN", _workspace(tmp_path))
    assert response.status == "not_produced"
    assert response.reason


def test_sample_nodata_and_outside_extent(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    raster = workspace / "analysis" / "k" / "baseline" / "baseline_features.tif"
    _write_index_raster(raster, nodata_corner=False)
    index = build_artifact_index(workspace, "01RUN")
    artifact = next(a for a in index.artifacts if a.path.endswith(".tif"))
    # Valid point inside the extent.
    inside = sample_artifact(run_id="01RUN", workspace=workspace, artifact=artifact, lon=77.6, lat=12.85)
    assert inside.outside_extent is False
    # Far outside but still a valid UTM coordinate.
    outside = sample_artifact(run_id="01RUN", workspace=workspace, artifact=artifact, lon=77.62, lat=12.86)
    assert outside.outside_extent is True and outside.value is None


def test_thumbnail_uses_manifest_date(tmp_path: Path) -> None:
    source = tmp_path / "source"
    scene_dir = source / "cache" / "k" / "s2"
    scene_dir.mkdir(parents=True)
    _write_scene(scene_dir / "S2A_MSIL2A_20220101T000000_a.tif")
    _write_scene(scene_dir / "S2A_MSIL2A_20230601T000000_b.tif")
    (source / "cache" / "k" / "acquisition_manifest.json").write_text(
        json.dumps({"window": {"start": "2022-01-01", "end": "2022-12-31"}}), encoding="utf-8"
    )
    chosen = choose_scene(source)
    assert chosen is not None
    # 2023 scene is excluded by the manifest window end; 2022 is chosen.
    assert chosen[1] == "2022-01-01"


def test_chart_dedupe_by_sha256(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    analysis = workspace / "analysis" / "k" / "charts"
    bundle = workspace / "bundles" / "b" / "charts"
    analysis.mkdir(parents=True)
    bundle.mkdir(parents=True)
    payload = b"\x89PNG-identical"
    (analysis / "trajectory.png").write_bytes(payload)
    (bundle / "trajectory.png").write_bytes(payload)
    response = build_charts("01RUN", workspace)
    assert response.available is True
    assert len(response.charts) == 1
    assert len(response.charts[0].shared_with) == 2


def _make_run(tmp_path: Path, workspace: Path) -> RunStore:
    store = RunStore(tmp_path / "runs")
    run_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    job = Job(run_id=run_id, status="completed", created_at=utc_now(), updated_at=utc_now())
    run = Run(
        run_id=run_id,
        site_id="SITE",
        request=RunRequest(site_id="SITE"),
        workspace=str(workspace),
        job=job,
    )
    store.create(run)
    return store


def test_candidates_endpoint_is_run_scoped(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    workspace.mkdir(parents=True)
    store = _make_run(tmp_path, workspace)
    app = create_app(sites_dir=tmp_path / "sites", runs_dir=store.root, log_summary=False)
    with TestClient(app) as client:
        response = client.get("/api/v1/runs/01ARZ3NDEKTSV4RRFFQ69G5FAV/candidates")
        assert response.status_code == 200
        assert response.json()["status"] == "not_produced"