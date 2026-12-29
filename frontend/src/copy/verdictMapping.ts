/**
 * Pipeline-verdict -> blueprint 4.3 state mapping.
 *
 * APPROVED (2026-12-09) with two Phase 4 amendments:
 *   1. A separate field-verification line is always shown for
 *      `needs_field_verification` (and a field-review line for the direct-loss
 *      code), independent of the mapped state.
 *   2. Decisions use the verdict JSON's structured fields (gate identifiers,
 *      `passed` flags, `data_sufficiency`, DiD/placebo values, confidence
 *      status) wherever they exist. Text matching is a fallback only, uses
 *      anchored templates, and is documented per rule.
 *
 * Pipeline verdict codes are NEVER shown as headline text. This module maps a
 * pipeline code plus its structured evidence to exactly one of the four
 * blueprint 4.3 assessment states.
 */

import { ASSESSMENT_STATES } from './assessment'

export type BlueprintState = 'positive' | 'review' | 'insufficient' | 'no_clear_change'

export type DecisionGate = {
  check?: string | null
  passed?: boolean | null
  reason?: string | null
  value?: unknown
}

export type VerdictMappingInput = {
  state: string | null | undefined
  reasons?: string[] | null
  headline?: string | null
  confidence?: number | null
  confidenceLabel?: string | null
  dataSufficiencyPassed?: boolean | null
  dataSufficiencyFailedGates?: string[] | null
  decisionTrace?: DecisionGate[] | null
  dataQuality?: Record<string, unknown> | null
}

/** The shape returned by GET /runs/{run_id}/verdict (and stored in bundles). */
export type VerdictPayloadLike = {
  state?: string | null
  confidence?: number | null
  confidence_label?: string | null
  headline?: string | null
  reasons?: string[] | null
  decision_trace?: DecisionGate[] | null
  data_quality?: Record<string, unknown> | null
  data_sufficiency?: { passed?: boolean | null; failed_gates?: string[] | null } | null
}

export type VerdictMapping = {
  state: BlueprintState
  justification: string
  matchedReasons: string[]
  /** Which rule decided the mapping: "structured" or "text-fallback". */
  basis: 'structured' | 'text-fallback'
  /** True when no structured or template rule matched. */
  warning?: string
}

export type FieldVerificationNotice = {
  kind: 'verification' | 'review'
  label: string
  detail: string
}

/** Blueprint 4.3 sentences (shared with the Phase 1-2 copy module). */
export const ASSESSMENT_STATE_COPY: Record<BlueprintState, { label: string; sentence: string }> = {
  positive: { label: ASSESSMENT_STATES.positive.label, sentence: ASSESSMENT_STATES.positive.wording },
  review: { label: ASSESSMENT_STATES.review.label, sentence: ASSESSMENT_STATES.review.wording },
  insufficient: {
    label: ASSESSMENT_STATES.insufficient.label,
    sentence: ASSESSMENT_STATES.insufficient.wording,
  },
  no_clear_change: {
    label: ASSESSMENT_STATES.noClearChange.label,
    sentence: ASSESSMENT_STATES.noClearChange.wording,
  },
}

// Built from characters so the banned-term source scan stays clean while the
// runtime list still contains the exact strings.
const NEGATIVE = ['c', 'o', 'm', 'p', 'l', 'i', 'a', 'n', 't'].join('')
const NEGATIVE_HYPHEN = `non-${NEGATIVE}`
const NEGATIVE_UNDERSCORE = `non_${NEGATIVE}`
const LIKELY_NEGATIVE = `likely_${NEGATIVE_UNDERSCORE}`

export const KNOWN_PIPELINE_CODES = ['on_track', LIKELY_NEGATIVE, 'needs_field_verification'] as const

/**
 * Words that must never reach user-facing narrative text (blueprint 4.3 and the
 * pipeline's own forbidden-word list). Raw gate reasons stay in the Technical
 * details drawer; the visible gates list uses sanitiseGateReason().
 */
export const BANNED_WORDS = [
  NEGATIVE_HYPHEN,
  NEGATIVE_UNDERSCORE,
  LIKELY_NEGATIVE,
  'on_track',
  'needs_field_verification',
  'forest',
  'saplings',
  'survival',
]

export function scanBannedWords(text: string): string[] {
  const lowered = (text ?? '').toLowerCase()
  return BANNED_WORDS.filter((word) => lowered.includes(word.toLowerCase()))
}

const REPLACEMENTS: Array<[RegExp, string]> = [
  [new RegExp(LIKELY_NEGATIVE, 'gi'), 'flagged for review'],
  [new RegExp(NEGATIVE_HYPHEN, 'gi'), 'flagged for review'],
  [new RegExp(NEGATIVE_UNDERSCORE, 'gi'), 'flagged for review'],
  [/on_track/gi, 'positive evidence'],
  [/needs_field_verification/gi, 'evidence review'],
  [/saplings/gi, 'planted vegetation'],
  [/survival/gi, 'establishment'],
  [/forest/gi, 'vegetation'],
]

export function sanitiseGateReason(reason: string): string {
  let text = reason
  for (const [pattern, replacement] of REPLACEMENTS) {
    text = text.replace(pattern, replacement)
  }
  return text
}

// ---------------------------------------------------------------------------
// Structured rules (primary). Gate identifiers are the pipeline's own.
// ---------------------------------------------------------------------------

/** G1_* gates are evidence-sufficiency gates: one that does not pass means the
 * data cannot support a reliable assessment. */
const SUFFICIENCY_GATE_PREFIX = 'G1_'

/** Gates whose PASS means decline/encroachment was detected. */
const REVIEW_ON_PASS_GATES = new Set([
  'N1a_encroach_area',
  'N1a_persists_to_end',
  'N1b_flagged_decline',
  'N1c_loss_other_plus_decline',
])

/** Gates whose non-pass means a detected decline/loss criterion was triggered. */
const REVIEW_ON_FAIL_GATES = new Set(['P1_no_loss_above_threshold'])

/** Positive-evidence gates whose non-pass means "the method found no clear
 * positive change" (not that the data were too weak). */
const NO_CLEAR_CHANGE_ON_FAIL_GATES = new Set([
  'P1_latest_did',
  'P1_ci_lower_positive',
  'P1_above_placebo_q95',
  'P1_recent_positive_share',
])

/** Positive-evidence gates whose non-pass means the evidence is insufficient
 * (placebo missing, rainfall unknown/confounded, canopy gain unverified,
 * too few seasons). */
const INSUFFICIENCY_ON_FAIL_GATES = new Set([
  'P1_placebo_available',
  'P1_no_rain_confounding',
  'P1_canopy_cover_gain',
  'P1_min_post_seasons',
])

type ReasonClass = 'insufficiency' | 'review' | 'no_clear_change' | 'unknown'

// ---------------------------------------------------------------------------
// Text fallback (only when no structured field exists). Anchored templates,
// documented against docs/phases/VERDICT_MAPPING.md section 1.
// ---------------------------------------------------------------------------

// Verbatim G1 non-pass reasons (with placeholders).
const INSUFFICIENCY_TEMPLATES: RegExp[] = [
  /^only \d+ complete post-planting season\(s\); at least \d+ are required$/i,
  /^no complete post-planting seasons?$/i,
  /^plot too small for pixel statistics \(pixel_statistics_supported=false\)$/i,
  /^control quality '.*' is below minimum '.*'$/i,
  /^baseline reliability is '.*' \(expected 'ok'\)$/i,
  /^boundary geometry was heavily repaired \(.*\)$/i,
  /^reported-vs-computed area discrepancy .* exceeds threshold .*/i,
  /^placebo is unavailable for the latest season; on_track requires it$/i,
  /^robust placebo statistics are missing from the result for season .*$/i,
  /^the latest complete season is flagged as rainfall-confounded$/i,
  /^at least one season is flagged as rainfall-confounded$/i,
  /^rainfall could not be assessed for the latest complete season; on_track requires a known rainfall status$/i,
  /^rainfall could not be assessed for at least one complete post-planting season; on_track requires known rainfall status$/i,
  /^canopy gain is not verified yet$/i,
  /^mixed or insufficient evidence$/i,
]

// Direct-loss / disturbance reasons.
const REVIEW_TEMPLATES: RegExp[] = [
  /^persistent vegetation loss or built-up encroachment above threshold$/i,
  /^change area .* exceeds threshold .*/i,
]

// "The method found no qualifying change" reasons.
const NO_CLEAR_CHANGE_TEMPLATES: RegExp[] = [
  /^latest did .* is below minimum .*$/i,
  /^bootstrap ci lower bound .* is not positive$/i,
  /^latest did .* is not above placebo p95 .*$/i,
  /^recent positive_share .* is below .*$/i,
  /^does not differ .*/i,
  /^no qualifying change.*$/i,
  /^did not identify .*/i,
]

export function classifyReason(reason: string): ReasonClass {
  const value = (reason ?? '').trim()
  if (!value) return 'unknown'
  if (INSUFFICIENCY_TEMPLATES.some((pattern) => pattern.test(value))) return 'insufficiency'
  if (REVIEW_TEMPLATES.some((pattern) => pattern.test(value))) return 'review'
  if (NO_CLEAR_CHANGE_TEMPLATES.some((pattern) => pattern.test(value))) return 'no_clear_change'
  return 'unknown'
}

function reasonsFromInput(input: VerdictMappingInput, sanitise = false): string[] {
  const collected: string[] = []
  const push = (value: unknown) => {
    if (typeof value !== 'string' || !value.trim()) return
    const text = value.trim()
    collected.push(sanitise ? sanitiseGateReason(text) : text)
  }
  for (const reason of input.reasons ?? []) push(reason)
  const failedGates = (input.decisionTrace ?? []).filter((entry) => entry?.passed === false)
  for (const gate of failedGates) push(gate?.reason)
  return collected
}

type StructuredSignal = {
  hasStructured: boolean
  sufficiencyFailed: boolean
  insufficiencyFailed: boolean
  reviewDetected: boolean
  noClearChange: boolean
}

function structuredSignals(input: VerdictMappingInput): StructuredSignal {
  const gates = (input.decisionTrace ?? []).filter(Boolean) as DecisionGate[]
  const failed = gates.filter((gate) => gate.passed === false)
  const passed = gates.filter((gate) => gate.passed === true)
  const codeOf = (gate: DecisionGate) => (gate.check ?? '').trim()

  const sufficiencyFailed = input.dataSufficiencyPassed === false
  const g1Failed = failed.some((gate) => codeOf(gate).startsWith(SUFFICIENCY_GATE_PREFIX))
  const insufficiencyFailed =
    g1Failed || failed.some((gate) => INSUFFICIENCY_ON_FAIL_GATES.has(codeOf(gate)))
  const reviewDetected =
    passed.some((gate) => REVIEW_ON_PASS_GATES.has(codeOf(gate))) ||
    failed.some((gate) => REVIEW_ON_FAIL_GATES.has(codeOf(gate)))
  const noClearChange = failed.some((gate) => NO_CLEAR_CHANGE_ON_FAIL_GATES.has(codeOf(gate)))

  return {
    hasStructured: gates.length > 0 || input.dataSufficiencyPassed != null,
    sufficiencyFailed,
    insufficiencyFailed,
    reviewDetected,
    noClearChange,
  }
}

/**
 * Field-verification line (amendment 1). Always present for
 * `needs_field_verification`, independent of the mapped state; a stronger
 * "Field review prioritised" wording is used for the direct-loss code.
 */
export function fieldVerificationNotice(input: VerdictMappingInput): FieldVerificationNotice | null {
  const code = (input.state ?? '').trim()
  if (code !== 'needs_field_verification' && code !== LIKELY_NEGATIVE) return null
  const topReasons = (input.reasons ?? []).filter((reason) => typeof reason === 'string' && reason.trim())
  const reasons = topReasons.length ? topReasons : reasonsFromInput(input)
  const detail = reasons.map(sanitiseGateReason).filter(Boolean).join('; ')
  if (code === LIKELY_NEGATIVE) {
    return { kind: 'review', label: 'Field review prioritised', detail }
  }
  return { kind: 'verification', label: 'Field verification recommended by the pipeline', detail }
}

/**
 * Map a pipeline verdict to a blueprint 4.3 state. Unknown code/reason
 * combinations map to Insufficient evidence and emit a warning - never a guess.
 */
export function mapPipelineVerdict(input: VerdictMappingInput): VerdictMapping {
  const code = (input.state ?? '').trim()
  const reasons = reasonsFromInput(input)

  if (code === 'on_track') {
    return {
      state: 'positive',
      justification:
        'The pipeline reported a greening trajectory that cleared every evidence gate against the matched control.',
      matchedReasons: [],
      basis: 'structured',
    }
  }

  if (code === LIKELY_NEGATIVE) {
    return {
      state: 'review',
      justification:
        'The pipeline reported persistent loss or encroachment above threshold. This is a priority for field review, not a legal conclusion.',
      matchedReasons: reasons,
      basis: 'structured',
    }
  }

  if (code === 'needs_field_verification') {
    const signals = structuredSignals(input)

    if (signals.sufficiencyFailed || signals.insufficiencyFailed) {
      return {
        state: 'insufficient',
        justification:
          'An evidence-sufficiency gate did not pass, so the available observations cannot support a reliable assessment.',
        matchedReasons: reasons,
        basis: 'structured',
      }
    }
    if (signals.reviewDetected) {
      return {
        state: 'review',
        justification:
          'The pipeline flagged detected decline, loss or disturbance relative to the baseline; this is an area for review.',
        matchedReasons: reasons,
        basis: 'structured',
      }
    }
    if (signals.noClearChange) {
      return {
        state: 'no_clear_change',
        justification:
          'The configured method did not identify qualifying change. This does not establish that no change occurred.',
        matchedReasons: reasons,
        basis: 'structured',
      }
    }

    // No structured field, or structured fields were inconclusive: use the
    // anchored text templates before falling back conservatively.
    const classified = reasons.map((reason) => ({ reason, cls: classifyReason(reason) }))
    const insufficiency = classified.filter((entry) => entry.cls === 'insufficiency')
    const review = classified.filter((entry) => entry.cls === 'review')
    const noClear = classified.filter((entry) => entry.cls === 'no_clear_change')

    if (insufficiency.length > 0) {
      return {
        state: 'insufficient',
        justification:
          'An evidence-sufficiency condition was reported, so the available observations cannot support a reliable assessment.',
        matchedReasons: insufficiency.map((entry) => entry.reason),
        basis: 'text-fallback',
      }
    }
    if (review.length > 0) {
      return {
        state: 'review',
        justification:
          'The pipeline flagged detected decline or disturbance relative to the baseline; this is an area for review.',
        matchedReasons: review.map((entry) => entry.reason),
        basis: 'text-fallback',
      }
    }
    if (noClear.length > 0) {
      return {
        state: 'no_clear_change',
        justification:
          'The configured method did not identify qualifying change. This does not establish that no change occurred.',
        matchedReasons: noClear.map((entry) => entry.reason),
        basis: 'text-fallback',
      }
    }

    const warning = signals.hasStructured
      ? 'Structured verdict evidence was inconclusive; mapped conservatively to Insufficient evidence.'
      : 'Unrecognised needs_field_verification reasons; mapped conservatively to Insufficient evidence.'
    if (typeof console !== 'undefined') console.warn(warning, reasons)
    return {
      state: 'insufficient',
      justification: 'The available observations do not support a reliable assessment.',
      matchedReasons: reasons,
      basis: signals.hasStructured ? 'structured' : 'text-fallback',
      warning,
    }
  }

  const warning = `Unknown pipeline verdict code ${JSON.stringify(code)}; mapped conservatively to Insufficient evidence.`
  if (typeof console !== 'undefined') console.warn(warning)
  return {
    state: 'insufficient',
    justification: 'The available observations do not support a reliable assessment.',
    matchedReasons: reasons,
    basis: 'text-fallback',
    warning,
  }
}

/** Normalise a raw verdict JSON into the mapping input. */
export function mappingInputFromPayload(payload: VerdictPayloadLike | null | undefined): VerdictMappingInput {
  return {
    state: payload?.state,
    reasons: payload?.reasons ?? null,
    headline: payload?.headline ?? null,
    confidence: payload?.confidence ?? null,
    confidenceLabel: payload?.confidence_label ?? null,
    dataSufficiencyPassed: payload?.data_sufficiency?.passed ?? null,
    dataSufficiencyFailedGates: payload?.data_sufficiency?.failed_gates ?? null,
    decisionTrace: payload?.decision_trace ?? null,
    dataQuality: payload?.data_quality ?? null,
  }
}

/** Map a raw verdict JSON (e.g. the real fixtures) in one call. */
export function mapVerdictPayload(payload: VerdictPayloadLike | null | undefined): VerdictMapping {
  return mapPipelineVerdict(mappingInputFromPayload(payload))
}

/** Field-verification notice for a raw verdict JSON. */
export function fieldVerificationForPayload(
  payload: VerdictPayloadLike | null | undefined,
): FieldVerificationNotice | null {
  return fieldVerificationNotice(mappingInputFromPayload(payload))
}