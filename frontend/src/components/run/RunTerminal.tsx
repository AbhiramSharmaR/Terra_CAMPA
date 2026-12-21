import { useEffect, useRef } from 'react'

import { StaticParticles } from '@/components/fx/StaticParticles'
import Particles from '@/components/fx/Particles'
import '@/components/fx/fx.css'
import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'
import { LIVE_RUN } from '@/copy'
import { useWebGL2 } from '@/hooks/useWebGL2'

type Props = {
  lines: string[]
  paused: boolean
  label: string
  emptyText?: string
}

const FIELD_COLORS = ['#1F3D2B', '#A9B59B', '#B7791F']
const CANOPY_COLORS = ['#A9B59B', '#4F7A5C', '#B7791F']

/**
 * Real pipeline log console.  The text is streamed verbatim from the pipeline
 * subprocess; the Particle field is only a calm background and never generates
 * a single visible line.  Falls back to a static texture when effects are
 * disabled or WebGL2 is unavailable.
 */
export function RunTerminal({ lines, paused, label, emptyText }: Props) {
  const { effectsEnabled } = useEffects()
  const { theme } = useTheme()
  const webgl2 = useWebGL2()
  const live = effectsEnabled && webgl2
  const scroller = useRef<HTMLPreElement>(null)
  const colors = theme === 'field' ? FIELD_COLORS : CANOPY_COLORS

  useEffect(() => {
    const node = scroller.current
    if (node) node.scrollTop = node.scrollHeight
  }, [lines])

  return (
    <div
      className="run-terminal"
      data-testid="run-terminal"
      data-fx-live={live ? 'true' : 'false'}
      data-paused={paused ? 'true' : 'false'}
    >
      {live ? (
        <Particles
          particleColors={colors}
          particleCount={90}
          particleSpread={10}
          speed={0.03}
          particleBaseSize={42}
          sizeRandomness={0.8}
          glow={0.25}
          twinkle={0.15}
          connections={false}
          drift="up"
          driftSpeed={0.4}
          moveParticlesOnHover={false}
          clickBurst={false}
          cameraDistance={22}
          opacity={0.4}
          lightMode={theme === 'field'}
          paused={paused}
          intro={false}
        />
      ) : (
        <StaticParticles colors={colors} />
      )}
      <pre className="run-terminal__log" ref={scroller} aria-label={label} tabIndex={0}>
        {lines.length === 0 ? (
          <span className="run-terminal__empty">{emptyText ?? LIVE_RUN.waiting}</span>
        ) : (
          lines.join('\n')
        )}
      </pre>
    </div>
  )
}
