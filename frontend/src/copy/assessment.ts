/**
 * Assessment language follows CAMPA_BLUEPRINT.md section 4.3.
 *
 * The wording deliberately separates the official administrative record from
 * satellite-derived evidence and never turns an observation into a legal
 * finding.
 */

export const ASSESSMENT_STATES = {
  positive: {
    key: 'positive',
    label: 'Positive evidence',
    wording:
      'Vegetation indicators increased or remained elevated across the available post-activity observations.',
  },
  review: {
    key: 'review',
    label: 'Review required',
    wording:
      'One or more areas show persistent decline or unexpected change relative to the selected baseline.',
  },
  insufficient: {
    key: 'insufficient',
    label: 'Insufficient evidence',
    wording:
      'Available observations, dates or data quality do not support a reliable assessment.',
  },
  noClearChange: {
    key: 'noClearChange',
    label: 'No clear change detected',
    wording:
      'The configured method did not identify qualifying change; this does not establish that no change occurred.',
  },
} as const

export type AssessmentStateKey = keyof typeof ASSESSMENT_STATES

export const READINESS_GRADES = {
  A: {
    label: 'Demonstration-ready',
    summary:
      'Official site record, usable polygon, reported activity date, useful pre-activity observations, at least two complete post-activity seasons and a supporting administrative record are present.',
  },
  B: {
    label: 'Limited evidence',
    summary:
      'The official record and polygon exist, but the date, progress documents or satellite coverage are incomplete. Treat the site as limited evidence rather than a definitive outcome.',
  },
  C: {
    label: 'Not demonstration-ready',
    summary:
      'The CAMPA identity, boundary, activity date or imagery is missing or ambiguous, so the site is not suitable for a flagship demonstration.',
  },
} as const

export const ASSESSMENT_DISCLAIMER =
  'This is a satellite-based monitoring assessment. It supports prioritisation for field verification and does not certify planting completion or determine legal status.'

export const SATELLITE_EVIDENCE_EMPTY = 'No runs yet'
