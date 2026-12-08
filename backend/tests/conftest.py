from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

REPO_ROOT = BACKEND.parent


@pytest.fixture(autouse=True)
def _default_pipeline_python(monkeypatch):
    """Give tests a valid pipeline interpreter unless a test overrides it.

    The API refuses to create runs when ``GEOCAM_PIPELINE_PYTHON`` is missing or
    invalid; tests that exercise run creation therefore need a valid value.
    Tests that check the disabled state delete/override this explicitly.
    """

    if not os.environ.get("GEOCAM_PIPELINE_PYTHON"):
        monkeypatch.setenv("GEOCAM_PIPELINE_PYTHON", sys.executable)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "slow: integration test that runs the real protected pipeline (deselect with -m 'not slow')",
    )


@pytest.fixture()
def fixture_sites_dir() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "campa_sites"


@pytest.fixture()
def fixture_site_dir(fixture_sites_dir: Path) -> Path:
    return fixture_sites_dir / "FIXTURE-SITE-1"


@pytest.fixture()
def copied_site(tmp_path: Path, fixture_site_dir: Path) -> Path:
    destination = tmp_path / "campa_sites" / "FIXTURE-SITE-1"
    shutil.copytree(fixture_site_dir, destination)
    return destination


@pytest.fixture()
def run_sites_dir() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "run_sites"


@pytest.fixture()
def run_source_dir() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "run_source"


@pytest.fixture()
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture()
def geocam_pipeline_python() -> str:
    """Real pipeline interpreter for the slow integration test."""
    return os.environ.get("GEOCAM_PIPELINE_PYTHON", sys.executable)
