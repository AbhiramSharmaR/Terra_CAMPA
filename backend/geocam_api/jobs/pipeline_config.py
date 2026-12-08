"""Pipeline block parsing and command building for GeoCAM Phase 2 runs.

A site's ``config.yaml`` may carry an explicit ``pipeline`` block describing
the ordered steps that turn the site's prepared cache into an audited bundle.
Each step names a pipeline stage, a command (as a list of argv strings), the
stdout markers that signal progress, the expected outputs, warning markers
that must not fail a run, and the blueprint stages the step maps to.

Commands may contain placeholders resolved at run time:

* ``{workspace}`` — absolute path of the run workspace
* ``{source_dir}`` — absolute path of the pipeline source directory
* ``{plot_id}`` — plot identifier
* ``{bundle_id}`` — bundle id captured from a previous step's ``Bundle:`` output

The pipeline is executed exclusively as a subprocess via the existing CLI and
``GEOCAM_PIPELINE_PYTHON``; this module only builds the argv lists.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_PLACEHOLDERS = ("workspace", "run_dir", "source_dir", "plot_id", "bundle_id")


@dataclass
class PipelineStep:
    """One ordered pipeline step."""

    stage: str
    command: list[str]
    markers: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    warning_markers: list[str] = field(default_factory=list)
    blueprint_stages: list[str] = field(default_factory=list)


@dataclass
class PipelineConfig:
    """Parsed ``pipeline`` block from a site ``config.yaml``."""

    source_dir: Path
    plot_id: str
    config: dict[str, Any] | None = None
    expected_cache_key: str | None = None
    steps: list[PipelineStep] = field(default_factory=list)

    def resolve_source_dir(self, site_dir: Path) -> Path:
        """Resolve ``source_dir`` relative to the site dir when not absolute."""
        if self.source_dir.is_absolute():
            return self.source_dir
        return (site_dir / self.source_dir).resolve()


def _resolve_placeholders(argv: list[str], values: dict[str, str]) -> list[str]:
    resolved: list[str] = []
    for token in argv:
        for name in _PLACEHOLDERS:
            token = token.replace("{%s}" % name, values.get(name, ""))
        resolved.append(token)
    return resolved


def load_pipeline_config(config_path: str | Path, site_dir: str | Path) -> PipelineConfig:
    """Load and validate the ``pipeline`` block from a site ``config.yaml``."""

    config_path = Path(config_path)
    site_dir = Path(site_dir).resolve()
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError("config.yaml not found: %s" % config_path) from exc
    if not isinstance(raw, dict):
        raise ValueError("config.yaml must contain a mapping")
    block = raw.get("pipeline")
    if not block:
        raise ValueError("config.yaml has no pipeline block")
    if not isinstance(block, dict):
        raise ValueError("pipeline block must be a mapping")

    source_dir_raw = block.get("source_dir")
    if not source_dir_raw:
        raise ValueError("pipeline block is missing source_dir")
    plot_id = block.get("plot_id")
    if not plot_id:
        raise ValueError("pipeline block is missing plot_id")

    raw_steps = block.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError("pipeline block must define a non-empty steps list")

    steps: list[PipelineStep] = []
    for index, raw_step in enumerate(raw_steps):
        if not isinstance(raw_step, dict):
            raise ValueError("pipeline step %d must be a mapping" % index)
        stage = raw_step.get("stage")
        command = raw_step.get("command")
        if not stage or not isinstance(stage, str):
            raise ValueError("pipeline step %d is missing stage" % index)
        if not isinstance(command, list) or not command:
            raise ValueError("pipeline step %d is missing command" % index)
        steps.append(
            PipelineStep(
                stage=stage,
                command=[str(token) for token in command],
                markers=list(raw_step.get("markers") or []),
                outputs=list(raw_step.get("outputs") or []),
                warning_markers=list(raw_step.get("warning_markers") or []),
                blueprint_stages=list(raw_step.get("blueprint_stages") or []),
            )
        )

    return PipelineConfig(
        source_dir=Path(str(source_dir_raw)),
        plot_id=str(plot_id),
        config=block.get("config"),
        expected_cache_key=block.get("expected_cache_key"),
        steps=steps,
    )


def build_commands(
    config: PipelineConfig,
    *,
    workspace: str | Path,
    source_dir: str | Path,
    bundle_id: str | None = None,
) -> list[list[str]]:
    """Build the resolved argv list for each pipeline step.

    ``{bundle_id}`` resolves to the empty string when not yet known; the
    verify_bundle step should only be scheduled after run_audit has captured
    the bundle id, so callers must pass it in at that point.
    """

    values = {
        "workspace": str(Path(workspace).resolve()),
        "run_dir": str(Path(workspace).resolve().parent),
        "source_dir": str(Path(source_dir).resolve()),
        "plot_id": config.plot_id,
        "bundle_id": bundle_id or "",
    }
    return [_resolve_placeholders(step.command, values) for step in config.steps]


def pipeline_python() -> str:
    """Return the Python executable used to run the pipeline subprocess.

    Honors ``GEOCAM_PIPELINE_PYTHON`` when set; otherwise falls back to the
    current interpreter (``sys.executable``).  The pipeline is never run with
    ``--bundle latest``; every step is invoked explicitly.
    """
    return os.environ.get("GEOCAM_PIPELINE_PYTHON") or __import__("sys").executable
