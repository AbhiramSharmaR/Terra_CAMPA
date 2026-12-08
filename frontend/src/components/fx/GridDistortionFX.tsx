import type { ReactNode } from 'react'

import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'
import { useWebGL2 } from '@/hooks/useWebGL2'

import GridDistortion from './GridDistortion'
import { BoundaryOutlineFallback } from './BoundaryOutlineFallback'
import './fx.css'

type Props = {
  imageSrc?: string
  geometry?: unknown
  active?: boolean
  caption?: ReactNode
  label?: string
  className?: string
}

/**
 * Site-card / site-profile header treatment. The WebGL distortion only mounts
 * for a card that is actively hovered or focused *and* has a real local image.
 * Until then it shows the animated boundary outline (Phase 1 fallback).
 */
export function GridDistortionFX({
  imageSrc,
  geometry,
  active = false,
  caption,
  label,
  className,
}: Props) {
  const { effectsEnabled } = useEffects()
  const { theme } = useTheme()
  const webgl2 = useWebGL2()
  const live = effectsEnabled && webgl2 && Boolean(imageSrc) && active
  const edge = theme === 'field' ? '#1F3D2B' : '#A9B59B'

  return (
    <div
      className={['fx-grid', className].filter(Boolean).join(' ')}
      data-testid="grid-fx"
      data-fx-live={live ? 'true' : 'false'}
    >
      <div className="fx-grid__stage" aria-hidden="true">
        {live && imageSrc ? (
          <GridDistortion
            imageSrc={imageSrc}
            grid={15}
            radius={0.18}
            strength={0.08}
            relaxation={0.96}
            mode="drag"
            softness={0.4}
            chroma={0}
            idle={0}
            clickRipple={false}
            intro
          />
        ) : imageSrc ? (
          <img className="fx-grid__image" src={imageSrc} alt="" />
        ) : (
          <BoundaryOutlineFallback
            geometry={geometry}
            color={edge}
            animate={effectsEnabled}
            label={label ?? 'Site boundary outline'}
          />
        )}
      </div>
      {caption ? <div className="fx-grid__caption">{caption}</div> : null}
    </div>
  )
}
