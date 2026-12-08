import { describe, expect, it, vi } from 'vitest'

import {
  BANNED_WORDS,
  classifyReason,
  mapPipelineVerdict,
  sanitiseGateReason,
  scanBannedWords,
} from '@/copy/verdictMapping'

describe('verdict mapping (reason-aware)', () => {
  it('maps the real DEV-EXAMPLE headline to Insufficient evidence', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      reasons: ['only 1 complete post-planting season(s); at least 2 are required'],
      headline: 'Field inspection required: only 1 complete post-planting season(s); at least 2 are required.',
      dataSufficiencyPassed: false,
    })
    expect(mapping.state).toBe('insufficient')
  })

  it('maps on_track to Positive evidence and direct loss to Review required', () => {
    expect(mapPipelineVerdict({ state: 'on_track' }).state).toBe('positive')
    expect(
      mapPipelineVerdict({ state: 'likely_non_compliant', reasons: ['persistent vegetation loss'] }).state,
    ).toBe('review')
  })

  it('maps needs_field_verification caused by decline to Review required', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      reasons: ['persistent vegetation loss or built-up encroachment above threshold'],
      dataSufficiencyPassed: true,
    })
    expect(mapping.state).toBe('review')
  })

  it('maps the real DEV-EXAMPLE-LONG null result to No clear change detected', () => {
    const mapping = mapPipelineVerdict({
      state: 'needs_field_verification',
      reasons: ['latest DiD 0.0325 is not above placebo p95 0.0732'],
      dataSufficiencyPassed: true,
    })
    expect(mapping.state).toBe('no_clear_change')
  })

  it('maps unknown code/reason combinations to Insufficient evidence and warns', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    expect(mapPipelineVerdict({ state: 'something_new' }).state).toBe('insufficient')
    expect(
      mapPipelineVerdict({ state: 'needs_field_verification', reasons: ['a brand new reason'] }).state,
    ).toBe('insufficient')
    expect(warn).toHaveBeenCalled()
    warn.mockRestore()
  })

  it('classifies reasons deterministically', () => {
    expect(classifyReason('only 2 complete post-planting season(s); at least 3 are required')).toBe('insufficiency')
    expect(classifyReason('the latest complete season is flagged as rainfall-confounded')).toBe('insufficiency')
    expect(classifyReason('persistent decline detected')).toBe('review')
    expect(classifyReason('latest DiD 0.01 is below minimum 0.03')).toBe('no_clear_change')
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