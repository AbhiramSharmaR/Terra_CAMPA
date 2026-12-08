"""Phase 2 run/job/artifact API tests plus a fast fake-pipeline end-to-end run."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from geocam_api.main import create_app


def _client(tmp_path: Path, sites_dir: Path, *, timeout: float = 5.0) -> TestClient:
    app = create_app(
        sites_dir=sites_dir,
        runs_dir=tmp_path / "runs",
        step_timeout_s=timeout,
    )
    return TestClient(app)


def test_create_run_without_pipeline_returns_409(
    fixture_sites_dir: Path, tmp_path: Path
) -> None:
    client = _client(tmp_path, fixture_sites_dir)
    response = client.post("/api/v1/campa/sites/FIXTURE-SITE-1/runs", json={})
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "pipeline" in detail["message"].lower()
    assert detail["reasons"]


def test_unknown_site_and_run_return_404(fixture_sites_dir: Path, tmp_path: Path) -> None:
    client = _client(tmp_path, fixture_sites_dir)
    assert client.post("/api/v1/campa/sites/NOPE/runs", json={}).status_code == 404
    assert client.get("/api/v1/runs/NOPE").status_code == 404
    assert client.get("/api/v1/jobs/NOPE").status_code == 404
    assert client.get("/api/v1/jobs/NOPE/log").status_code == 404
    assert client.post("/api/v1/jobs/NOPE/cancel").status_code == 404
    assert client.get("/api/v1/runs/NOPE/artifacts").status_code == 404


def test_list_runs_empty(fixture_sites_dir: Path, tmp_path: Path) -> None:
    client = _client(tmp_path, fixture_sites_dir)
    assert client.get("/api/v1/runs").json() == {"runs": []}
    assert client.get("/api/v1/campa/sites/FIXTURE-SITE-1/runs").json() == {"runs": []}


def test_log_rejects_unknown_stream(run_sites_dir: Path, tmp_path: Path) -> None:
    client = _client(tmp_path, run_sites_dir)
    response = client.post("/api/v1/campa/sites/RUN-TEST/runs", json={})
    run_id = response.json()["run_id"]
    assert client.get(f"/api/v1/jobs/{run_id}/log?stream=bogus").status_code == 422


def test_artifact_traversal_rejected(run_sites_dir: Path, tmp_path: Path) -> None:
    client = _client(tmp_path, run_sites_dir)
    # The unscoped route is removed: it returns 410 pointing at the run-scoped route.
    legacy = client.get("/api/v1/artifacts/deadbeef")
    assert legacy.status_code == 410
    assert "runs" in legacy.json()["detail"]["new_route"]
    # Run-scoped traversal and unknown ids are rejected.
    assert client.get("/api/v1/runs/NOPE/artifacts/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/api/v1/runs/NOPE/artifacts/deadbeef").status_code == 404


def test_fake_pipeline_end_to_end(monkeypatch, run_sites_dir: Path, tmp_path: Path) -> None:
    monkeypatch.setenv("GEOCAM_PIPELINE_PYTHON", sys.executable)
    app = create_app(
        sites_dir=run_sites_dir,
        runs_dir=tmp_path / "runs",
        step_timeout_s=30.0,
    )
    with TestClient(app) as client:
        response = client.post("/api/v1/campa/sites/RUN-TEST/runs", json={})
        assert response.status_code == 201
        run_id = response.json()["run_id"]

        deadline = time.time() + 60
        job = None
        while time.time() < deadline:
            job = client.get(f"/api/v1/jobs/{run_id}").json()
            if job["status"] in {"completed", "failed", "cancelled", "interrupted"}:
                break
            time.sleep(0.2)

        assert job is not None
        assert job["status"] == "completed", job
        # Four pipeline steps plus the post-run GeoCAM previews stage.
        assert [step["status"] for step in job["steps"]] == ["completed"] * 5
        assert job["steps"][-1]["stage"] == "build_previews"
        assert job["steps"][-1]["geocam_stage"] is True
        assert job["source_cache_unchanged"] is True

        # Captured bundle id used by verify_bundle (never "latest").
        verify_command = job["steps"][-2]["command"]
        assert "latest" not in verify_command
        assert verify_command[-1].endswith("bundles/fakebundle0001")

        detail = client.get(f"/api/v1/runs/{run_id}").json()
        assert detail["run"]["status"] == "completed"
        assert detail["bundle_id"] == "fakebundle0001"
        assert detail["bundle_verified"] is True
        assert detail["verdict"]["state"] == "needs_field_verification"

        artifacts = detail["artifacts"]
        assert any(a["kind"] == "bundle" for a in artifacts)
        assert any(a["kind"] == "verdict" for a in artifacts)

        # Fetch the first artifact by its run-scoped id.
        artifact = artifacts[0]
        fetched = client.get(f"/api/v1/runs/{run_id}/artifacts/{artifact['id']}")
        assert fetched.status_code == 200


def test_cross_run_artifact_isolation(monkeypatch, run_sites_dir: Path, tmp_path: Path) -> None:
    """Two runs of the same site have disjoint artifact ids and own bytes."""

    import hashlib

    monkeypatch.setenv("GEOCAM_PIPELINE_PYTHON", sys.executable)
    app = create_app(sites_dir=run_sites_dir, runs_dir=tmp_path / "runs", step_timeout_s=30.0)
    with TestClient(app) as client:
        run_ids = []
        for _ in range(2):
            response = client.post("/api/v1/campa/sites/RUN-TEST/runs", json={})
            assert response.status_code == 201
            run_ids.append(response.json()["run_id"])

        indexes = {}
        for run_id in run_ids:
            deadline = time.time() + 60
            while time.time() < deadline:
                job = client.get(f"/api/v1/jobs/{run_id}").json()
                if job["status"] in {"completed", "failed", "cancelled", "interrupted"}:
                    break
                time.sleep(0.2)
            assert job["status"] == "completed", job
            detail = client.get(f"/api/v1/runs/{run_id}").json()
            indexes[run_id] = {a["path"]: a for a in detail["artifacts"]}

        first = {a["id"] for a in indexes[run_ids[0]].values()}
        second = {a["id"] for a in indexes[run_ids[1]].values()}
        assert first.isdisjoint(second)

        # Every download matches that run's own index entry (sha256 + bytes).
        for run_id, by_path in indexes.items():
            for path, entry in list(by_path.items())[:6]:
                fetched = client.get(f"/api/v1/runs/{run_id}/artifacts/{entry['id']}")
                assert fetched.status_code == 200
                assert hashlib.sha256(fetched.content).hexdigest() == entry["sha256"]
                assert entry["path"] == path


def test_openapi_contains_phase_two_paths(fixture_sites_dir: Path, tmp_path: Path) -> None:
    client = _client(tmp_path, fixture_sites_dir)
    document = client.get("/openapi.json").json()
    paths = document["paths"]
    assert "/api/v1/runs" in paths
    assert "/api/v1/jobs/{run_id}" in paths
    assert "/api/v1/jobs/{run_id}/log" in paths
    assert "/api/v1/jobs/{run_id}/cancel" in paths
    assert "/api/v1/runs/{run_id}/artifacts" in paths
    assert "/api/v1/artifacts/{artifact_id}" in paths
    for schema in ("RunSummary", "JobResponse", "LogResponse", "Artifact", "RunDetailResponse"):
        assert schema in document["components"]["schemas"]
