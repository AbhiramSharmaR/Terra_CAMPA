"""Inspect_analysis uses the shared newest-analysis selection helper."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.geocam_api.analysis_selection import select_newest_analysis  # noqa: E402
from src.audit.inspect_analysis import _newest_analysis  # noqa: E402


def _manifest(plot_dir: Path, key: str, payload: object) -> Path:
    folder = plot_dir / "analysis" / key
    folder.mkdir(parents=True, exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (folder / "analysis_manifest.json").write_text(text, encoding="utf-8")
    return folder


def test_inspect_uses_newest_generated_utc(tmp_path: Path) -> None:
    plot_dir = tmp_path / "plot"
    _manifest(plot_dir, "3c223764c566716a", {"generated_utc": "2026-02-01T00:00:00Z"})
    _manifest(plot_dir, "9afb527323e3c52e", {"generated_utc": "2026-01-01T00:00:00Z"})
    # Lowest-sorting key has the newer timestamp and must win in inspect too.
    assert _newest_analysis(plot_dir).name == "3c223764c566716a"
    assert select_newest_analysis(plot_dir).name == "3c223764c566716a"


def test_missing_timestamp_fallback(tmp_path: Path) -> None:
    plot_dir = tmp_path / "plot"
    _manifest(plot_dir, "aaa0000000000000", {"generated_utc": "2026-01-01T00:00:00Z"})
    _manifest(plot_dir, "zzz0000000000000", {})
    # Timestamped beats untimestamped.
    assert _newest_analysis(plot_dir).name == "aaa0000000000000"

    tie_dir = tmp_path / "tie"
    _manifest(tie_dir, "bbb0000000000000", {"generated_utc": ""})
    _manifest(tie_dir, "ddd0000000000000", {"generated_utc": 123})
    _manifest(tie_dir, "fff0000000000000", "{invalid json")
    # All untimestamped: lexicographically greatest directory name wins.
    assert _newest_analysis(tie_dir).name == "fff0000000000000"
    assert _newest_analysis(tmp_path / "none") is None
