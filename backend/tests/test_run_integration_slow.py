"""Slow integration test: the real protected pipeline on the DEV-EXAMPLE cache.

Requires ``GEOCAM_PIPELINE_PYTHON`` to point at an interpreter that can import
the protected pipeline (the geospectra-app environment).  Deselect with
``-m "not slow"``.  Copies the prepared cache into a temp run workspace, runs
all four observable stages, then builds previews and exercises every preview /
timeseries / artifact route.
"""

from __future__ import annotations

import csv
import hashlib
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from geocam_api.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
SITES_DIR = REPO_ROOT / "data" / "campa_sites"
DEV_SITE = SITES_DIR / "DEV-EXAMPLE"


def _wait(client: TestClient, run_id: str, timeout: float = 600.0) -> dict:
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = client.get(f"/api/v1/jobs/{run_id}").json()
        if job["status"] in {"completed", "failed", "cancelled", "interrupted"}:
            break
        time.sleep(1)
    assert job is not None
    return job


@pytest.mark.slow
def test_dev_example_real_pipeline(tmp_path: Path) -> None:
    pipeline_python = os.environ.get("GEOCAM_PIPELINE_PYTHON")
    if not pipeline_python or not Path(pipeline_python).exists():
        pytest.skip("GEOCAM_PIPELINE_PYTHON is not set to the pipeline interpreter")
    if not DEV_SITE.is_dir():
        pytest.skip("DEV-EXAMPLE fixture is not present")

    app = create_app(
        sites_dir=SITES_DIR,
        runs_dir=tmp_path / "runs",
        cache_root=tmp_path / "cache",
        step_timeout_s=600.0,
        log_summary=False,
    )
    with TestClient(app) as client:
        response = client.post("/api/v1/campa/sites/DEV-EXAMPLE/runs", json={})
        assert response.status_code == 201, response.text
        run_id = response.json()["run_id"]

        job = _wait(client, run_id)
        assert job["status"] == "completed", job
        assert [step["stage"] for step in job["steps"]] == [
            "inspect_cache",
            "build_series",
            "run_audit",
            "verify_bundle",
            "build_previews",
        ]
        assert all(step["status"] == "completed" for step in job["steps"])
        assert job["source_cache_unchanged"] is True
        assert job["steps"][-1]["geocam_stage"] is True

        detail = client.get(f"/api/v1/runs/{run_id}").json()
        assert detail["run"]["status"] == "completed"
        assert detail["bundle_verified"] is True
        assert detail["verdict"]["state"] == "needs_field_verification"
        assert detail["verdict"]["confidence"] is None
        assert any(a["kind"] == "bundle" for a in detail["artifacts"])
        assert any(a["kind"] == "verdict" for a in detail["artifacts"])
        # Cache rasters are indexed as inputs, never as outputs.
        assert detail["inputs"]
        assert all(a["role"] == "input" for a in detail["inputs"])
        assert all(a["kind"] == "input_raster" for a in detail["inputs"])

        # Every preview layer loads.
        layers = client.get(f"/api/v1/runs/{run_id}/layers").json()
        assert layers["available"] is True
        assert layers["groups"][0]["role"] == "input"
        assert layers["groups"][1]["role"] == "output"
        assert layers["dates"]
        for group in layers["groups"]:
            for item in group["items"]:
                png = client.get(item["url"])
                assert png.status_code == 200, item["url"]
                assert png.headers["content-type"] == "image/png"
                assert hashlib.sha256(png.content).hexdigest() == item["png_sha256"]

        # Timeseries equals the run's own annual_summary.csv exactly.
        timeseries = client.get(f"/api/v1/runs/{run_id}/timeseries").json()
        assert timeseries["status"] == "ok"
        workspace = Path(detail["workspace"])
        csv_path = workspace / timeseries["source_csv"]
        with csv_path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        plot_rows = {int(r["season_year"]): r for r in rows if r["region"] == "plot"}
        for point in timeseries["series"]:
            if point["missing"]:
                continue
            csv_row = plot_rows[point["season_year"]]
            assert point["plot"]["ndvi_mean"] == pytest.approx(float(csv_row["ndvi_mean"]))

        # Candidates are either produced or explicitly not produced.
        candidates = client.get(f"/api/v1/runs/{run_id}/candidates").json()
        assert candidates["status"] in {"ok", "not_produced"}

        # Charts deduplicate by sha256.
        charts = client.get(f"/api/v1/runs/{run_id}/charts").json()
        assert charts["available"] is True
        hashes = [c["sha256"] for c in charts["charts"]]
        assert len(hashes) == len(set(hashes))
        for chart in charts["charts"]:
            assert client.get(chart["url"]).status_code == 200

        # All downloads are run-scoped and match the index.
        for artifact in detail["artifacts"][:8]:
            fetched = client.get(f"/api/v1/runs/{run_id}/artifacts/{artifact['id']}")
            assert fetched.status_code == 200
            assert hashlib.sha256(fetched.content).hexdigest() == artifact["sha256"]

        # Sample a point from an analysis raster.
        output_raster = next(
            (a for a in detail["artifacts"] if a["path"].endswith(".tif")), None
        )
        if output_raster is not None:
            sample = client.get(
                f"/api/v1/runs/{run_id}/layers/{output_raster['id']}/sample",
                params={"lon": 77.6, "lat": 12.85},
            ).json()
            assert "outside_extent" in sample

        stdout = client.get(
            f"/api/v1/jobs/{run_id}/log", params={"stream": "stdout", "limit": 10000}
        ).json()
        assert any("PASS: bundle" in line for line in stdout["lines"])
        assert any("Grid consistency" in line for line in stdout["lines"])

        # Phase 4: pipeline report keyed on the explicit bundle id, then live
        # verification; the GeoCAM assessment composes from the same artifacts.
        assert detail["bundle_id"]
        report = client.post(f"/api/v1/runs/{run_id}/reports/pipeline").json()
        assert report["type"] == "pipeline"
        assert report["bundle_id"] == detail["bundle_id"]
        assert report["verification"]["status"] == "pass", report
        assert client.get(f"/api/v1/runs/{run_id}/reports/{report['report_id']}").status_code == 200

        assessment = client.post(f"/api/v1/runs/{run_id}/reports/assessment").json()
        assert assessment["status"] in {"generated", "html_only"}
        assert client.get(f"/api/v1/runs/{run_id}/reports/{assessment['report_id']}").status_code == 200

        listing = client.get(f"/api/v1/runs/{run_id}/reports").json()
        assert {r["report_id"] for r in listing["reports"]} >= {report["report_id"], assessment["report_id"]}

        # Provenance verify returns real CLI results.
        verify = client.post(f"/api/v1/runs/{run_id}/provenance/verify").json()
        assert any(r["status"] == "pass" for r in verify["results"]), verify