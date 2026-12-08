import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { FaultyTerminalFX } from '@/components/fx/FaultyTerminalFX'
import { GridDistortionFX } from '@/components/fx/GridDistortionFX'
import { ParticlesFX } from '@/components/fx/ParticlesFX'
import { EffectsProvider } from '@/context/EffectsContext'
import { ThemeProvider } from '@/context/ThemeContext'

function wrap(node: React.ReactNode) {
  return (
    <ThemeProvider>
      <EffectsProvider>{node}</EffectsProvider>
    </ThemeProvider>
  )
}

const SQUARE = {
  type: 'Polygon',
  coordinates: [
    [
      [77.5, 12.9],
      [77.6, 12.9],
      [77.6, 13.0],
      [77.5, 13.0],
      [77.5, 12.9],
    ],
  ],
}

describe('WebGL2 fallbacks', () => {
  it('particles fall back without WebGL2', () => {
    render(wrap(<ParticlesFX height={100} />))
    expect(screen.getByTestId('particles-fx')).toHaveAttribute('data-fx-live', 'false')
  })

  it('grid distortion falls back to the boundary outline', () => {
    render(wrap(<GridDistortionFX geometry={SQUARE} />))
    const grid = screen.getByTestId('grid-fx')
    expect(grid).toHaveAttribute('data-fx-live', 'false')
    expect(grid.querySelector('svg path')).not.toBeNull()
  })

  it('faulty terminal falls back to a static panel', () => {
    render(
      wrap(
        <FaultyTerminalFX height={200}>
          <p>content</p>
        </FaultyTerminalFX>,
      ),
    )
    expect(screen.getByTestId('terminal-fx')).toHaveAttribute('data-fx-live', 'false')
    expect(screen.getByText('content')).toBeInTheDocument()
  })
})
