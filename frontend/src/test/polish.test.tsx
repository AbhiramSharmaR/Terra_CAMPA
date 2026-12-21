import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { GlobalTerminal } from '@/components/fx/GlobalTerminal'
import { GridDistortionFX } from '@/components/fx/GridDistortionFX'
import { RunTerminal } from '@/components/run/RunTerminal'
import { ExamplePlotChip } from '@/components/site/ExamplePlotChip'
import { EffectsProvider, useEffects } from '@/context/EffectsContext'
import { ThemeProvider } from '@/context/ThemeContext'

function wrap(node: React.ReactNode) {
  return (
    <ThemeProvider>
      <EffectsProvider>{node}</EffectsProvider>
    </ThemeProvider>
  )
}

describe('example plot chip', () => {
  it('renders a single calm label and never a CAMPA id', () => {
    render(<ExamplePlotChip />)
    expect(screen.getAllByTestId('example-plot-chip')).toHaveLength(1)
    expect(screen.getByText('Example plot')).toBeInTheDocument()
    expect(screen.queryByText(/CAMPA/)).toBeNull()
  })
})

describe('global terminal', () => {
  it('mounts exactly once and is not the per-screen terminal', () => {
    render(wrap(<GlobalTerminal />))
    expect(screen.getAllByTestId('global-terminal')).toHaveLength(1)
    expect(screen.queryByTestId('terminal-fx')).toBeNull()
  })
})

describe('run terminal particles', () => {
  it('uses a particle/static background, not the faulty terminal', () => {
    render(
      wrap(<RunTerminal lines={['Grid consistency: ok']} paused={false} label="Pipeline output" />),
    )
    const terminal = screen.getByTestId('run-terminal')
    expect(terminal.querySelector('.faulty-terminal-container')).toBeNull()
    expect(terminal.querySelector('pre')).not.toBeNull()
  })
})

describe('grid distortion hover/focus only', () => {
  it('does not mount the live distortion until hovered or focused', () => {
    const { rerender } = render(
      wrap(<GridDistortionFX geometry={null} imageSrc="/thumb.png" active={false} />),
    )
    expect(screen.getByTestId('grid-fx')).toHaveAttribute('data-fx-live', 'false')
    rerender(wrap(<GridDistortionFX geometry={null} imageSrc="/thumb.png" active />))
    // WebGL2 is unavailable in jsdom, so it stays on the static image.
    expect(screen.getByTestId('grid-fx')).toHaveAttribute('data-fx-live', 'false')
    expect(screen.getByTestId('grid-fx').querySelector('img')).not.toBeNull()
  })
})

describe('reduce effects defaults and override', () => {
  const originalMatchMedia = window.matchMedia

  beforeEach(() => {
    window.localStorage.clear()
  })

  afterEach(() => {
    window.matchMedia = originalMatchMedia
  })

  function Probe() {
    const { effectsEnabled, showEffectsAnyway, setReduceEffects, systemReducedMotion } =
      useEffects()
    return (
      <div>
        <span data-testid="enabled">{String(effectsEnabled)}</span>
        <span data-testid="system">{String(systemReducedMotion)}</span>
        <span data-testid="override">{String(showEffectsAnyway)}</span>
        <button type="button" onClick={() => setReduceEffects(false)}>
          show
        </button>
      </div>
    )
  }

  it('is ON by default when the OS does not reduce motion', () => {
    render(wrap(<Probe />))
    expect(screen.getByTestId('enabled')).toHaveTextContent('true')
    expect(screen.getByTestId('system')).toHaveTextContent('false')
  })

  it('is OFF when the OS prefers reduced motion and can be overridden', async () => {
    window.matchMedia = ((query: string) => ({
      matches: query.includes('prefers-reduced-motion'),
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia

    const user = userEvent.setup()
    render(wrap(<Probe />))
    expect(screen.getByTestId('enabled')).toHaveTextContent('false')
    expect(screen.getByTestId('override')).toHaveTextContent('false')

    await user.click(screen.getByRole('button', { name: 'show' }))
    expect(screen.getByTestId('enabled')).toHaveTextContent('true')
    expect(screen.getByTestId('override')).toHaveTextContent('true')
    expect(window.localStorage.getItem('geocam.reduce-effects')).toBe('false')
  })

  it('honours a persisted reduce choice over the OS preference', () => {
    window.localStorage.setItem('geocam.reduce-effects', 'true')
    render(wrap(<Probe />))
    expect(screen.getByTestId('enabled')).toHaveTextContent('false')
  })
})
