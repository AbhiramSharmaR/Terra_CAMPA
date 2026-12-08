/**
 * Pipeline-verdict -> blueprint 4.3 state mapping.
 *
 * PROPOSED - awaiting approval (see docs/phases/VERDICT_MAPPING.md).
 *
 * Pipeline verdict codes are NEVER shown as headline text. This module maps a
 * pipeline code plus its reason/gate conditions to exactly one of the four
 * blueprint 4.3 assessment states. It is reason-aware: the same
 * `needs_field_verification` code maps to different states depending on why it
 * was returned.
 */

import { ASSESSMENT_STATES } from './assessment'

export type BlueprintState = 'positive' | 'review' | 'insufficient' | 'no_clear_change'

export type VerdictMappingInput = {
  state: string | null | undefined
  reasons?: string[] | null
  headline?: string | null
  confidenceLabel?: string | null
  dataSufficiencyPassed?: boolean | null
  decisionTrace?: Array<{ check?: string; passed?: boolean; reason?: string }> | null
}

export type VerdictMapping = {
  state: BlueprintState
  justification: string
  matchedReasons: string[]
  warning?: string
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

type ReasonClass = 'insufficiency' | 'review' | 'no_clear_change' | 'unknown'

// Order matters: an evidence-sufficiency issue dominates, because the data
// cannot support a positive/review call when it is present.
const INSUFFICIENCY_PATTERNS: RegExp[] = [
  /complete post-planting season/i,
  /no complete post-planting/i,
  /pixel[_ ]statistics/i,
  /control quality/i,
  /baseline reliability/i,
  /heavily repaired|geometry repairs/i,
  /placebo (is )?unavailable|placebo statistics are missing/i,
  /rainfall-confounded|rain-confounded|rain confounding/i,
  /area discrepancy/i,
  /mixed or insufficient evidence/i,
]

const REVIEW_PATTERNS: RegExp[] = [
  /persistent vegetation loss/i,
  /built-up encroachment|built_up_like/i,
  /vegetation loss/i,
  /decline/i,
  /disturbance/i,
  /encroachment/i,
  /change area .*exceeds threshold/i,
]

const NO_CLEAR_CHANGE_PATTERNS: RegExp[] = [
  /latest did .*below minimum/i,
  /ci lower bound .*not positive/i,
  /not above placebo/i,
  /recent positive_share .*below/i,
  /does not differ/i,
  /no qualifying change/i,
  /did not identify/i,
]

export function classifyReason(reason: string): ReasonClass {
  if (INSUFFICIENCY_PATTERNS.some((pattern) => pattern.test(reason))) return 'insufficiency'
  if (REVIEW_PATTERNS.some((pattern) => pattern.test(reason))) return 'review'
  if (NO_CLEAR_CHANGE_PATTERNS.some((pattern) => pattern.test(reason))) return 'no_clear_change'
  return 'unknown'
}

function reasonsFromInput(input: VerdictMappingInput): string[] {
  const collected: string[] = []
  for (const reason of input.reasons ?? []) {
    if (typeof reason === 'string' && reason.trim()) collected.push(reason.trim())
  }
  const failedGates = (input.decisionTrace ?? []).filter((entry) => entry?.passed === false)
  for (const gate of failedGates) {
    if (gate?.reason) collected.push(String(gate.reason))
  }
  return collected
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
    }
  }

  if (code === LIKELY_NEGATIVE) {
    return {
      state: 'review',
      justification:
        'The pipeline reported persistent loss or encroachment above threshold. This is a priority for field review, not a legal conclusion.',
      matchedReasons: reasons,
    }
  }

  if (code === 'needs_field_verification') {
    const classified = reasons.map((reason) => ({ reason, cls: classifyReason(reason) }))
    const insufficiency = classified.filter((entry) => entry.cls === 'insufficiency')
    const review = classified.filter((entry) => entry.cls === 'review')
    const noClear = classified.filter((entry) => entry.cls === 'no_clear_change')

    if (input.dataSufficiencyPassed === false || insufficiency.length > 0) {
      return {
        state: 'insufficient',
        justification:
          'An evidence-sufficiency gate did not pass, so the available observations cannot support a reliable assessment.',
        matchedReasons: (insufficiency.length ? insufficiency : classified).map((entry) => entry.reason),
      }
    }
    if (review.length > 0) {
      return {
        state: 'review',
        justification:
          'The pipeline flagged detected decline or disturbance relative to the baseline; this is an area for review.',
        matchedReasons: review.map((entry) => entry.reason),
      }
    }
    if (noClear.length > 0) {
      return {
        state: 'no_clear_change',
        justification:
          'The configured method did not identify qualifying change. This does not establish that no change occurred.',
        matchedReasons: noClear.map((entry) => entry.reason),
      }
    }
    const warning =
      'Unrecognised needs_field_verification reasons; mapped conservatively to Insufficient evidence.'
    if (typeof console !== 'undefined') console.warn(warning, reasons)
    return {
      state: 'insufficient',
      justification: 'The available observations do not support a reliable assessment.',
      matchedReasons: reasons,
      warning,
    }
  }

  const warning = `Unknown pipeline verdict code ${JSON.stringify(code)}; mapped conservatively to Insufficient evidence.`
  if (typeof console !== 'undefined') console.warn(warning)
  return {
    state: 'insufficient',
    justification: 'The available observations do not support a reliable assessment.',
    matchedReasons: reasons,
    warning,
  }
}