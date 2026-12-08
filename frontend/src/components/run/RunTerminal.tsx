import { useEffect, useRef } from 'react'

import FaultyTerminal from '@/components/fx/FaultyTerminal'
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

/**
 * Real pipeline log console.  The text is streamed verbatim from the pipeline
 * subprocess; the FaultyTerminal effect is only a background and never
 * generates a single visible line.  Falls back to a static panel when effects
 * are disabled or WebGL2 is unavailable.
 */
export function RunTerminal({ lines, paused, label, emptyText }: Props) {
  const { effectsEnabled } = useEffects()
  const { theme } = useTheme()
  const webgl2 = useWebGL2()
  const live = effectsEnabled && webgl2
  const scroller = useRef<HTMLPreElement>(null)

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
        <FaultyTerminal
          tint="#A9B59B"
          glyphs="characters"
          brightness={0.22}
          curvature={0.06}
          vignette={0.45}
          clickEffect="none"
          mouseStrength={0.1}
          mouseGlow={0.3}
          scanlineIntensity={0.15}
          timeScale={0.18}
          pause={paused}
          lightMode={theme === 'field'}
        />
      ) : (
        <div className="run-terminal__static" aria-hidden="true" />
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
