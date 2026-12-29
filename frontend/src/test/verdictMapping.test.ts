import { describe, expect, it, vi } from 'vitest'

import {
  BANNED_WORDS,
  classifyReason,
  fieldVerificationForPayload,
  mapPipelineVerdict,
  mapVerdictPayload,
  sanitiseGateReason,
  scanBannedWords,
} from '@/copy/verdictMapping'
import devExample from './fixtures/verdict-DEV-EXAMPLE.json'
import devExampleLong from './fixtures/verdict-DEV-EXAMPLE-LONG.json'

describe('verdict mapping on the real verdict fixtures (structured)', () => {
  it('maps DEV-EXAMPLE to Insufficient evidence from its sufficiency gate', () => {
    const mapping = mapVerdictPayload(devExample)
    expect(mapping.state).toBe('insufficient')
    expect(mapping.basis).toBe('structured')
  })

  it('maps DEV-EXAMPLE-LONG to No clear change detected from the placebo gate', () => {
    const mapping = mapVerdictPayload(devExampleLong)
    expect(mapping.state).toBe('no_clear_change')
    expect(mapping.basis).toBe('structured')
  })

  it('adds the field-verification line independently of the mapped state', () => {
    const longNotice = fieldVerificationForPayload(devExampleLong)
    // The mapped state is "no clear change detected", but the pipeline still
    // recommends field verification; both must be present.
    expect(mapVerdictPayload(devExampleLong).state).toBe('no_clear_change')
    expect(longNotice?.kind).toBe('verification')
    expect(longNotice?.label).toBe('Field verification recommended by the pipeline')
    expect(longNotice?.detail).toContain('placebo')

    const exampleNotice = fieldVerificationForPayload(devExample)
    expect(exampleNotice?.kind).toBe('verification')
    expect(exampleNotice?.detail).toContain('complete post-planting season')
  })

  it('uses the stronger field-review wording for the direct-loss code', () => {
    const notice = fieldVerificationForPayload({
      state: 'likely_non_compliant',
      reasons: ['persistent vegetation loss or built-up encroachment above threshold'],
    })
    expect(notice?.kind).toBe('review')
    expect(notice?.label).toBe('Field review prioritised')
  })

  it('has no field line for a positive result', () => {
    expect(fieldVerificationForPayload({ state: 'on_track' })).toBeNull()
  })
})

describe('structured gate rules', () => {
  const gate = (check: string, passed: boolean, reason = '') => ({ check, passed, reason })

  it('treats any failed G1 gate as insufficient evidence', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      dataSufficiencyPassed: true,
      decisionTrace: [gate('G1_has_post_seasons', false)],
    })
    expect(mapping.state).toBe('insufficient')
    expect(mapping.basis).toBe('structured')
  })

  it('treats a detected decline gate as review required', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      dataSufficiencyPassed: true,
      decisionTrace: [gate('N1b_flagged_decline', true)],
    })
    expect(mapping.state).toBe('review')
  })

  it('treats a failed placebo gate as no clear change', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      dataSufficiencyPassed: true,
      decisionTrace: [gate('P1_above_placebo_q95', false)],
    })
    expect(mapping.state).toBe('no_clear_change')
  })

  it('treats a failed placebo-availability gate as insufficient', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      dataSufficiencyPassed: true,
      decisionTrace: [gate('P1_placebo_available', false)],
    })
    expect(mapping.state).toBe('insufficient')
  })

  it('treats an unverified canopy gain gate as insufficient', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      dataSufficiencyPassed: true,
      decisionTrace: [gate('P1_canopy_cover_gain', false, 'canopy gain is not verified yet')],
    })
    expect(mapping.state).toBe('insufficient')
    expect(classifyReason('canopy gain is not verified yet')).toBe('insufficiency')
  })
})

describe('text fallback (only without structured fields)', () => {
  it('maps the exact G1 templates to Insufficient evidence', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      reasons: ['only 1 complete post-planting season(s); at least 2 are required'],
    })
    expect(mapping.state).toBe('insufficient')
    expect(mapping.basis).toBe('text-fallback')
  })

  it('maps the exact null-result template to No clear change detected', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      reasons: ['latest DiD 0.0325 is not above placebo p95 0.0732'],
    })
    expect(mapping.state).toBe('no_clear_change')
    expect(mapping.basis).toBe('text-fallback')
  })

  it('maps on_track and direct loss by code', () => {
    expect(mapPipelineVerdict({ state: 'on_track' }).state).toBe('positive')
    expect(
      mapPipelineVerdict({
        state: 'likely_non_compliant',
        reasons: ['persistent vegetation loss or built-up encroachment above threshold'],
      }).state,
    ).toBe('review')
  })

  it('maps unknown code/reason combinations to Insufficient evidence and warns', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    expect(mapPipelineVerdict({ state: 'something_new' }).state).toBe('insufficient')
    expect(
      mapPipelineVerdict({ state: 'needs_field_verification', reasons: ['a brand new reason'] })
        .state,
    ).toBe('insufficient')
    expect(warn).toHaveBeenCalled()
    warn.mockRestore()
  })

  it('classifies only anchored templates', () => {
    expect(classifyReason('only 2 complete post-planting season(s); at least 3 are required')).toBe(
      'insufficiency',
    )
    expect(
      classifyReason('the latest complete season is flagged as rainfall-confounded'),
    ).toBe('insufficiency')
    expect(
      classifyReason(
        'rainfall could not be assessed for the latest complete season; on_track requires a known rainfall status',
      ),
    ).toBe('insufficiency')
    expect(
      classifyReason(
        'rainfall could not be assessed for at least one complete post-planting season; on_track requires known rainfall status',
      ),
    ).toBe('insufficiency')
    expect(classifyReason('latest DiD 0.01 is below minimum 0.03')).toBe('no_clear_change')
    expect(classifyReason('a brand new reason')).toBe('unknown')
  })
})

describe('banned-word scan', () => {
  it('finds raw pipeline codes and forbidden terms', () => {
    expect(scanBannedWords('The result is non-compliant and shows survival')).toEqual(
      expect.arrayContaining([BANNED_WORDS[0], 'survival']),
    )
    expect(scanBannedWords('on_track')).toContain('on_track')
  })

  it('sanitises gate reasons without losing meaning', () => {
    const cleaned = sanitiseGateReason('likely_non_compliant: persistent loss')
    expect(cleaned.toLowerCase()).not.toContain(BANNED_WORDS[0])
    expect(cleaned).toContain('flagged for review')
  })

  it('keeps blueprint 4.3 sentences clean', () => {
    for (const reason of [
      'non-compliant',
      'likely_non_compliant',
      'on_track',
      'needs_field_verification',
      'forest saplings survival',
    ]) {
      expect(scanBannedWords(sanitiseGateReason(reason))).toEqual([])
    }
  })
})