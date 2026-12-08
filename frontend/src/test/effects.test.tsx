import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ParticlesFX } from '@/components/fx/ParticlesFX'
import { EffectsProvider, useEffects } from '@/context/EffectsContext'
import { ThemeProvider } from '@/context/ThemeContext'

function Probe() {
  const { effectsEnabled, setReduceEffects } = useEffects()
  return (
    <div>
      <span data-testid="enabled">{String(effectsEnabled)}</span>
      <button type="button" onClick={() => setReduceEffects(true)}>
        reduce
      </button>
    </div>
  )
}

describe('reduce effects', () => {
  it('disables effects and persistence', async () => {
    const user = userEvent.setup()
    render(
      <EffectsProvider>
        <Probe />
      </EffectsProvider>,
    )

    expect(screen.getByTestId('enabled')).toHaveTextContent('true')

    await user.click(screen.getByRole('button', { name: 'reduce' }))

    expect(screen.getByTestId('enabled')).toHaveTextContent('false')
    expect(window.localStorage.getItem('geocam.reduce-effects')).toBe('true')
  })

  it('renders the static particle fallback when effects are reduced', () => {
    window.localStorage.setItem('geocam.reduce-effects', 'true')
    render(
      <ThemeProvider>
        <EffectsProvider>
          <ParticlesFX height={120} />
        </EffectsProvider>
      </ThemeProvider>,
    )

    const band = screen.getByTestId('particles-fx')
    expect(band).toHaveAttribute('data-fx-live', 'false')
    expect(band.querySelector('canvas')).toBeNull()
    expect(band.querySelector('svg')).not.toBeNull()
  })
})
