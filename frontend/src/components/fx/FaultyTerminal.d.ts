import type { CSSProperties, FC } from 'react'

export type FaultyTerminalGlyphs = 'blocks' | 'dots' | 'characters'
export type FaultyTerminalClick = 'glitch' | 'degauss' | 'none'

export interface FaultyTerminalProps {
  tint?: string
  glyphs?: FaultyTerminalGlyphs
  scale?: number
  gridMul?: [number, number]
  digitSize?: number
  timeScale?: number
  brightness?: number
  glow?: number
  persistence?: number
  mouseReact?: boolean
  mouseStrength?: number
  mouseGlow?: number
  scramble?: number
  clickEffect?: FaultyTerminalClick
  scanlineIntensity?: number
  glitchAmount?: number
  flickerAmount?: number
  noiseAmp?: number
  chromaticAberration?: number
  curvature?: number
  vignette?: number
  dither?: number | boolean
  pageLoadAnimation?: boolean
  pause?: boolean
  variation?: number
  lightMode?: boolean
  dpr?: number
  className?: string
  style?: CSSProperties
}

declare const FaultyTerminal: FC<FaultyTerminalProps>
export default FaultyTerminal
