import { READINESS_GRADES } from '@/copy'

export function GradeBadge({ grade }: { grade: 'A' | 'B' | 'C' }) {
  const meta = READINESS_GRADES[grade]
  return (
    <span className={`badge badge--${grade}`} title={meta.summary}>
      {grade} · {meta.label}
    </span>
  )
}
