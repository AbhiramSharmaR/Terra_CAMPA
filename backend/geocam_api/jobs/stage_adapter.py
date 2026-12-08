"""Stdout stage adapter for the GeoCAM Phase 2 pipeline runner.

The protected pipeline emits stable human-readable markers on stdout; there is
no structured progress channel.  This adapter parses those markers into typed
stage events so the job runner can surface real progress without treating a
``Verdict:`` line as completion (completion is ``Bundle:`` or exit 0).

Chart-rendering failures surface as ``CHART_FAILED`` warnings recorded in the
analysis manifest.  They are warnings, not run failures: a step whose stdout
contains only ``CHART_FAILED``-class markers still completes successfully.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

StageKind = Literal["started", "completed", "warning"]


# Observed stdout markers (docs/phases/INSPECTION.md §7):
#   prepare:            "Validated plot", "Audit cache complete"
#   build_series:       "Analysis complete:", "Analysis is up to date:"
#   run_audit:          "Verdict:", then "Bundle:"
#   verify_bundle:      "PASS:"
_STAGE_MARKERS: dict[str, str] = {
    "inspect_cache": "Grid consistency: all cached rasters share the manifest grid.",
    "build_series": "Analysis complete:",
    "run_audit": "Bundle:",
    "verify_bundle": "PASS:",
}

_BUNDLE_RE = re.compile(r"^Bundle:\s*(\S+)\s*$", re.MULTILINE)
_VERDICT_RE = re.compile(r"^Verdict:\s*(\S+)\s*$", re.MULTILINE)
_CHART_FAILED_RE = re.compile(r"CHART_FAILED")
_UP_TO_DATE_RE = re.compile(r"Analysis is up to date:")


@dataclass
class StageEvent:
    kind: StageKind
    stage: str
    detail: str | None = None
    bundle_id: str | None = None
    verdict: str | None = None
    is_warning: bool = False


@dataclass
class StageScan:
    """Result of scanning a chunk of stdout for stage signals."""

    events: list[StageEvent] = field(default_factory=list)
    bundle_id: str | None = None
    verdict: str | None = None
    chart_failed: bool = False
    completed: bool = False
    warning_only_failure: bool = False


def _marker_for_stage(stage: str) -> str | None:
    return _STAGE_MARKERS.get(stage)


def _bundle_id_from_path(value: str) -> str:
    """Extract the bundle directory name from a ``Bundle:`` path marker."""
    cleaned = value.strip().rstrip("/\\")
    if not cleaned:
        return cleaned
    parts = cleaned.replace("\\", "/").split("/")
    return parts[-1] or cleaned


def scan_stdout(chunk: str, stage: str, previous: StageScan | None = None) -> StageScan:
    """Scan a stdout chunk for stage completion, bundle id, verdict, warnings.

    ``previous`` carries forward signals already detected so a bundle id or
    verdict emitted across chunk boundaries is not lost.
    """

    prev = previous or StageScan()
    events: list[StageEvent] = []

    bundle_match = _BUNDLE_RE.search(chunk)
    if bundle_match:
        bundle_id = _bundle_id_from_path(bundle_match.group(1))
        prev.bundle_id = bundle_id
        events.append(
            StageEvent(
                kind="completed",
                stage=stage,
                detail="bundle %s created" % bundle_id,
                bundle_id=bundle_id,
            )
        )

    verdict_match = _VERDICT_RE.search(chunk)
    if verdict_match:
        verdict = verdict_match.group(1)
        prev.verdict = verdict
        events.append(
            StageEvent(kind="warning", stage=stage, detail="verdict %s" % verdict, verdict=verdict)
        )

    if _CHART_FAILED_RE.search(chunk):
        prev.chart_failed = True
        events.append(
            StageEvent(kind="warning", stage=stage, detail="chart rendering recorded CHART_FAILED")
        )

    marker = _marker_for_stage(stage)
    completed = False
    if marker and marker in chunk:
        completed = True
        events.append(StageEvent(kind="completed", stage=stage, detail="stage marker observed"))
    if _UP_TO_DATE_RE.search(chunk) and stage == "build_series":
        # build_series may report "up to date" instead of "Analysis complete:".
        completed = True
        events.append(StageEvent(kind="completed", stage=stage, detail="analysis up to date"))

    prev.completed = prev.completed or completed
    prev.events.extend(events)
    return prev


def is_terminal_success(exit_code: int, scan: StageScan) -> bool:
    """A step succeeds on exit 0 even when CHART_FAILED was recorded."""
    return exit_code == 0
