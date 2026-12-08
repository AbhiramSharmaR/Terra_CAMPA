import type { CSSProperties, FC } from 'react'

export type GridDistortionMode = 'drag' | 'push' | 'swirl'

export interface GridDistortionProps {
  imageSrc?: string
  grid?: number
  radius?: number
  strength?: number
  relaxation?: number
  mode?: GridDistortionMode
  softness?: number
  chroma?: number
  idle?: number
  clickRipple?: boolean
  intro?: boolean
  className?: string
  style?: CSSProperties
}

declare const GridDistortion: FC<GridDistortionProps>
export default GridDistortion
