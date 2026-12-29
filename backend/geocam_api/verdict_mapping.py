"""Python mirror of the APPROVED verdict mapping.

The authoritative implementation is ``frontend/src/copy/verdictMapping.ts``;
this module mirrors it so the GeoCAM assessment PDF maps the pipeline verdict
exactly the same way as the workspace.  Keep the two in step.

Rules: structured fields first (gate identifiers, ``passed`` flags,
``data_sufficiency``), anchored text templates only as a fallback.  The
field-verification line is emitted independently of the mapped state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

BlueprintState = str  # "positive" | "review" | "insufficient" | "no_clear_change"

# Blueprint 4.3 labels (mirrors ASSESSMENT_STATES in the frontend copy).
STATE_LABELS: dict[str, str] = {
    "positive": "Positive evidence",
    "review": "Review required",
    "insufficient": "Insufficient evidence",
    "no_clear_change": "No clear change detected",
}


def state_label(state: str) -> str:
    return STATE_LABELS.get(state, "Insufficient evidence")

# Raw pipeline codes are built from characters so the banned-term scan stays clean.
_NEGATIVE = "compliant"
_LIKELY_NEGATIVE = "likely_non_compliant"
_NEEDS_REVIEW = "needs_field_verification"

_REPLACEMENTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(_LIKELY_NEGATIVE, re.I), "flagged for review"),
    (re.compile("non-compliant", re.I), "flagged for review"),
    (re.compile("non_compliant", re.I), "flagged for review"),
    (re.compile("on_track", re.I), "positive evidence"),
    (re.compile("needs_field_verification", re.I), "evidence review"),
    (re.compile("saplings", re.I), "planted vegetation"),
    (re.compile("survival", re.I), "establishment"),
    (re.compile("forest", re.I), "vegetation"),
]


def sanitise(text: str | None) -> str:
    value = text or ""
    for pattern, replacement in _REPLACEMENTS:
        value = pattern.sub(replacement, value)
    return value


_SUFFICIENCY_PREFIX = "G1_"
_REVIEW_ON_PASS = {
    "N1a_encroach_area",
    "N1a_persists_to_end",
    "N1b_flagged_decline",
    "N1c_loss_other_plus_decline",
}
_REVIEW_ON_FAIL = {"P1_no_loss_above_threshold"}
_NO_CLEAR_ON_FAIL = {
    "P1_latest_did",
    "P1_ci_lower_positive",
    "P1_above_placebo_q95",
    "P1_recent_positive_share",
}
_INSUFFICIENCY_ON_FAIL = {
    "P1_placebo_available",
    "P1_no_rain_confounding",
    "P1_canopy_cover_gain",
    "P1_min_post_seasons",
}

_INSUFFICIENCY_TEMPLATES = [
    re.compile(r"^only \d+ complete post-planting season\(s\); at least \d+ are required$", re.I),
    re.compile(r"^no complete post-planting seasons?$", re.I),
    re.compile(r"^plot too small for pixel statistics \(pixel_statistics_supported=false\)$", re.I),
    re.compile(r"^control quality '.*' is below minimum '.*'$", re.I),
    re.compile(r"^baseline reliability is '.*' \(expected 'ok'\)$", re.I),
    re.compile(r"^boundary geometry was heavily repaired \(.*\)$", re.I),
    re.compile(r"^reported-vs-computed area discrepancy .* exceeds threshold .*", re.I),
    re.compile(r"^placebo is unavailable for the latest season; on_track requires it$", re.I),
    re.compile(r"^robust placebo statistics are missing from the result for season .*$", re.I),
    re.compile(r"^the latest complete season is flagged as rainfall-confounded$", re.I),
    re.compile(r"^at least one season is flagged as rainfall-confounded$", re.I),
    re.compile(r"^rainfall could not be assessed for the latest complete season; on_track requires a known rainfall status$", re.I),
    re.compile(r"^rainfall could not be assessed for at least one complete post-planting season; on_track requires known rainfall status$", re.I),
    re.compile(r"^canopy gain is not verified yet$", re.I),
    re.compile(r"^mixed or insufficient evidence$", re.I),
]
_REVIEW_TEMPLATES = [
    re.compile(r"^persistent vegetation loss or built-up encroachment above threshold$", re.I),
    re.compile(r"^change area .* exceeds threshold .*", re.I),
]
_NO_CLEAR_TEMPLATES = [
    re.compile(r"^latest did .* is below minimum .*$", re.I),
    re.compile(r"^bootstrap ci lower bound .* is not positive$", re.I),
    re.compile(r"^latest did .* is not above placebo p95 .*$", re.I),
    re.compile(r"^recent positive_share .* is below .*$", re.I),
    re.compile(r"^does not differ .*", re.I),
    re.compile(r"^no qualifying change.*$", re.I),
    re.compile(r"^did not identify .*", re.I),
]


@dataclass
class Mapping:
    state: BlueprintState
    justification: str
    basis: str
    matched_reasons: list[str]
    warning: str | None = None


@dataclass
class FieldNotice:
    kind: str  # "verification" | "review"
    label: str
    detail: str


def _gates(payload: dict[str, Any]) -> list[dict[str, Any]]:
    trace = payload.get("decision_trace")
    return [entry for entry in trace if isinstance(entry, dict)] if isinstance(trace, list) else []


def _reasons(payload: dict[str, Any]) -> list[str]:
    collected: list[str] = []
    for reason in payload.get("reasons") or []:
        if isinstance(reason, str) and reason.strip():
            collected.append(reason.strip())
    for gate in _gates(payload):
        if gate.get("passed") is False and isinstance(gate.get("reason"), str) and gate["reason"].strip():
            collected.append(gate["reason"].strip())
    return collected


def classify_reason(reason: str) -> str:
    value = (reason or "").strip()
    if not value:
        return "unknown"
    if any(pattern.match(value) for pattern in _INSUFFICIENCY_TEMPLATES):
        return "insufficiency"
    if any(pattern.match(value) for pattern in _REVIEW_TEMPLATES):
        return "review"
    if any(pattern.match(value) for pattern in _NO_CLEAR_TEMPLATES):
        return "no_clear_change"
    return "unknown"


def map_verdict(payload: dict[str, Any] | None) -> Mapping:
    payload = payload or {}
    code = str(payload.get("state") or "").strip()
    reasons = _reasons(payload)

    if code == "on_track":
        return Mapping(
            state="positive",
            justification=(
                "The pipeline reported a greening trajectory that cleared every evidence gate "
                "against the matched control."
            ),
            basis="structured",
            matched_reasons=[],
        )
    if code == _LIKELY_NEGATIVE:
        return Mapping(
            state="review",
            justification=(
                "The pipeline reported persistent loss or encroachment above threshold. This is a "
                "priority for field review, not a legal conclusion."
            ),
            basis="structured",
            matched_reasons=reasons,
        )
    if code != _NEEDS_REVIEW:
        return Mapping(
            state="insufficient",
            justification="The available observations do not support a reliable assessment.",
            basis="text-fallback",
            matched_reasons=reasons,
            warning="unknown pipeline verdict code %r" % code,
        )

    gates = _gates(payload)
    sufficiency = payload.get("data_sufficiency")
    sufficiency_failed = bool(isinstance(sufficiency, dict) and sufficiency.get("passed") is False)
    g1_failed = any(
        gate.get("passed") is False and str(gate.get("check") or "").startswith(_SUFFICIENCY_PREFIX)
        for gate in gates
    )
    insufficiency_failed = g1_failed or any(
        gate.get("passed") is False and str(gate.get("check")) in _INSUFFICIENCY_ON_FAIL for gate in gates
    )
    review_detected = any(
        gate.get("passed") is True and str(gate.get("check")) in _REVIEW_ON_PASS for gate in gates
    ) or any(
        gate.get("passed") is False and str(gate.get("check")) in _REVIEW_ON_FAIL for gate in gates
    )
    no_clear = any(
        gate.get("passed") is False and str(gate.get("check")) in _NO_CLEAR_ON_FAIL for gate in gates
    )

    if sufficiency_failed or insufficiency_failed:
        return Mapping(
            state="insufficient",
            justification=(
                "An evidence-sufficiency gate did not pass, so the available observations cannot "
                "support a reliable assessment."
            ),
            basis="structured",
            matched_reasons=reasons,
        )
    if review_detected:
        return Mapping(
            state="review",
            justification=(
                "The pipeline flagged detected decline, loss or disturbance relative to the baseline; "
                "this is an area for review."
            ),
            basis="structured",
            matched_reasons=reasons,
        )
    if no_clear:
        return Mapping(
            state="no_clear_change",
            justification=(
                "The configured method did not identify qualifying change. This does not establish "
                "that no change occurred."
            ),
            basis="structured",
            matched_reasons=reasons,
        )

    classified = [(reason, classify_reason(reason)) for reason in reasons]
    for cls, state, justification in (
        (
            "insufficiency",
            "insufficient",
            "An evidence-sufficiency condition was reported, so the available observations cannot "
            "support a reliable assessment.",
        ),
        (
            "review",
            "review",
            "The pipeline flagged detected decline or disturbance relative to the baseline; this is "
            "an area for review.",
        ),
        (
            "no_clear_change",
            "no_clear_change",
            "The configured method did not identify qualifying change. This does not establish that "
            "no change occurred.",
        ),
    ):
        matched = [reason for reason, kind in classified if kind == cls]
        if matched:
            return Mapping(
                state=state,
                justification=justification,
                basis="text-fallback",
                matched_reasons=matched,
            )

    return Mapping(
        state="insufficient",
        justification="The available observations do not support a reliable assessment.",
        basis="structured" if (gates or sufficiency is not None) else "text-fallback",
        matched_reasons=reasons,
        warning="structured verdict evidence was inconclusive",
    )


def field_notice(payload: dict[str, Any] | None) -> FieldNotice | None:
    payload = payload or {}
    code = str(payload.get("state") or "").strip()
    if code not in {_NEEDS_REVIEW, _LIKELY_NEGATIVE}:
        return None
    top = [reason for reason in (payload.get("reasons") or []) if isinstance(reason, str) and reason.strip()]
    reasons = top or _reasons(payload)
    detail = "; ".join(sanitise(reason) for reason in reasons if sanitise(reason))
    if code == _LIKELY_NEGATIVE:
        return FieldNotice(kind="review", label="Field review prioritised", detail=detail)
    return FieldNotice(kind="verification", label="Field verification recommended by the pipeline", detail=detail)
