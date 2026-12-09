"""Report registry and pipeline-report generation (Phase 4).

A report is always identified by ``(run_id, report_id)``.  A pipeline report
additionally keys on ``(run_id, bundle_id)`` through
:func:`bundle_dir`, because bundle ids are content-addressed.

The pipeline's own report CLI is executed as a subprocess inside the run
workspace with an explicit bundle id (never ``latest``); the GeoCAM assessment
and consolidated reports are composed (presentation-only) by
``geocam_api.report_composer``.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bundle_dir(run_workspace: str | Path, run_id: str | None, bundle_id: str | None) -> Path:
    """Resolve a bundle directory, refusing to key on ``bundle_id`` alone.

    Raises ``ValueError`` when either id is missing.  Never accepts the literal
    string ``"latest"``.
    """

    if not run_id:
        raise ValueError("a bundle is always looked up with its run_id (key on (run_id, bundle_id))")
    if not bundle_id:
        raise ValueError("bundle_id is required")
    if bundle_id == "latest":
        raise ValueError("'latest' is not a valid bundle id; pass an explicit bundle id")
    workspace = Path(run_workspace).resolve()
    candidate = (workspace / "bundles" / bundle_id).resolve()
    try:
        candidate.relative_to(workspace)
    except ValueError as exc:
        raise ValueError("bundle path escapes the run workspace") from exc
    return candidate


# ---------------------------------------------------------------------------
# Registry storage
# ---------------------------------------------------------------------------


def reports_dir(run_dir: str | Path) -> Path:
    return Path(run_dir) / "reports"


def registry_path(run_dir: str | Path) -> Path:
    return reports_dir(run_dir) / "registry.json"


def load_registry(run_dir: str | Path) -> list[dict[str, Any]]:
    path = registry_path(run_dir)
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    reports = payload.get("reports")
    return list(reports) if isinstance(reports, list) else []


def save_registry(run_dir: str | Path, reports: list[dict[str, Any]]) -> None:
    path = registry_path(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps({"reports": reports}, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def upsert_report(run_dir: str | Path, record: dict[str, Any]) -> None:
    reports = load_registry(run_dir)
    reports = [item for item in reports if item.get("report_id") != record.get("report_id")]
    reports.append(record)
    save_registry(run_dir, reports)


# ---------------------------------------------------------------------------
# Consolidated reports live in a global (non-run) registry
# ---------------------------------------------------------------------------

_CONSOLIDATED_DIR_NAME = "_consolidated"


def consolidated_root(runs_root: str | Path) -> Path:
    return Path(runs_root) / _CONSOLIDATED_DIR_NAME


def load_consolidated(runs_root: str | Path) -> list[dict[str, Any]]:
    path = consolidated_root(runs_root) / "registry.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    reports = payload.get("reports")
    return list(reports) if isinstance(reports, list) else []


def save_consolidated(runs_root: str | Path, reports: list[dict[str, Any]]) -> None:
    root = consolidated_root(runs_root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "registry.json"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps({"reports": reports}, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def upsert_consolidated(runs_root: str | Path, record: dict[str, Any]) -> None:
    reports = load_consolidated(runs_root)
    reports = [item for item in reports if item.get("report_id") != record.get("report_id")]
    reports.append(record)
    save_consolidated(runs_root, reports)


def list_run_reports(run_id: str, run_dir: str | Path, runs_root: str | Path) -> list[dict[str, Any]]:
    """All reports visible for a run (run-scoped plus consolidated members)."""

    records = load_registry(run_dir)
    for record in load_consolidated(runs_root):
        if run_id in (record.get("run_ids") or []):
            records.append(record)
    return records


def find_run_report(
    run_id: str, report_id: str, run_dir: str | Path, runs_root: str | Path
) -> dict[str, Any] | None:
    for record in list_run_reports(run_id, run_dir, runs_root):
        if record.get("report_id") == report_id:
            return record
    return None


# ---------------------------------------------------------------------------
# Pipeline report (the pipeline's own tool, unchanged)
# ---------------------------------------------------------------------------


def _pipeline_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(_REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _run_pipeline(argv: list[str], *, timeout: float = 900.0) -> tuple[int, str, str]:
    from . import settings
    from .jobs.pipeline_config import pipeline_python

    settings.ensure_env_loaded()
    command = [pipeline_python()] + argv
    completed = subprocess.run(
        command,
        cwd=str(_REPO_ROOT),
        env=_pipeline_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return completed.returncode, completed.stdout or "", completed.stderr or ""


def verify_bundle_live(workspace: str | Path, bundle_id: str) -> dict[str, Any]:
    """Run the pipeline's ``verify_bundle`` CLI live for one bundle."""

    bundle = Path(workspace).resolve() / "bundles" / bundle_id
    code, out, err = _run_pipeline(["-m", "src.audit.verify_bundle", str(bundle)])
    return {
        "status": "pass" if code == 0 else "fail",
        "output": (out or err or "").strip(),
        "verified_utc": _now(),
    }


def verify_pipeline_report(workspace: str | Path, bundle_id: str) -> dict[str, Any]:
    report_dir = Path(workspace).resolve() / "reports" / bundle_id
    code, out, err = _run_pipeline(
        ["-m", "src.audit.report.verify_report", str(report_dir)]
    )
    problems: list[str] = []
    if code != 0:
        for line in (out or err).splitlines():
            stripped = line.strip()
            if stripped.startswith("- "):
                problems.append(stripped[2:].strip())
        if not problems:
            problems.append((err or out or "verify_report failed").strip()[:500])
    return {
        "status": "pass" if code == 0 and not problems else "fail",
        "problems": problems,
        "verified_utc": _now(),
    }


def generate_pipeline_report(
    *,
    run_id: str,
    workspace: str | Path,
    run_dir: str | Path,
    bundle_id: str,
) -> dict[str, Any]:
    """Run make_report + verify_report for one explicit bundle id."""

    workspace_path = Path(workspace).resolve()
    # Keying on (run_id, bundle_id) is enforced by bundle_dir.
    bundle_dir(workspace_path, run_id, bundle_id)

    argv = [
        "-m",
        "src.audit.report.make_report",
        "--plot-dir",
        str(workspace_path),
        "--bundle",
        bundle_id,
    ]
    code, out, err = _run_pipeline(argv)
    pdf_path = workspace_path / "reports" / bundle_id / "report.pdf"
    if code not in (0, 2) or not pdf_path.is_file():
        raise RuntimeError(
            "pipeline report failed (exit %s): %s"
            % (code, (err or out or "no output").strip()[-800:])
        )
    bundle_failed = code == 2
    verification = verify_pipeline_report(workspace_path, bundle_id)
    record = {
        "report_id": "pipeline-%s" % bundle_id,
        "type": "pipeline",
        "label": "Pipeline report",
        "bundle_id": bundle_id,
        "status": "generated",
        "path": pdf_path.relative_to(Path(run_dir).resolve()).as_posix(),
        "sha256": sha256_file(pdf_path),
        "size": pdf_path.stat().st_size,
        "generated_utc": _now(),
        "verification": verification,
        "bundle_failed": bundle_failed,
        "run_ids": [run_id],
    }
    upsert_report(run_dir, record)
    return record


def register_report(
    *,
    run_id: str,
    run_dir: str | Path,
    record: dict[str, Any],
) -> dict[str, Any]:
    """Register a composed (assessment/consolidated) report under a run."""

    record.setdefault("run_ids", [run_id])
    upsert_report(run_dir, record)
    return record


def resolve_record_path(
    record: dict[str, Any], run_dir: str | Path, runs_root: str | Path
) -> Path | None:
    """Resolve a report record's file path safely."""

    relative = record.get("path")
    if not relative:
        return None
    if record.get("type") == "consolidated":
        root = consolidated_root(runs_root)
        candidate = (root / relative).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            return None
    else:
        base = Path(run_dir).resolve()
        candidate = (base / relative).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            return None
    return candidate if candidate.is_file() else None
