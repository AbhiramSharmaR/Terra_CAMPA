# GeoCAM — Verdict display mapping (APPROVED — 2026-12-09)

**Phase 3 · Part B3; finalised in Phase 4 · Part A2.** Approved with two
amendments (see §2a and §2b). The mapping is implemented in
`frontend/src/copy/verdictMapping.ts` and pinned to the two real verdict JSONs
(`frontend/src/test/fixtures/verdict-DEV-EXAMPLE.json`,
`verdict-DEV-EXAMPLE-LONG.json`).

Pipeline verdict codes must never appear as headline text. The blueprint's
assessment language (section 4.3) has exactly four states:

| Blueprint state | Blueprint sentence |
|-----------------|--------------------|
| **Positive evidence** | Vegetation indicators increased or remained elevated across the available post-activity observations. |
| **Review required** | One or more areas show persistent decline or unexpected change relative to the selected baseline. |
| **Insufficient evidence** | Available observations, dates or data quality do not support a reliable assessment. |
| **No clear change detected** | The configured method did not identify qualifying change; this does not establish that no change occurred. |

The sentences are already defined in `frontend/src/copy/assessment.ts`
(`ASSESSMENT_STATES`); the mapping module reuses them so there is one wording
source.

---

## 1. What the pipeline emits (read-only)

`src/audit/verdict.py` returns three codes (`state`):

- `on_track`
- `likely_non_compliant`
- `needs_field_verification`

plus a reason list, a headline, `confidence` / `confidence_label` and a
`decision_trace` of named gates. `confidence` is `null` with
`confidence_label: "not_applicable"` whenever the verdict was decided by an
evidence-sufficiency gate (G1) or by the default path (D1).

The `needs_field_verification` code is **overloaded**: it is returned both when
the data are insufficient *and* when the method found no qualifying change. The
mapping must therefore be **reason-aware**.

### Reason / gate vocabulary observed in source

Data/evidence-sufficiency (G1) gates and their failure reasons:

| Gate | Failure reason (verbatim) |
|------|---------------------------|
| `G1_pixel_statistics` | `plot too small for pixel statistics (pixel_statistics_supported=false)` |
| `G1_control_quality` | `control quality '<q>' is below minimum '<min>'` |
| `G1_baseline_reliability` | `baseline reliability is '<r>' (expected 'ok')` |
| `G1_has_post_seasons` | `no complete post-planting season` / `only N complete post-planting season(s); at least M are required` |
| `G1_geometry_repairs` | `boundary geometry was heavily repaired (...)` |
| `G1_area_discrepancy` | `reported-vs-computed area discrepancy X% exceeds threshold Y% (...)` |

Positive-evidence (P1) gates (failures occur on the D1 default path):

| Gate | Failure reason (verbatim) |
|------|---------------------------|
| `P1_min_post_seasons` | `fewer than M complete post-planting seasons (have N)` |
| `P1_latest_did` | `latest DiD X is below minimum Y` |
| `P1_ci_lower_positive` | `bootstrap CI lower bound X is not positive` |
| `P1_placebo_available` | `placebo is unavailable for the latest season; on_track requires it` / `robust placebo statistics are missing from the result for season Y` |
| `P1_above_placebo_q95` | `latest DiD X is not above placebo p95 Y` |
| `P1_recent_positive_share` | `recent positive_share X (a of b) is below Y` |
| `P1_no_rain_confounding` | `the latest complete season is flagged as rainfall-confounded` / `at least one season is flagged as rainfall-confounded` / `rainfall could not be assessed for the latest complete season; on_track requires a known rainfall status` / `rainfall could not be assessed for at least one complete post-planting season; on_track requires known rainfall status` |
| `P1_canopy_cover_gain` | `canopy gain is not verified yet` |
| `P1_no_loss_above_threshold` | `change area X ha exceeds threshold Y ha` |

Direct-loss (N1) evidence sets `likely_non_compliant` with the reason
`persistent vegetation loss or built-up encroachment above threshold`.

Default (D1): `mixed or insufficient evidence`.

---

## 2. Proposed mapping rules

Applied in order; the first match wins.

1. `on_track` → **Positive evidence**.
2. `likely_non_compliant` → **Review required** (direct loss/encroachment is a
   field-review priority, never a legal conclusion).
3. `needs_field_verification`:
   1. If `data_sufficiency.passed == false`, **or** any reason matches an
      evidence-sufficiency pattern → **Insufficient evidence**.
   2. Else if any reason matches a decline/disturbance pattern → **Review
      required**.
   3. Else if any reason matches a "no qualifying change" pattern → **No clear
      change detected**.
   4. Else → **Insufficient evidence** and log a warning.
4. Any unknown code → **Insufficient evidence** and log a warning (never a
   guess).

### Pattern groups

- **Insufficiency:** `complete post-planting season`, `no complete
  post-planting`, `pixel_statistics`/`pixel statistics`, `control quality`,
  `baseline reliability`, `heavily repaired`/`geometry repairs`, `placebo is
  unavailable`/`placebo statistics are missing`, `rainfall-confounded`/
  `rain-confounded`/`rain confounding`/`rainfall could not be assessed`,
  `canopy gain is not verified`, `area discrepancy`, `mixed or insufficient
  evidence`.
- **Review:** `persistent vegetation loss`, `built-up encroachment`/
  `built_up_like`, `vegetation loss`, `decline`, `disturbance`, `encroachment`,
  `change area ... exceeds threshold`.
- **No clear change:** `latest DiD ... below minimum`, `CI lower bound ... not
  positive`, `not above placebo`, `recent positive_share ... below`, `does not
  differ`, `no qualifying change`, `did not identify`.

### Worked examples from the real runs

| Pipeline code | Reason / headline | Mapped state | Why |
|---------------|-------------------|--------------|-----|
| `needs_field_verification` | `only 1 complete post-planting season(s); at least 2 are required` (DEV-EXAMPLE) | **Insufficient evidence** | Evidence-sufficiency failure, not a detected decline. |
| `needs_field_verification` | `latest DiD 0.0325 is not above placebo p95 0.0732` (DEV-EXAMPLE-LONG) | **No clear change detected** | The method found no effect distinguishable from placebo. |
| `likely_non_compliant` | `persistent vegetation loss or built-up encroachment above threshold` | **Review required** | Detected decline/disturbance. |
| `on_track` | — | **Positive evidence** | Greening trajectory cleared every gate. |

> Note: the pinned `verdict-DEV-EXAMPLE-LONG.json` fixture predates the
> `P1_canopy_cover_gain` failure. A freshly computed `canopy_closure` verdict
> now fails that gate (`canopy gain is not verified yet`) as well; because
> sufficiency rules are applied first, it maps to **Insufficient evidence**
> rather than **No clear change detected**.

---

## 2a. Amendment 1 — the field-verification line (approved)

Whenever the pipeline code is `needs_field_verification`, the assessment shows
a **separate line under the mapped state**:

> **Field verification recommended by the pipeline** — ⟨sanitised reason⟩

This line is **independent of the mapped state**. For example, DEV-EXAMPLE-LONG
shows **No clear change detected** *and* the field-verification line. The
direct-loss code (`likely_non_compliant`) also shows a line, with the stronger
wording:

> **Field review prioritised** — ⟨sanitised reason⟩

A positive (`on_track`) result shows no such line. The reason is the pipeline's
top-level `reasons` entry, sanitised by `sanitiseGateReason()`; when `reasons` is
empty the failed-gate reasons are used.

## 2b. Amendment 2 — structured matching (approved)

Decisions use the verdict JSON's **structured fields** wherever they exist:

| Structured signal | Rule |
|-------------------|------|
| `state == "on_track"` | **Positive evidence** |
| `state == "likely_non_compliant"` | **Review required** |
| any `G1_*` gate with `passed == false`, or `data_sufficiency.passed == false` | **Insufficient evidence** |
| `P1_placebo_available`, `P1_no_rain_confounding`, `P1_canopy_cover_gain` or `P1_min_post_seasons` failed | **Insufficient evidence** |
| `N1a_encroach_area`, `N1a_persists_to_end`, `N1b_flagged_decline` or `N1c_loss_other_plus_decline` passed, or `P1_no_loss_above_threshold` failed | **Review required** |
| `P1_latest_did`, `P1_ci_lower_positive`, `P1_above_placebo_q95` or `P1_recent_positive_share` failed | **No clear change detected** |

Rules are applied in the order shown for `needs_field_verification`
(sufficiency → decline → no-clear-change). Headline-text matching is used only
when no structured field exists, and then only with the anchored templates in
`verdictMapping.ts` (the verbatim G1/P1 reasons documented in §1). A structured
but inconclusive verdict maps conservatively to **Insufficient evidence** and
logs a warning.

## 3. Display rules

- The mapped blueprint label + sentence are the headline. The raw pipeline
  `state` and `headline` appear only in the **Technical details** drawer,
  labelled **"Pipeline output code"** and **"Pipeline headline"**.
- Gate reasons may appear in the visible gates list **after** the banned-word
  check. `sanitiseGateReason()` rewrites banned terms; the raw text is retained
  in the drawer.
- `confidence == null` / `confidence_label == "not_applicable"` displays as
  **"Confidence not applicable for this result"** plus the failed-gate reason.

## 4. Banned words

`BANNED_WORDS` covers the raw codes and the pipeline's own forbidden terms:
`non<->compliant`, `non<_>compliant`, `likely_non_compliant`,
`on_track`, `needs_field_verification`, `forest`, `saplings`, `survival`.
`scanBannedWords()` is used by the frontend tests; the copy source scan in
`frontend/src/test/copy.test.ts` also forbids `proof`, `certified`, `fraud`,
`official audit`, `success` and `failure` in `src/copy/`.

The blueprint sentence for the null state deliberately reads "this does not
establish that no change occurred" rather than the word "proof".

## 5. Approval

**APPROVED — 2026-12-09**, including amendments 1 (field-verification line) and
2 (structured matching). `frontend/src/copy/verdictMapping.ts` is the
authoritative implementation; its tests import the two real verdict JSONs as
fixtures so the DEV-EXAMPLE and DEV-EXAMPLE-LONG mappings cannot drift.
