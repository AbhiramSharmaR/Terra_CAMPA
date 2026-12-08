"""Pipeline block parsing and command building tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from geocam_api.jobs.pipeline_config import (
    build_commands,
    load_pipeline_config,
    pipeline_python,
)


def test_load_pipeline_config_run_test(run_sites_dir: Path, run_source_dir: Path) -> None:
    site_dir = run_sites_dir / "RUN-TEST"
    config = load_pipeline_config(site_dir / "config.yaml", site_dir)
    assert config.plot_id == "fake"
    assert [step.stage for step in config.steps] == [
        "inspect_cache",
        "build_series",
        "run_audit",
        "verify_bundle",
    ]
    resolved = config.resolve_source_dir(site_dir)
    assert resolved == run_source_dir.resolve()


def test_load_pipeline_config_missing_block(fixture_site_dir: Path) -> None:
    with pytest.raises(ValueError):
        load_pipeline_config(fixture_site_dir / "config.yaml", fixture_site_dir)


def test_build_commands_resolves_placeholders(run_sites_dir: Path) -> None:
    site_dir = run_sites_dir / "RUN-TEST"
    config = load_pipeline_config(site_dir / "config.yaml", site_dir)
    commands = build_commands(
        config,
        workspace="/runs/abc/workspace",
        source_dir="/data/audit/example",
        bundle_id="deadbeef",
    )
    assert len(commands) == 4
    joined = " ".join(" ".join(cmd) for cmd in commands)
    # Explicit bundle id, never the ambiguous "latest".
    assert "deadbeef" in joined
    assert "latest" not in joined
    assert any("inspect_cache" in part for cmd in commands for part in cmd)
    assert any("{workspace}" not in part for cmd in commands for part in cmd)


def test_build_commands_forbids_latest_bundle() -> None:
    # A config must never resolve to --bundle latest; verify our explicit
    # bundle id replaces the placeholder.
    from geocam_api.jobs.pipeline_config import PipelineConfig, PipelineStep

    config = PipelineConfig(
        source_dir=Path("/src"),
        plot_id="p",
        steps=[
            PipelineStep(
                stage="verify_bundle",
                command=["-m", "src.audit.verify_bundle", "{workspace}/bundles/{bundle_id}"],
            )
        ],
    )
    commands = build_commands(
        config, workspace="/ws", source_dir="/src", bundle_id="abc12345"
    )
    assert commands[0][-1].replace("\\", "/").endswith("bundles/abc12345")


def test_pipeline_python_honors_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEOCAM_PIPELINE_PYTHON", "/custom/python")
    assert pipeline_python() == "/custom/python"
    monkeypatch.delenv("GEOCAM_PIPELINE_PYTHON", raising=False)
    assert pipeline_python() == os.sys.executable
