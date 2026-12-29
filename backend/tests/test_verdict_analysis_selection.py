"""Analysis selection tests: every reader picks newest by manifest timestamp.

``geocam_api.analysis_selection.select_newest_analysis`` is the single helper
used by the API, job store, report composer, previews and the pipeline's
inspect_analysis.  It selects the analysis directory with the newest manifest
``generated_utc``; the missing-timestamp fallback is defined in the helper
docstring and tested below.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from geocam_api.analysis_selection import select_newest_analysis
from geocam_api.jobs.models import Job, Run, RunRequest, utc_now
from geocam_api.jobs.store import RunStore
from geocam_api.jobs.store import _read_verdict as store_read_verdict
from geocam_api.main import _read_verdict as main_read_verdict
from geocam_api.main import create_app
from geocam_api.previews.charts import build_charts
from geocam_api.previews.timeseries import analysis_dir as preview_analysis_dir
from geocam_api.previews.timeseries import build_timeseries
from geocam_api.report_composer.compose import _find_verdict

OLD_KEY = "3c223764c566716a"  # sorts before NEW_KEY
NEW_KEY = "9afb527323e3c52e"


def _payload(state, confidence, confidence_label, headline):
    return {
        "state": state,
        "confidence": confidence,
        "confidence_label": confidence_label,
        "headline": headline,
        "reasons": [],
    }


def _write_analysis(
    workspace: Path,
    key: str,
    *,
    manifest: object = None,
    verdict: dict | None = None,
    chart_bytes: bytes | None = None,
    annual_summary: str | None = None,
) -> Path:
    folder = workspace / "analysis" / key
    folder.mkdir(parents=True, exist_ok=True)
    if manifest is not None:
        text = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (folder / "analysis_manifest.json").write_text(text, encoding="utf-8")
    if verdict is not None:
        (folder / "verdict").mkdir(parents=True, exist_ok=True)
        (folder / "verdict" / "verdict.json").write_text(
            json.dumps(verdict), encoding="utf-8"
        )
    if chart_bytes is not None:
        (folder / "charts").mkdir(parents=True, exist_ok=True)
        (folder / "charts" / "trajectory.png").write_bytes(chart_bytes)
    if annual_summary is not None:
        (folder / "series").mkdir(parents=True, exist_ok=True)
        (folder / "series" / "annual_summary.csv").write_text(
            annual_summary, encoding="utf-8"
        )
    return folder


def test_select_newest_analysis_uses_generated_utc_not_key_order(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_analysis(
        workspace,
        OLD_KEY,
        manifest={"generated_utc": "2026-02-01T00:00:00Z"},
    )
    _write_analysis(
        workspace,
        NEW_KEY,
        manifest={"generated_utc": "2026-01-01T00:00:00Z"},
    )
    # OLD_KEY sorts first lexicographically, but its manifest timestamp is newer.
    assert select_newest_analysis(workspace).name == OLD_KEY

    # Moving NEW_KEY's timestamp forward makes it the newest.
    _write_analysis(
        workspace,
        NEW_KEY,
        manifest={"generated_utc": "2026-03-01T00:00:00Z"},
    )
    assert select_newest_analysis(workspace).name == NEW_KEY


def test_select_newest_analysis_missing_timestamp_fallback(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    # A timestamped analysis beats an untimestamped one even when the
    # untimestamped directory name sorts later.
    _write_analysis(
        workspace,
        "aaa0000000000000",
        manifest={"generated_utc": "2026-01-01T00:00:00Z"},
    )
    _write_analysis(workspace, "zzz0000000000000", manifest={})
    assert select_newest_analysis(workspace).name == "aaa0000000000000"

    # Untimestamped directories (missing key, blank, non-string, invalid JSON
    # or no manifest at all) all tie; the lexicographically greatest name wins.
    untimestamped = tmp_path / "untimestamped"
    _write_analysis(untimestamped, "bbb0000000000000", manifest={"generated_utc": ""})
    _write_analysis(untimestamped, "ccc0000000000000", manifest={"generated_utc": None})
    _write_analysis(untimestamped, "ddd0000000000000", manifest={"generated_utc": 123})
    _write_analysis(untimestamped, "eee0000000000000", manifest="{not json")
    _write_analysis(untimestamped, "fff0000000000000")
    assert select_newest_analysis(untimestamped).name == "fff0000000000000"

    # With no analysis directory at all the helper returns None.
    assert select_newest_analysis(tmp_path / "empty") is None


def test_every_reader_selects_newest_analysis(tmp_path: Path) -> None:
    runs_root = tmp_path / "runs"
    run_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    workspace = runs_root / run_id / "workspace"
    old_verdict = _payload(
        "needs_field_verification", 0.6667, "medium", "old analysis verdict"
    )
    new_verdict = _payload("on_track", 0.90, "high", "newer analysis verdict")
    summary_header = (
        "plot_id,season_year,season_start,season_end,is_baseline,complete,"
        "phase_mode,years_since_planting,region,ndvi_mean,ndvi_p10,ndvi_p50,"
        "ndvi_p90,bsi_mean,ndbi_mean,n_scenes_used,median_nobs,n_valid_pixels,"
        "n_region_pixels,rain_window_mm,rain_window_anom_pct,"
        "rain_prev_monsoon_mm,rain_prev_monsoon_anom_pct\n"
        "w,2023,2023-01-01,2023-04-30,false,true,,1,plot,0.42,0,0,0,0,0,1,1,1,1,1,0,1,0\n"
    )
    # OLD_KEY sorts first, but NEW_KEY has the newer manifest timestamp.
    _write_analysis(
        workspace,
        OLD_KEY,
        manifest={"generated_utc": "2026-01-01T00:00:00Z"},
        verdict=old_verdict,
        chart_bytes=b"old-chart",
        annual_summary=summary_header,
    )
    _write_analysis(
        workspace,
        NEW_KEY,
        manifest={"generated_utc": "2026-02-01T00:00:00Z"},
        verdict=new_verdict,
        chart_bytes=b"new-chart",
        annual_summary=summary_header,
    )

    from_store = store_read_verdict(str(workspace))
    assert from_store is not None and from_store.headline == "newer analysis verdict"

    from_main = main_read_verdict(str(workspace))
    assert from_main is not None and from_main.headline == "newer analysis verdict"

    from_composer = _find_verdict(workspace)
    assert from_composer is not None
    assert from_composer["headline"] == "newer analysis verdict"

    assert preview_analysis_dir(workspace).name == NEW_KEY
    timeseries = build_timeseries("01RUN", workspace)
    assert timeseries.source_csv == "analysis/%s/series/annual_summary.csv" % NEW_KEY
    charts = build_charts("01RUN", workspace)
    assert charts.available is True
    assert [c.source_path for c in charts.charts] == [
        "analysis/%s/charts/trajectory.png" % NEW_KEY
    ]

    # API endpoint reader uses the same selection.
    store = RunStore(runs_root)
    job = Job(run_id=run_id, status="completed", created_at=utc_now(), updated_at=utc_now())
    run = Run(
        run_id=run_id,
        site_id="SITE",
        request=RunRequest(site_id="SITE"),
        workspace=str(workspace),
        job=job,
    )
    store.create(run)
    app = create_app(sites_dir=tmp_path / "sites", runs_dir=store.root, log_summary=False)
    with TestClient(app) as client:
        response = client.get("/api/v1/runs/%s/verdict" % run_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["verdict"]["headline"] == "newer analysis verdict"
    assert body["source_path"] == "analysis/%s/verdict/verdict.json" % NEW_KEY
