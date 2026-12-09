"""Pre-flight readiness checks for the demo (Phase 4, E3/F).

Every item is a live check with a status, a reason and a fix command.  The
overall state is "ready" only when every item is green.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import settings

_INSPECT_CACHE_TTL_S = 60.0
_INSPECT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

_GREEN = "green"
_AMBER = "amber"
_RED = "red"


def _item(key: str, label: str, status: str, detail: str, fix: str | None = None) -> dict[str, Any]:
    return {"key": key, "label": label, "status": status, "detail": detail, "fix": fix}


def _run_inspect_cache(source_dir: str | Path) -> dict[str, Any]:
    from .jobs.pipeline_config import pipeline_python

    key = str(Path(source_dir))
    now = time.time()
    cached = _INSPECT_CACHE.get(key)
    if cached and now - cached[0] < _INSPECT_CACHE_TTL_S:
        return cached[1]
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(repo_root) + os.pathsep + env.get("PYTHONPATH", "")
    result: dict[str, Any] = {"ok": False, "output": ""}
    try:
        completed = subprocess.run(
            [pipeline_python(), "-m", "src.audit.inspect_cache", str(source_dir)],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        result = {
            "ok": completed.returncode == 0,
            "output": (completed.stdout or completed.stderr or "").strip()[-400:],
        }
    except Exception as exc:
        result = {"ok": False, "output": str(exc)}
    _INSPECT_CACHE[key] = (now, result)
    return result


def _latest_verified_run(store, site_id: str):
    best = None
    for summary in store.list():
        if summary.site_id != site_id:
            continue
        if summary.status != "completed":
            continue
        run = store.get(summary.run_id)
        if run is None:
            continue
        verified = any(
            step.stage == "verify_bundle" and step.status == "completed" for step in run.job.steps
        )
        if not verified:
            continue
        if best is None or summary.created_at > best[0].created_at:
            best = (summary, run)
    return best


def build_preflight(registry, store, cache_root: Path) -> dict[str, Any]:
    items: list[dict[str, Any]] = []

    from . import __version__

    items.append(_item("api_version", "GeoCAM API version", _GREEN, "API %s is running." % __version__))

    info = settings.pipeline_python_info()
    if info.runs_enabled:
        items.append(
            _item(
                "pipeline_python",
                "Pipeline interpreter reachable",
                _GREEN,
                "%s (%s)" % (info.path, info.version or "version unknown"),
            )
        )
    else:
        items.append(
            _item(
                "pipeline_python",
                "Pipeline interpreter reachable",
                _RED,
                info.disabled_reason or "not configured",
                fix=(
                    "Set GEOCAM_PIPELINE_PYTHON in backend/.env to the pipeline "
                    "interpreter (e.g. C:\\path\\to\\geospectra-app\\python.exe)."
                ),
            )
        )

    try:
        usage = shutil.disk_usage(str(store.root))
        free_gb = usage.free / (1024 ** 3)
        status = _GREEN if free_gb >= 5 else (_AMBER if free_gb >= 1 else _RED)
        items.append(
            _item("disk_free", "Disk free", status, "%.1f GB free." % free_gb)
        )
    except OSError as exc:
        items.append(_item("disk_free", "Disk free", _RED, str(exc)))

    try:
        from .report_composer import chromium_available

        available, reason = chromium_available()
    except Exception as exc:  # pragma: no cover - defensive
        available, reason = False, str(exc)
    items.append(
        _item(
            "chromium",
            "Chromium for PDF reports",
            _GREEN if available else _AMBER,
            "Chromium is available." if available else (reason or "not available"),
            fix=None if available else "backend\\.venv\\Scripts\\python.exe -m playwright install chromium",
        )
    )

    site_ids = [sid for sid in registry.site_ids() if not (registry.site_dir(sid) / ".geocam_fixture").is_file()]
    cache_problems: list[str] = []
    grade_summary: list[str] = []
    preview_problems: list[str] = []
    for site_id in site_ids:
        bundle = registry.load(site_id)
        if bundle is None or bundle.record is None:
            cache_problems.append("%s: record could not be loaded" % site_id)
            continue
        grade = bundle.readiness.grade if bundle.readiness else "?"
        grade_summary.append("%s: %s" % (site_id, grade))
        if bundle.pipeline is None or not bundle.pipeline.available:
            cache_problems.append("%s: pipeline not available" % site_id)
        elif bundle.pipeline.source_dir:
            inspected = _run_inspect_cache(bundle.pipeline.source_dir)
            if not inspected["ok"]:
                cache_problems.append("%s: inspect_cache reported a problem" % site_id)
        latest = _latest_verified_run(store, site_id)
        if latest is None:
            preview_problems.append("%s: no verified run" % site_id)
        else:
            index = store.run_dir(latest[1].run_id) / "previews" / "index.json"
            if not index.is_file():
                preview_problems.append("%s: previews missing" % site_id)

    if not site_ids:
        items.append(_item("sites", "Registered sites", _AMBER, "No non-fixture sites are registered."))
    else:
        bad_grade = [line for line in grade_summary if not line.endswith(": A")]
        items.append(
            _item(
                "sites",
                "Registered sites and grades",
                _GREEN if not bad_grade else _AMBER,
                "; ".join(grade_summary) or "no sites",
            )
        )

    if site_ids:
        if cache_problems:
            items.append(
                _item(
                    "cache_verified",
                    "Each site's cache verified (inspect_cache)",
                    _RED,
                    "; ".join(cache_problems),
                    fix="Run: backend\\.venv\\Scripts\\python.exe -m geocam_api.onboard finalize <site>",
                )
            )
        else:
            items.append(
                _item(
                    "cache_verified",
                    "Each site's cache verified (inspect_cache)",
                    _GREEN,
                    "inspect_cache passed for every registered site.",
                )
            )
        items.append(
            _item(
                "previews",
                "Previews present for the latest verified run",
                _GREEN if not preview_problems else _AMBER,
                "; ".join(preview_problems) if preview_problems else "Previews are present for every site.",
            )
        )

    rehearsal_path = Path(cache_root) / "rehearsal" / "latest.json"
    if rehearsal_path.is_file():
        try:
            payload = json.loads(rehearsal_path.read_text(encoding="utf-8"))
            ok = bool(payload.get("ok"))
            items.append(
                _item(
                    "rehearsal",
                    "Last offline rehearsal",
                    _GREEN if ok else _RED,
                    "%s · %s" % (payload.get("finished_utc"), "passed" if ok else "did not pass"),
                )
            )
        except (OSError, ValueError) as exc:
            items.append(_item("rehearsal", "Last offline rehearsal", _AMBER, "unreadable: %s" % exc))
    else:
        items.append(
            _item(
                "rehearsal",
                "Last offline rehearsal",
                _AMBER,
                "No rehearsal has been recorded.",
                fix="python scripts\\geocam\\tasks.py rehearse",
            )
        )

    head, protected_clean = settings.repo_state()
    if protected_clean is True:
        items.append(_item("guard", "Protected pipeline clean", _GREEN, "No protected changes (HEAD %s)." % (head or "?")[:10]))
    elif protected_clean is False:
        items.append(
            _item(
                "guard",
                "Protected pipeline clean",
                _RED,
                "A protected file is modified in the working tree.",
                fix="Finish the current commit or restore the protected file.",
            )
        )
    else:
        items.append(_item("guard", "Protected pipeline clean", _AMBER, "Protected state could not be checked."))

    statuses = {item["status"] for item in items}
    overall = "ready" if statuses == {_GREEN} else ("blocked" if _RED in statuses else "attention")
    return {
        "overall": overall,
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "items": items,
    }
