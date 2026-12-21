import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'

import FaultyTerminal from './FaultyTerminal'
import './fx.css'

/**
 * A single global FaultyTerminal mounted exactly once in AppShell, fixed behind
 * the app.  It renders behind the shell content (~92–96% opaque surfaces) and
 * pauses when the tab is hidden.  It is never duplicated per page.
 */
export function GlobalTerminal() {
  const { effectsEnabled } = useEffects()
  const { theme } = useTheme()
  const live = effectsEnabled

  return (
    <div
      className="global-terminal"
      data-testid="global-terminal"
      data-fx-live={live ? 'true' : 'false'}
      aria-hidden="true"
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
          lightMode={theme === 'field'}
        />
      ) : (
        <div className="global-terminal__static" aria-hidden="true" />
      )}
    </div>
  )
}
