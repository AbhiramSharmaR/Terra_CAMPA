"""A1 startup, import and health tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from geocam_api import settings
from geocam_api.main import create_app

BACKEND = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND.parent


def test_main_direct_execution_gives_friendly_message() -> None:
    completed = subprocess.run(
        [sys.executable, str(BACKEND / "geocam_api" / "main.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 2
    combined = completed.stderr + completed.stdout
    assert "must be imported as a package" in combined
    assert "run_api.py" in combined
    assert "Traceback" not in combined


def test_import_as_top_level_module_fails_friendly() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", "import main"],
        cwd=str(BACKEND / "geocam_api"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 2
    assert "must be imported as a package" in (completed.stderr + completed.stdout)


def test_package_imports_from_backend_dir() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", "import geocam_api.main; print('ok')"],
        cwd=str(BACKEND),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 0, completed.stderr
    assert "ok" in completed.stdout


def test_paths_resolve_from_repo_root_not_cwd(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    assert settings.sites_dir() == (REPO_ROOT / "data" / "campa_sites").resolve()
    assert settings.runs_dir() == (REPO_ROOT / "runs").resolve()
    assert settings.cache_dir() == (REPO_ROOT / "geocam_cache").resolve()


def test_dotenv_loader_does_not_override(monkeypatch, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("GEOCAM_TEST_VALUE=from-file\n", encoding="utf-8")
    monkeypatch.delenv("GEOCAM_TEST_VALUE", raising=False)
    settings.load_dotenv(env_file)
    assert os.environ["GEOCAM_TEST_VALUE"] == "from-file"
    monkeypatch.setenv("GEOCAM_TEST_VALUE", "from-env")
    settings.load_dotenv(env_file)
    assert os.environ["GEOCAM_TEST_VALUE"] == "from-env"


def test_health_with_pipeline_python(monkeypatch) -> None:
    monkeypatch.setenv("GEOCAM_PIPELINE_PYTHON", sys.executable)
    with TestClient(create_app(log_summary=False)) as client:
        payload = client.get("/api/v1/health").json()
    assert payload["status"] == "ok"
    assert payload["runs_enabled"] is True
    assert payload["pipeline_python"]
    assert payload["runs_disabled_reason"] is None
    assert payload["runs_dir"]


def test_health_without_pipeline_python(monkeypatch) -> None:
    monkeypatch.delenv("GEOCAM_PIPELINE_PYTHON", raising=False)
    with TestClient(create_app(log_summary=False)) as client:
        payload = client.get("/api/v1/health").json()
    assert payload["runs_enabled"] is False
    assert "GEOCAM_PIPELINE_PYTHON" in payload["runs_disabled_reason"]


def test_startup_summary_reports_fixture_mode(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(
        "GEOCAM_SITES_DIR", str(BACKEND / "tests" / "fixtures" / "campa_sites")
    )
    summary = settings.startup_summary()
    assert summary["fixture_mode"] is True
    assert summary["site_count"] == 1