"""Phase 4 report composer tests (presentation-only, artifact-derived)."""

from __future__ import annotations

import json
from pathlib import Path

from geocam_api.jobs.artifact_index import ArtifactIndex
from geocam_api.report_composer import compose_assessment, compose_consolidated

from phase4_helpers import write_fake_site, write_fake_run

_RUN = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_RUN2 = "01ARZ3NDEKTSV4RRFFQ69G5FAW"


def _artifact_index(run_dir: Path) -> ArtifactIndex:
    return ArtifactIndex.model_validate(
        json.loads((run_dir / "artifact_index.json").read_text(encoding="utf-8"))
    )


def test_assessment_uses_only_artifact_values(tmp_path: Path, monkeypatch) -> None:
    runs_root = tmp_path / "runs"
    sites_dir = tmp_path / "campa_sites"
    write_fake_site(sites_dir, "TEST-SITE")
    workspace = write_fake_run(runs_root, _RUN, "TEST-SITE")
    run_dir = runs_root / _RUN

    monkeypatch.setattr(
        "geocam_api.report_composer.compose.html_to_pdf", lambda *a, **k: (False, "test mode")
    )
    site = json.loads((sites_dir / "TEST-SITE" / "site.json").read_text(encoding="utf-8"))
    record = compose_assessment(
        run_id=_RUN,
        site_id="TEST-SITE",
        workspace=workspace,
        run_dir=run_dir,
        bundle_id="bundle0001",
        site_record=site,
        boundary_summary={"area_ha_projected": 123.0, "reported_area_ha": 120.0, "geometry_valid": True},
        readiness={"grade": "B", "reasons": ["coverage incomplete"]},
        environment={"pipeline_python": "python", "env_fingerprint": "f" * 64},
        artifact_index=_artifact_index(run_dir),
    )
    assert record["status"] == "html_only"
    html = (run_dir / "reports" / "geocam_assessment.html").read_text(encoding="utf-8")

    # Values come from the artifacts / site record.
    assert "Test Site" in html
    assert "TEST-SITE" in html
    assert "2023" in html  # season year from annual_summary.csv
    assert "Insufficient evidence" in html  # mapped from the verdict fixture
    assert "Field verification recommended by the pipeline" in html
    assert "not an official CAMPA audit or certificate" in html
    # The raw pipeline code is never shown.
    assert "needs_field_verification" not in html
    # Every run id appears.
    assert _RUN in html


def test_consolidated_report_never_ranks(tmp_path: Path, monkeypatch) -> None:
    runs_root = tmp_path / "runs"
    sites_dir = tmp_path / "campa_sites"
    for site_id, run_id in (("SITE-A", _RUN), ("SITE-B", _RUN2)):
        write_fake_site(sites_dir, site_id)
        write_fake_run(runs_root, run_id, site_id)

    monkeypatch.setattr(
        "geocam_api.report_composer.consolidated.html_to_pdf", lambda *a, **k: (False, "test mode")
    )
    entries = []
    for site_id, run_id in (("SITE-A", _RUN), ("SITE-B", _RUN2)):
        entries.append(
            {
                "run_id": run_id,
                "workspace": str(runs_root / run_id / "workspace"),
                "site_record": json.loads(
                    (sites_dir / site_id / "site.json").read_text(encoding="utf-8")
                ),
                "readiness": {"grade": "A"},
            }
        )
    record = compose_consolidated(runs=entries, runs_root=runs_root, run_dir_for=lambda rid: runs_root / rid)
    assert record["type"] == "consolidated"
    html_path = runs_root / "_consolidated" / record["report_id"] / "geocam_consolidated.html"
    html = html_path.read_text(encoding="utf-8")
    assert "SITE-A" in html and "SITE-B" in html
    # No ranking language anywhere.
    assert "rank" not in html.lower()
    assert "best" not in html.lower()
    assert "worst" not in html.lower()
