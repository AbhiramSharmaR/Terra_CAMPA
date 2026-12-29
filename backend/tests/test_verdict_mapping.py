"""Phase 4 backend verdict-mapping tests (pinned to the real verdict JSONs)."""

from __future__ import annotations

import json
from pathlib import Path

from geocam_api import verdict_mapping

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "verdicts"


def _load(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def test_dev_example_maps_to_insufficient_evidence() -> None:
    payload = _load("verdict-DEV-EXAMPLE.json")
    mapping = verdict_mapping.map_verdict(payload)
    assert mapping.state == "insufficient"
    assert mapping.basis == "structured"


def test_dev_example_long_maps_to_no_clear_change() -> None:
    payload = _load("verdict-DEV-EXAMPLE-LONG.json")
    mapping = verdict_mapping.map_verdict(payload)
    assert mapping.state == "no_clear_change"
    assert mapping.basis == "structured"


def test_field_verification_line_is_independent_of_mapped_state() -> None:
    payload = _load("verdict-DEV-EXAMPLE-LONG.json")
    notice = verdict_mapping.field_notice(payload)
    assert notice is not None
    assert notice.kind == "verification"
    assert notice.label == "Field verification recommended by the pipeline"
    assert "placebo" in notice.detail

    example = verdict_mapping.field_notice(_load("verdict-DEV-EXAMPLE.json"))
    assert example is not None
    assert "complete post-planting season" in example.detail


def test_direct_loss_uses_field_review_wording() -> None:
    notice = verdict_mapping.field_notice(
        {"state": "likely_non_compliant", "reasons": ["persistent vegetation loss or built-up encroachment above threshold"]}
    )
    assert notice is not None
    assert notice.kind == "review"
    assert notice.label == "Field review prioritised"


def test_positive_result_has_no_field_line() -> None:
    assert verdict_mapping.field_notice({"state": "on_track"}) is None


def test_state_labels_match_blueprint() -> None:
    assert verdict_mapping.state_label("insufficient") == "Insufficient evidence"
    assert verdict_mapping.state_label("no_clear_change") == "No clear change detected"
    assert verdict_mapping.state_label("positive") == "Positive evidence"
    assert verdict_mapping.state_label("review") == "Review required"


def test_missing_rainfall_reason_maps_to_insufficient() -> None:
    payload = {
        "state": "needs_field_verification",
        "reasons": [
            "rainfall could not be assessed for the latest complete season; "
            "on_track requires a known rainfall status"
        ],
    }
    mapping = verdict_mapping.map_verdict(payload)
    assert mapping.state == "insufficient"
    assert mapping.basis == "text-fallback"
    assert (
        verdict_mapping.classify_reason(
            "rainfall could not be assessed for at least one complete "
            "post-planting season; on_track requires known rainfall status"
        )
        == "insufficiency"
    )


def test_unverified_canopy_gain_maps_to_insufficient() -> None:
    payload = {
        "state": "needs_field_verification",
        "reasons": ["canopy gain is not verified yet"],
        "decision_trace": [
            {
                "check": "P1_canopy_cover_gain",
                "passed": False,
                "reason": "canopy gain is not verified yet",
            }
        ],
    }
    mapping = verdict_mapping.map_verdict(payload)
    assert mapping.state == "insufficient"
    assert mapping.basis == "structured"
    assert verdict_mapping.classify_reason("canopy gain is not verified yet") == "insufficiency"
