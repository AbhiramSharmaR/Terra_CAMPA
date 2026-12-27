"""CURRENT BEHAVIOUR UNDER REVIEW (concern 3): old analysis verdict is read.

``backend/geocam_api/main.py:750`` and ``:793``, ``backend/geocam_api/jobs/
store.py:251`` and ``backend/geocam_api/report_composer/compose.py:61`` iterate
``sorted(analysis.glob("*/verdict/verdict.json"))`` and take the first
parseable payload.  Sorting is by analysis key (a hash), not by generation
time, so when several ``analysis/<key>`` directories exist a lower-sorting
(potentially old) analysis wins.

These tests pin the current behaviour only; they are NOT an assertion that the
old analysis should be selected.
"""

from __future__ import annotations

import json
import os
import time

from geocam_api.jobs.store import _read_verdict as store_read_verdict
from geocam_api.main import _read_verdict as main_read_verdict
from geocam_api.report_composer.compose import _find_verdict

# Keys taken from the audit example: the older key sorts before the newer one.
OLD_KEY = "3c223764c566716a"
NEW_KEY = "9afb527323e3c52e"


def _payload(state, confidence, confidence_label, headline):
    return {
        "state": state,
        "confidence": confidence,
        "confidence_label": confidence_label,
        "headline": headline,
        "reasons": [],
    }


def _write_verdict(workspace, key, payload, mtime):
    path = workspace / "analysis" / key / "verdict" / "verdict.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_old_analysis_verdict_is_read_when_several_exist_under_review(tmp_path):
    workspace = tmp_path / "workspace"
    now = time.time()
    old_verdict = _payload(
        "needs_field_verification",
        0.6667,
        "medium",
        "old analysis verdict",
    )
    new_verdict = _payload(
        "on_track",
        0.90,
        "high",
        "newer analysis verdict",
    )
    # Newer analysis has a newer mtime, but the old key sorts first.
    _write_verdict(workspace, OLD_KEY, old_verdict, now - 1000)
    _write_verdict(workspace, NEW_KEY, new_verdict, now)
    assert sorted([OLD_KEY, NEW_KEY]) == [OLD_KEY, NEW_KEY]

    from_store = store_read_verdict(str(workspace))
    assert from_store is not None
    assert from_store.state == old_verdict["state"]
    assert from_store.confidence == 0.6667
    assert from_store.headline == old_verdict["headline"]

    from_main = main_read_verdict(str(workspace))
    assert from_main is not None
    assert from_main.state == old_verdict["state"]
    assert from_main.headline == old_verdict["headline"]

    from_composer = _find_verdict(workspace)
    assert from_composer is not None
    assert from_composer["state"] == old_verdict["state"]
    assert from_composer["headline"] == old_verdict["headline"]
