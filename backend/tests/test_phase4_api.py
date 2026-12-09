"""Phase 4 API tests: replay, provenance, preflight, register, report keying."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from geocam_api import fallback as fallback_store
from geocam_api import netguard
from geocam_api import reports as report_store
from geocam_api.main import create_app

from phase4_helpers import write_fake_run, write_fake_site

_RUN = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_RUN_UNVERIFIED = "01ARZ3NDEKTSV4RRFFQ69G5FAW"


def _client(tmp_path: Path) -> TestClient:
    sites = tmp_path / "campa_sites"
    runs = tmp_path / "runs"
    cache = tmp_path / "cache"
    write_fake_site(sites, "TEST-SITE")
    write_fake_run(runs, _RUN, "TEST-SITE")
    write_fake_run(runs, _RUN_UNVERIFIED, "TEST-SITE", verified=False, bundle_id="bundle0002")
    app = create_app(sites_dir=sites, runs_dir=runs, cache_root=cache, log_summary=False)
    return TestClient(app)


def test_bundle_dir_requires_both_ids() -> None:
    ws = Path(".")
    with pytest.raises(ValueError):
        report_store.bundle_dir(ws, None, "b")
    with pytest.raises(ValueError):
        report_store.bundle_dir(ws, "r", None)
    with pytest.raises(ValueError):
        report_store.bundle_dir(ws, "r", "latest")


def test_replay_is_read_only_and_requires_verification(tmp_path: Path) -> None:
    client = _client(tmp_path)
    runs_root = tmp_path / "runs"
    source_request = (runs_root / _RUN / "request.json").read_bytes()
    source_artifacts = (runs_root / _RUN / "artifact_index.json").read_bytes()

    created = client.post(
        "/api/v1/campa/sites/TEST-SITE/runs",
        json={"mode": "replay", "replay_of": _RUN},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["is_replay"] is True
    assert body["replay_of"] == _RUN
    replay_id = body["run_id"]

    # The source run is untouched.
    assert (runs_root / _RUN / "request.json").read_bytes() == source_request
    assert (runs_root / _RUN / "artifact_index.json").read_bytes() == source_artifacts
    # The replay run has no workspace of its own; it points at the source.
    assert not (runs_root / replay_id / "workspace").exists() or not any(
        (runs_root / replay_id / "workspace").iterdir()
    )
    detail = client.get("/api/v1/runs/%s" % replay_id).json()
    assert detail["is_replay"] is True
    assert detail["workspace"] == str(runs_root / _RUN / "workspace")

    # Replay is refused for an unverified run.
    refused = client.post(
        "/api/v1/campa/sites/TEST-SITE/runs",
        json={"mode": "replay", "replay_of": _RUN_UNVERIFIED},
    )
    assert refused.status_code == 409, refused.text


def test_replay_surfaces_source_reports_read_only(tmp_path: Path) -> None:
    client = _client(tmp_path)
    runs_root = tmp_path / "runs"
    report_dir = runs_root / _RUN / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    pdf = report_dir / "assessment.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% phase4 test\n")
    report_store.register_report(
        run_id=_RUN,
        run_dir=runs_root / _RUN,
        record={
            "report_id": "geocam-assessment",
            "type": "assessment",
            "label": "GeoCAM assessment",
            "status": "generated",
            "path": "reports/assessment.pdf",
            "sha256": "0" * 64,
            "size": pdf.stat().st_size,
            "generated_utc": "2026-12-09T00:00:00Z",
            "verification": {"status": "not_applicable"},
            "run_ids": [_RUN],
        },
    )
    created = client.post(
        "/api/v1/campa/sites/TEST-SITE/runs",
        json={"mode": "replay", "replay_of": _RUN},
    )
    assert created.status_code == 201, created.text
    replay_id = created.json()["run_id"]

    listed = client.get("/api/v1/runs/%s/reports" % replay_id).json()
    assert listed["replay_of"] == _RUN
    assert [r["report_id"] for r in listed["reports"]] == ["geocam-assessment"]

    served = client.get("/api/v1/runs/%s/reports/geocam-assessment" % replay_id)
    assert served.status_code == 200, served.text
    assert served.content.startswith(b"%PDF")

    # Generation is read-only for a replay.
    refused = client.post("/api/v1/runs/%s/reports/assessment" % replay_id)
    assert refused.status_code == 409, refused.text


def test_live_run_records_environment_capture(tmp_path: Path) -> None:
    client = _client(tmp_path)
    created = client.post("/api/v1/campa/sites/TEST-SITE/runs", json={})
    assert created.status_code == 201, created.text
    run_id = created.json()["run_id"]
    request = json.loads((tmp_path / "runs" / run_id / "request.json").read_text(encoding="utf-8"))
    environment = request["environment"]
    assert environment["api_version"]
    assert environment["cache_key"] == "testcachekey"
    assert environment["config_sha256"]


def test_provenance_payload_has_chain(tmp_path: Path) -> None:
    client = _client(tmp_path)
    payload = client.get("/api/v1/runs/%s/provenance" % _RUN).json()
    ids = {node["id"] for node in payload["chain"]}
    assert {"boundary", "source_cache", "config", "analysis", "bundle"} <= ids
    assert payload["environment"]["api_version"]


def test_preflight_items(tmp_path: Path) -> None:
    client = _client(tmp_path)
    payload = client.get("/api/v1/preflight").json()
    keys = {item["key"] for item in payload["items"]}
    assert {"api_version", "pipeline_python", "disk_free", "chromium", "sites", "rehearsal", "guard"} <= keys
    assert payload["overall"] in {"ready", "attention", "blocked"}
    for item in payload["items"]:
        assert item["status"] in {"green", "amber", "red"}


def test_register_csv_excludes_fixtures_and_marks_missing(tmp_path: Path) -> None:
    sites = tmp_path / "campa_sites"
    runs = tmp_path / "runs"
    cache = tmp_path / "cache"
    write_fake_site(sites, "TEST-SITE")
    fixture = sites / "FIXTURE-SITE"
    write_fake_site(sites, "FIXTURE-SITE")
    (fixture / ".geocam_fixture").write_text("", encoding="utf-8")
    app = create_app(sites_dir=sites, runs_dir=runs, cache_root=cache, log_summary=False)
    client = TestClient(app)

    response = client.get("/api/v1/campa/sites/register.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    text = response.text
    assert "TEST-SITE" in text
    assert "FIXTURE-SITE" not in text
    assert "Not available in source record" in text  # explicit missing-data marker
    header = text.splitlines()[0]
    assert "boundary_checksum" in header
    assert "readiness_grade" in header


def test_fallback_designation(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    write_fake_run(runs, _RUN, "TEST-SITE")
    entry = fallback_store.designate(runs, site_id="TEST-SITE", run_id=_RUN, bundle_id="bundle0001")
    assert entry["run_id"] == _RUN
    assert fallback_store.get(runs, "TEST-SITE")["run_id"] == _RUN


def test_netguard_refuses_on_network_attempt() -> None:
    guard = netguard.NetworkGuard()
    assert guard.should_block("http://example.com/tile.png") is True
    assert guard.should_block("http://127.0.0.1:8000/api/v1/health") is False
    assert guard.ok is False
    assert netguard.rehearsal_ok(steps_ok=True, blocked=["http://example.com/x"]) is False
    assert netguard.rehearsal_ok(steps_ok=True, blocked=[]) is True
    assert netguard.rehearsal_ok(steps_ok=False, blocked=[]) is False
    env = netguard.offline_env({})
    assert env["HTTPS_PROXY"] == netguard.UNREACHABLE_PROXY
