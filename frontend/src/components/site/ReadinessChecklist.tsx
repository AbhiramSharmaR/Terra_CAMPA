import type { ReadinessAssessment } from '@/api/types'
import { GradeBadge } from '@/components/common/GradeBadge'
import { SourceValue } from '@/components/common/SourceValue'

type Props = {
  readiness: ReadinessAssessment | undefined
  loading?: boolean
}

export function ReadinessChecklist({ readiness, loading = false }: Props) {
  if (loading) return <p className="section__note">Reading readiness…</p>
  if (!readiness) return <SourceValue value={null} />

  return (
    <div className="readiness">
      <div className="readiness__head">
        <GradeBadge grade={readiness.grade} />
        {readiness.reported_grade && readiness.reported_grade !== readiness.grade ? (
          <span className="eyebrow">Reported as {readiness.reported_grade}</span>
        ) : null}
      </div>
      <p className="readiness__summary">{readiness.summary}</p>
      <ul className="checklist">
        {readiness.checks.map((check) => (
          <li key={check.key} className="checklist__item" data-passed={check.passed}>
            <span className="checklist__mark">{check.passed ? 'Met' : 'Not met'}</span>
            <span className="checklist__text">
              <span className="checklist__label">{check.label}</span>
              <span className="checklist__detail">{check.detail}</span>
            </span>
          </li>
        ))}
      </ul>
      <div className="readiness__reasons">
        <p className="eyebrow">Reasons</p>
        <ul>
          {readiness.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      </div>
    </div>
  )
}
