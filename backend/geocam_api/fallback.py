"""Designated replay fallback per site (Phase 4, F2).

``runs/_fallback.json`` maps a site id to the most recent completed, verified
run, so the live-run screen can offer a clearly-labelled replay if a fresh run
fails.  The file lives beside the runs (it is not a run itself).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FILE_NAME = "_fallback.json"


def _path(runs_root: str | Path) -> Path:
    return Path(runs_root) / FILE_NAME


def load(runs_root: str | Path) -> dict[str, Any]:
    path = _path(runs_root)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def get(runs_root: str | Path, site_id: str) -> dict[str, Any] | None:
    entry = load(runs_root).get(site_id)
    return entry if isinstance(entry, dict) else None


def designate(
    runs_root: str | Path,
    *,
    site_id: str,
    run_id: str,
    bundle_id: str | None,
    reports: list[str] | None = None,
) -> dict[str, Any]:
    data = load(runs_root)
    entry = {
        "site_id": site_id,
        "run_id": run_id,
        "bundle_id": bundle_id,
        "reports": reports or [],
        "designated_utc": datetime.now(timezone.utc).isoformat(),
    }
    data[site_id] = entry
    path = _path(runs_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return entry
