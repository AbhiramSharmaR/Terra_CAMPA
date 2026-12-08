import type { ReactNode } from 'react'

import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'
import { useWebGL2 } from '@/hooks/useWebGL2'

import FaultyTerminal from './FaultyTerminal'
import './fx.css'

type Props = {
  children: ReactNode
  height?: number | string
  className?: string
}

/**
 * Boot splash and full-page error/not-found backdrop. All readable content
 * sits in a solid panel above the effect.
 */
export function FaultyTerminalFX({ children, height = '100%', className }: Props) {
  const { effectsEnabled } = useEffects()
  const { theme } = useTheme()
  const webgl2 = useWebGL2()
  const live = effectsEnabled && webgl2

  return (
    <div
      className={['fx-terminal', className].filter(Boolean).join(' ')}
      style={{ height }}
      data-testid="terminal-fx"
      data-fx-live={live ? 'true' : 'false'}
    >
      {live ? (
        <FaultyTerminal
          tint="#A9B59B"
          glyphs="characters"
          brightness={0.35}
          curvature={0.08}
          vignette={0.5}
          clickEffect="none"
          mouseStrength={0.15}
          mouseGlow={0.4}
          scanlineIntensity={0.2}
          timeScale={0.22}
          pageLoadAnimation
          lightMode={theme === 'field'}
        />
      ) : (
        <div className="fx-terminal__static" aria-hidden="true" />
      )}
      <div className="fx-terminal__content">{children}</div>
    </div>
  )
}
