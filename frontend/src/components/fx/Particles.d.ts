import type { CSSProperties, FC } from 'react'

export type ParticlesShape = 'circle' | 'square' | 'ring' | 'sparkle'
export type ParticlesDrift = 'none' | 'up' | 'down' | 'forward'
export type ParticlesHover = 'parallax' | 'repel' | 'attract'

export interface ParticlesProps {
  particleCount?: number
  particleSpread?: number
  speed?: number
  particleColors?: string[]
  particleBaseSize?: number
  sizeRandomness?: number
  shape?: ParticlesShape
  glow?: number
  twinkle?: number
  depthOfField?: number
  connections?: boolean
  connectionDistance?: number
  drift?: ParticlesDrift
  driftSpeed?: number
  moveParticlesOnHover?: boolean
  hoverEffect?: ParticlesHover
  particleHoverFactor?: number
  hoverRadius?: number
  clickBurst?: boolean
  alphaParticles?: boolean
  cameraDistance?: number
  disableRotation?: boolean
  variation?: number
  intro?: boolean
  opacity?: number
  lightMode?: boolean
  paused?: boolean
  pixelRatio?: number
  className?: string
  style?: CSSProperties
}

declare const Particles: FC<ParticlesProps>
export default Particles
