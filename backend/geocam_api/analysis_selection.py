"""Shared selection of the active analysis directory for a workspace/plot.

Every reader (API, job store, report composer, previews and the pipeline's
inspect_analysis) uses :func:`select_newest_analysis` so they all resolve
``<root>/analysis/<key>`` consistently.

Selection rule
--------------
Pick the analysis directory whose ``analysis_manifest.json`` has the newest
``generated_utc`` string.  Timestamps are compared lexicographically (they are
ISO-8601 UTC strings from the pipeline writer).

Fallback for a missing timestamp
--------------------------------
A missing/short/unreadable manifest, or a manifest whose ``generated_utc`` is
missing, blank or not a string, is treated as having no timestamp.  Untimestamped
directories sort before every timestamped directory (i.e. as oldest).  Ties
(including several untimestamped directories) are broken deterministically by
the lexicographically greatest directory name.
"""

from __future__ import annotations

import json
from pathlib import Path

ANALYSIS_DIRNAME = "analysis"
ANALYSIS_MANIFEST = "analysis_manifest.json"


def _generated_utc(folder: Path) -> str | None:
    path = folder / ANALYSIS_MANIFEST
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("generated_utc")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def select_newest_analysis(root: str | Path) -> Path | None:
    """Return the newest analysis directory under ``<root>/analysis``.

    ``root`` may be a workspace directory or a pipeline plot directory.
    Returns ``None`` when there is no ``analysis`` directory or it contains no
    subdirectories.
    """

    analysis_root = Path(root) / ANALYSIS_DIRNAME
    if not analysis_root.is_dir():
        return None
    candidates = [entry for entry in analysis_root.iterdir() if entry.is_dir()]
    if not candidates:
        return None

    def sort_key(folder: Path) -> tuple[int, str, str]:
        timestamp = _generated_utc(folder)
        if timestamp is None:
            return (0, "", folder.name)
        return (1, timestamp, folder.name)

    candidates.sort(key=sort_key)
    return candidates[-1]
