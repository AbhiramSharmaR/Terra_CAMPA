import { motion } from 'motion/react'
import type { ReactNode } from 'react'

import { useEffects } from '@/context/EffectsContext'

/** Route-level fade plus a small rise; disabled with reduced effects. */
export function PageTransition({ children }: { children: ReactNode }) {
  const { effectsEnabled } = useEffects()
  return (
    <motion.div
      initial={effectsEnabled ? { opacity: 0, y: 8 } : false}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2, ease: 'easeOut' }}
    >
      {children}
    </motion.div>
  )
}
