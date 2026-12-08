import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'
import { useWebGL2 } from '@/hooks/useWebGL2'

import Particles from './Particles'
import { StaticParticles } from './StaticParticles'
import './fx.css'

const FIELD_COLORS = ['#1F3D2B', '#A9B59B', '#B7791F']
const CANOPY_COLORS = ['#A9B59B', '#4F7A5C', '#B7791F']

type Props = {
  height?: number
  className?: string
}

/**
 * Decorative Overview header band. Falls back to a static particle field when
 * WebGL2 is unavailable or the visitor asked for reduced effects.
 */
export function ParticlesFX({ height = 260, className }: Props) {
  const { effectsEnabled } = useEffects()
  const { theme } = useTheme()
  const webgl2 = useWebGL2()
  const enabled = effectsEnabled && webgl2
  const colors = theme === 'field' ? FIELD_COLORS : CANOPY_COLORS

  return (
    <div
      className={['fx-band', className].filter(Boolean).join(' ')}
      style={{ height }}
      aria-hidden="true"
      data-testid="particles-fx"
      data-fx-live={enabled ? 'true' : 'false'}
    >
      {enabled ? (
        <Particles
          particleColors={colors}
          particleCount={140}
          particleSpread={12}
          speed={0.045}
          particleBaseSize={48}
          sizeRandomness={0.8}
          glow={0.3}
          twinkle={0.2}
          connections={false}
          drift="up"
          driftSpeed={0.6}
          moveParticlesOnHover={false}
          clickBurst={false}
          cameraDistance={22}
          opacity={0.55}
          lightMode={theme === 'field'}
          intro
        />
      ) : (
        <StaticParticles colors={colors} />
      )}
    </div>
  )
}
