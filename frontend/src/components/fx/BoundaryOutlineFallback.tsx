import { motion } from 'motion/react'
import { useMemo } from 'react'

import { asBoundaryGeometry, boundaryToSvgPaths } from '@/lib/boundary'

type Props = {
  geometry: unknown
  color?: string
  animate?: boolean
  label?: string
}

export function BoundaryOutlineFallback({
  geometry,
  color = 'var(--forest)',
  animate = false,
  label,
}: Props) {
  const parsed = useMemo(() => asBoundaryGeometry(geometry), [geometry])
  const paths = useMemo(() => (parsed ? boundaryToSvgPaths(parsed) : []), [parsed])

  if (!paths.length) {
    return (
      <div className="fx-outline fx-outline--empty" role="img" aria-label={label ?? 'Boundary preview'}>
        <span className="eyebrow">Boundary outline unavailable</span>
      </div>
    )
  }

  return (
    <svg
      className="fx-outline"
      viewBox="0 0 100 100"
      role="img"
      aria-label={label ?? 'Boundary outline'}
      preserveAspectRatio="xMidYMid meet"
    >
      {paths.map((path, index) =>
        animate ? (
          <motion.path
            key={path}
            d={path}
            fill="none"
            stroke={color}
            strokeWidth={1.6}
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
            initial={{ pathLength: 0, opacity: 0.2 } as never}
            animate={{ pathLength: 1, opacity: 1 } as never}
            transition={{ duration: 1.1, delay: index * 0.08, ease: 'easeOut' }}
          />
        ) : (
          <path
            key={path}
            d={path}
            fill="none"
            stroke={color}
            strokeWidth={1.6}
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
        ),
      )}
    </svg>
  )
}
