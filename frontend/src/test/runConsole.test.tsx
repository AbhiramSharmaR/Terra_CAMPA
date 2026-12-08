import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { RunTerminal } from '@/components/run/RunTerminal'
import { StageRail } from '@/components/run/StageRail'
import type { JobStep } from '@/api/types'
import { EffectsProvider } from '@/context/EffectsContext'
import { ThemeProvider } from '@/context/ThemeContext'

function wrap(node: React.ReactNode) {
  return (
    <ThemeProvider>
      <EffectsProvider>{node}</EffectsProvider>
    </ThemeProvider>
  )
}

const STEPS: JobStep[] = [
  {
    stage: 'inspect_cache',
    status: 'completed',
    blueprint_stages: ['Verify cached source coverage'],
    markers: ['Grid consistency'],
    outputs: [],
    warning_markers: [],
    geocam_stage: false,
  },
  {
    stage: 'build_series',
    status: 'running',
    blueprint_stages: ['Build seasonal series'],
    markers: ['Analysis complete:'],
    outputs: ['analysis'],
    warning_markers: ['CHART_FAILED'],
    geocam_stage: false,
  },
]

describe('run console', () => {
  it('shows only the real streamed lines, never generated ones', () => {
    render(wrap(<RunTerminal lines={['Grid consistency: ok', 'Analysis complete: /x']} paused={false} label="Pipeline output" />))
    const terminal = screen.getByTestId('run-terminal')
    expect(terminal).toHaveAttribute('data-fx-live', 'false')
    expect(terminal).toHaveAttribute('data-paused', 'false')
    expect(screen.getByText(/Grid consistency: ok/)).toBeInTheDocument()
    expect(screen.getByText(/Analysis complete: \/x/)).toBeInTheDocument()
  })

  it('pauses when the run is finished and shows an empty placeholder', () => {
    render(wrap(<RunTerminal lines={[]} paused label="Pipeline output" />))
    expect(screen.getByTestId('run-terminal')).toHaveAttribute('data-paused', 'true')
    expect(screen.getByText(/Waiting for output/)).toBeInTheDocument()
  })
})

describe('stage rail', () => {
  it('renders stage status and blueprint mapping from the API', () => {
    render(wrap(<StageRail steps={STEPS} />))
    expect(screen.getByText('inspect_cache')).toBeInTheDocument()
    expect(screen.getByText('build_series')).toBeInTheDocument()
    expect(screen.getByText('Verify cached source coverage')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getByText('Running')).toBeInTheDocument()
  })
})