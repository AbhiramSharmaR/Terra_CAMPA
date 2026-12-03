"""Small, failure-tolerant code-version capture for provenance."""

from __future__ import annotations

import subprocess
from pathlib import Path


def get_code_version(cwd: str | Path | None = None) -> dict[str, object]:
    """Return ``{"commit": ..., "dirty": ...}`` or an explicit unknown value.

    Git is optional at runtime. Any failure (missing executable, not a repo,
    timeout) returns ``{"commit": "unknown", "dirty": None}`` rather than
    making an audit run fail.
    """
    unknown = {"commit": "unknown", "dirty": None}
    workdir = str(cwd) if cwd is not None else str(Path.cwd())
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if commit.returncode != 0 or not commit.stdout.strip():
            return dict(unknown)
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if status.returncode != 0:
            return dict(unknown)
        return {
            "commit": commit.stdout.strip(),
            "dirty": bool(status.stdout.strip()),
        }
    except Exception:
        return dict(unknown)
