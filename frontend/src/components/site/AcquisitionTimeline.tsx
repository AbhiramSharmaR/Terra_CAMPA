import { motion } from 'motion/react'

import { useEffects } from '@/context/EffectsContext'
import { SITE_PROFILE } from '@/copy'
import { formatDate, fractionWithin, type Period } from '@/lib/format'

export type TimelineMark = {
  label: string
  date: string | null | undefined
  kind: 'registration' | 'plantation' | 'completion'
}

type Props = {
  period: Period
  marks: TimelineMark[]
}

export function AcquisitionTimeline({ period, marks }: Props) {
  const { effectsEnabled } = useEffects()
  if (!period) {
    return <p className="section__note">No prepared cache period is recorded for this site.</p>
  }

  const recorded = marks.filter((mark) => Boolean(mark.date))

  return (
    <div className="timeline" aria-label="Acquisition-date timeline">
      <div className="timeline__scale">
        <span className="mono">{formatDate(period.start)}</span>
        <span className="mono">{formatDate(period.end)}</span>
      </div>
      <div className="timeline__track">
        {effectsEnabled ? (
          <motion.div
            className="timeline__window"
            initial={{ scaleX: 0 }}
            animate={{ scaleX: 1 }}
            transition={{ duration: 0.9, ease: 'easeOut' }}
          />
        ) : (
          <div className="timeline__window" />
        )}
        {recorded.map((mark) => {
          const fraction = fractionWithin(period, mark.date)
          if (fraction === null) return null
          return (
            <div
              key={mark.kind}
              className={`timeline__mark timeline__mark--${mark.kind}`}
              style={{ left: `${fraction * 100}%` }}
            >
              <span className="timeline__pin" aria-hidden="true" />
              <span className="timeline__label">
                <span className="eyebrow">{mark.label}</span>
                <span className="mono">{formatDate(mark.date)}</span>
              </span>
            </div>
          )
        })}
      </div>
      <p className="section__note">
        {SITE_PROFILE.cacheLabel} · {formatDate(period.start)} → {formatDate(period.end)}
      </p>
      {recorded.length === 0 ? (
        <p className="section__note">
          Registration, plantation and completion markers appear only when the source records a date.
        </p>
      ) : null}
    </div>
  )
}
