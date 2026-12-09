"""Shared fixtures for Phase 4 tests (fake runs and fake sites, no pipeline)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from geocam_api.jobs.artifact_index import build_artifact_index
from geocam_api.jobs.models import (
    ArtifactIndex,
    EnvironmentCapture,
    Job,
    Run,
    RunRequest,
    StepResult,
    utc_now,
)

_ANNUAL_SUMMARY = (
    "plot_id,season_year,season_start,season_end,is_baseline,complete,phase_mode,"
    "years_since_planting,region,ndvi_mean,ndvi_p10,ndvi_p50,ndvi_p90,bsi_mean,ndbi_mean,"
    "n_scenes_used,median_nobs,n_valid_pixels,n_region_pixels,rain_window_mm,"
    "rain_window_anom_pct,rain_prev_monsoon_mm,rain_prev_monsoon_anom_pct\n"
    "plot,2021,2021-01-01,2021-04-30,True,True,greening_trajectory,-1,plot,0.31,0.20,0.30,0.42,"
    "0.10,0.05,12,3.0,400,400,55,5,50,0\n"
    "plot,2021,2021-01-01,2021-04-30,True,True,greening_trajectory,-1,control,0.30,0.19,0.29,0.40,"
    "0.11,0.06,12,3.0,400,400,55,5,50,0\n"
    "plot,2023,2023-01-01,2023-04-30,False,True,greening_trajectory,1,plot,0.42,0.30,0.41,0.52,"
    "0.09,0.04,14,3.5,410,420,60,0,48,-3\n"
    "plot,2023,2023-01-01,2023-04-30,False,True,greening_trajectory,1,control,0.35,0.25,0.34,0.45,"
    "0.10,0.05,14,3.5,405,415,60,0,48,-3\n"
)

_S2_SERIES = (
    "plot_id,scene_id,datetime_utc,date,platform,mgrs_tile,region,ndvi_mean,valid_fraction,"
    "n_valid_pixels,n_region_pixels\n"
    "plot,S2A_20210110,2021-01-10,2021-01-10,Sentinel-2A,T43PGQ,plot,0.31,0.9,360,400\n"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_square_boundary(path: Path) -> str:
    payload = {
        "type": "Feature",
        "properties": {"plot_id": "workspace"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [[77.50, 12.90], [77.51, 12.90], [77.51, 12.91], [77.50, 12.91], [77.50, 12.90]]
            ],
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return _sha256(path)


def write_fake_site(sites_dir: Path, site_id: str = "TEST-SITE", *, with_cache: bool = True) -> Path:
    site_dir = sites_dir / site_id
    site_dir.mkdir(parents=True, exist_ok=True)
    checksum = write_square_boundary(site_dir / "boundary" / "boundary.geojson")
    (site_dir / "site.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "site_id": site_id,
                "site_name": "Test Site",
                "state": "Karnataka",
                "boundary_file": {"path": "boundary/boundary.geojson", "checksum": checksum},
                "source_url": "https://example.invalid/site",
            }
        ),
        encoding="utf-8",
    )
    (site_dir / "cache_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "site_id": site_id,
                "cache_key": "testcachekey",
                "status": "ready",
                "date_range": {"start": "2021-01-01", "end": "2023-04-30"},
                "scene_count": 40,
            }
        ),
        encoding="utf-8",
    )
    source_dir = sites_dir.parent / "audit" / ("campa_%s" % site_id)
    if with_cache:
        cache = source_dir / "cache" / "testcachekey"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "acquisition_manifest.json").write_text(
            json.dumps({"cache_key": "testcachekey", "status": "ready"}), encoding="utf-8"
        )
    (site_dir / "config.yaml").write_text(
        "\n".join(
            [
                "site_id: %s" % site_id,
                "plot_id: campa_%s" % site_id,
                "pipeline:",
                "  source_dir: ../../audit/campa_%s" % site_id,
                "  plot_id: campa_%s" % site_id,
                "  expected_cache_key: testcachekey",
                "  steps:",
                "    - stage: inspect_cache",
                "      command: ['-m', 'src.audit.inspect_cache', '{workspace}']",
                "    - stage: run_audit",
                "      command: ['-m', 'src.audit.run_audit', '--plot', '{workspace}/plot.json', '--out-root', '{run_dir}']",
                "    - stage: verify_bundle",
                "      command: ['-m', 'src.audit.verify_bundle', '{workspace}/bundles/{bundle_id}']",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return site_dir


def write_fake_run(
    runs_root: Path,
    run_id: str,
    site_id: str = "TEST-SITE",
    *,
    bundle_id: str = "bundle0001",
    verified: bool = True,
    completed: bool = True,
    with_previews: bool = True,
    verdict_state: str = "needs_field_verification",
) -> Path:
    """Create on-disk run files the store and report composer can read."""

    run_dir = runs_root / run_id
    workspace = run_dir / "workspace"
    analysis = workspace / "analysis" / "abcd1234"
    (analysis / "series").mkdir(parents=True, exist_ok=True)
    (analysis / "series" / "annual_summary.csv").write_text(_ANNUAL_SUMMARY, encoding="utf-8")
    (analysis / "series" / "s2_series.csv").write_text(_S2_SERIES, encoding="utf-8")
    (analysis / "verdict").mkdir(parents=True, exist_ok=True)
    (analysis / "verdict" / "verdict.json").write_text(
        json.dumps(
            {
                "state": verdict_state,
                "confidence": None,
                "confidence_label": "not_applicable",
                "headline": "Field inspection required: only 1 complete post-planting season(s).",
                "reasons": ["only 1 complete post-planting season(s); at least 2 are required"],
                "data_sufficiency": {
                    "passed": False,
                    "failed_gates": ["only 1 complete post-planting season(s); at least 2 are required"],
                },
                "decision_trace": [
                    {"check": "G1_has_post_seasons", "passed": False, "reason": "n_complete_post_seasons=1"},
                    {"check": "P1_latest_did", "passed": False, "reason": "latest_did=0.01, min=0.03"},
                ],
                "phase_mode": "greening_trajectory",
                "thresholds_used": {"verdict_min_post_seasons": 2},
                "limitations": ["All verdict thresholds are uncalibrated starting values."],
            }
        ),
        encoding="utf-8",
    )
    (analysis / "changes").mkdir(parents=True, exist_ok=True)
    (analysis / "changes" / "changes.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8"
    )
    (analysis / "changes" / "changes_summary.json").write_text(
        json.dumps({"available": True, "totals": {"class_area_ha": 0.0}}), encoding="utf-8"
    )
    (workspace / "plot.json").write_text(json.dumps({"plot_id": "workspace"}), encoding="utf-8")
    bundle = workspace / "bundles" / bundle_id
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "provenance.json").write_text(
        json.dumps(
            {
                "bundle_sha256": "b" * 64,
                "boundary_sha256": "a" * 64,
                "result_core_sha256": "c" * 64,
                "config_hash": "d" * 64,
                "cache_key": "testcachekey",
                "analysis_fingerprint": "e" * 64,
                "code_commit": "0" * 40,
                "code_dirty": False,
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "logs").mkdir(exist_ok=True)

    if with_previews:
        previews = run_dir / "previews"
        previews.mkdir(exist_ok=True)
        png = previews / "preview0001.png"
        # 1x1 PNG.
        png.write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                "0000000d49444154789c6360000002000100ffff03000006000557bfabd40000000049454e44ae426082"
            )
        )
        (previews / "index.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "site_id": site_id,
                    "built_utc": "2026-12-01T00:00:00+00:00",
                    "previews": [
                        {
                            "preview_id": "preview0001",
                            "run_id": run_id,
                            "source_artifact_id": None,
                            "kind": "true_colour",
                            "role": "input",
                            "relative_path": "previews/preview0001.png",
                            "url": "/api/v1/runs/%s/previews/preview0001.png" % run_id,
                            "date": "2021-01-10",
                            "period": None,
                            "corners": [[77.50, 12.91], [77.51, 12.91], [77.51, 12.90], [77.50, 12.90]],
                            "legend": {"type": "categorical", "stops": []},
                            "source_crs": "EPSG:4326",
                            "source_resolution": 10.0,
                            "stretch": None,
                            "sha256": "f" * 64,
                            "png_sha256": "0" * 64,
                            "source_path": "cache/testcachekey/s2/S2A.tif",
                            "width": 10,
                            "height": 10,
                            "subtitle": "Sentinel-2A · 2021-01-10 · True colour",
                        }
                    ],
                    "warnings": [],
                }
            ),
            encoding="utf-8",
        )

    steps = [
        StepResult(stage="inspect_cache", status="completed", started_at=utc_now(), finished_at=utc_now()),
        StepResult(
            stage="run_audit",
            status="completed",
            bundle_id=bundle_id,
            started_at=utc_now(),
            finished_at=utc_now(),
        ),
        StepResult(
            stage="verify_bundle",
            status="completed" if verified else "failed",
            started_at=utc_now(),
            finished_at=utc_now(),
        ),
    ]
    job = Job(
        run_id=run_id,
        status="completed" if completed else "failed",
        steps=steps,
        created_at=utc_now(),
        updated_at=utc_now(),
        started_at=utc_now(),
        finished_at=utc_now(),
    )
    environment = EnvironmentCapture(captured_utc=utc_now(), api_version="0.1.0", repo_head="0" * 40)
    request = RunRequest(site_id=site_id, environment=environment)
    (run_dir / "request.json").write_text(
        json.dumps(request.model_dump(mode="json"), indent=2), encoding="utf-8"
    )
    (run_dir / "job.json").write_text(
        json.dumps(job.model_dump(mode="json"), indent=2), encoding="utf-8"
    )
    index = build_artifact_index(workspace, run_id)
    (run_dir / "artifact_index.json").write_text(
        json.dumps(index.model_dump(mode="json"), indent=2), encoding="utf-8"
    )
    return workspace


def fake_run_model(runs_root: Path, run_id: str, site_id: str = "TEST-SITE") -> Run:
    from geocam_api.jobs.store import RunStore

    run = RunStore(runs_root).get(run_id)
    assert run is not None
    return run
