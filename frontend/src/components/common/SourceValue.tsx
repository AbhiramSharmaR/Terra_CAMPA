import type { ReactNode } from 'react'

import { NOT_AVAILABLE } from '@/copy'

type Props = {
  value: ReactNode | null | undefined
  fallback?: string
}

/**
 * Renders a null or empty source field explicitly. The interface never
 * substitutes an inferred production value for a missing one.
 */
export function SourceValue({ value, fallback = NOT_AVAILABLE }: Props) {
  if (value === null || value === undefined) {
    return <span className="null">{fallback}</span>
  }
  if (typeof value === 'string' && value.trim() === '') {
    return <span className="null">{fallback}</span>
  }
  return <>{value}</>
}
