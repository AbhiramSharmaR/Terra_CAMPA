import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import type { Artifact } from '@/api/types'
import type { TimeseriesResponse, VerdictPayload } from '@/api/workspace'
import { Assessment } from '@/components/workspace/Assessment'
import { TechnicalDrawer } from '@/components/workspace/TechnicalDrawer'
import { TrajectoryPanel, nonMissingPoints } from '@/components/workspace/TrajectoryPanel'
import { mapPipelineVerdict } from '@/copy/verdictMapping'

const TIMESERIES: TimeseriesResponse = {
  run_id: 'r1',
  available: true,
  status: 'ok',
  source_csv: 'analysis/k/series/annual_summary.csv',
  series: [
    {
      season_year: 2021,
      season_start: '2021-01-01',
      season_end: '2021-04-30',
      is_baseline: true,
      date: '2021-01-01',
      plot: { ndvi_mean: 0.31, valid_pixels: 100 },
      control: { ndvi_mean: 0.3 },
      rainfall: { mm: 50, units: 'mm', aggregation: 'season window' },
      missing: false,
    },
    { season_year: 2022, missing: true },
    {
      season_year: 2023,
      season_start: '2023-01-01',
      season_end: '2023-04-30',
      is_baseline: false,
      date: '2023-01-01',
      plot: { ndvi_mean: 0.42, valid_pixels: 150 },
      control: { ndvi_mean: 0.35 },
      rainfall: { mm: 60, units: 'mm', aggregation: 'season window' },
      missing: false,
    },
  ],
  missing_periods: [{ season_year: 2022, missing: true }],
  notes: [],
}

const VERDICT_FAILED: VerdictPayload = {
  state: 'needs_field_verification',
  confidence: null,
  confidence_label: 'not_applicable',
  headline: 'Field inspection required: only 1 complete post-planting season(s); at least 2 are required.',
  reasons: ['only 1 complete post-planting season(s); at least 2 are required'],
  decision_trace: [
    { check: 'G1_has_post_seasons', passed: false, reason: 'n_complete_post_seasons=1, min_required=2' },
    { check: 'P1_latest_did', passed: false, reason: 'latest did is below minimum' },
  ],
  data_sufficiency: { passed: false, failed_gates: ['only 1 complete post-planting season(s); at least 2 are required'] },
}

describe('chart gaps', () => {
  it('never interpolates across a missing period', () => {
    const kept = nonMissingPoints(TIMESERIES.series)
    expect(kept.map((point) => point.season_year)).toEqual([2021, 2023])
  })

  it('renders the trajectory with a true gap', () => {
    render(<TrajectoryPanel timeseries={TIMESERIES} reduceEffects />)
    expect(screen.getByTestId('trajectory-panel')).toBeInTheDocument()
  })
})

describe('reduce effects', () => {
  it('disables draw-in animations and crossfades', () => {
    const { container } = render(<TrajectoryPanel timeseries={TIMESERIES} reduceEffects />)
    expect(container.querySelector('.traj--animate')).toBeNull()
  })

  it('enables draw-ins when effects are on', () => {
    const { container } = render(<TrajectoryPanel timeseries={TIMESERIES} reduceEffects={false} />)
    expect(container.querySelector('.traj--animate')).not.toBeNull()
  })
})

describe('diagnostics gates', () => {
  it('hides difference-in-differences when the gate fails', () => {
    render(<TrajectoryPanel timeseries={TIMESERIES} verdict={VERDICT_FAILED} reduceEffects />)
    expect(screen.getByTestId('diagnostics')).toHaveTextContent(/Diagnostics unavailable/i)
  })
})

describe('assessment', () => {
  const mapping = mapPipelineVerdict({
    state: VERDICT_FAILED.state,
    reasons: VERDICT_FAILED.reasons,
    dataSufficiencyPassed: false,
    decisionTrace: VERDICT_FAILED.decision_trace,
  })

  it('keeps the two tracks separate and shows DEV admin as not available', () => {
    render(<Assessment site={undefined} verdict={VERDICT_FAILED} mapping={mapping} runId="r1" />)
    const admin = screen.getByTestId('track-administrative')
    const satellite = screen.getByTestId('track-satellite')
    expect(admin).toHaveTextContent('Not available in source record')
    expect(satellite).toHaveTextContent('Insufficient evidence')
    expect(admin).not.toBe(satellite)
  })

  it('never shows the raw pipeline code outside the drawer', () => {
    render(<Assessment site={undefined} verdict={VERDICT_FAILED} mapping={mapping} runId="r1" />)
    expect(screen.queryByText(/needs_field_verification/)).toBeNull()
    expect(screen.getByText(/Confidence not applicable/i)).toBeInTheDocument()
  })

  it('shows the field-verification line under the mapped state', () => {
    render(<Assessment site={undefined} verdict={VERDICT_FAILED} mapping={mapping} runId="r1" />)
    expect(screen.getByTestId('field-verification-line')).toHaveTextContent(
      'Field verification recommended by the pipeline',
    )
  })
})

describe('technical drawer', () => {
  it('shows the raw code and raw JSON only when opened', async () => {
    const artifacts: Artifact[] = []
    render(
      <TechnicalDrawer
        runId="r1"
        bundleId="bundle-1"
        artifacts={artifacts}
        inputs={[]}
        verdictResponse={{ run_id: 'r1', available: true, verdict: VERDICT_FAILED }}
      />,
    )
    expect(screen.queryByTestId('drawer-raw')).toBeNull()
    await userEvent.click(screen.getByTestId('open-drawer'))
    expect(screen.getByTestId('drawer-code')).toHaveTextContent('needs_field_verification')
    expect(screen.getByTestId('drawer-raw')).toHaveTextContent('needs_field_verification')
  })
})