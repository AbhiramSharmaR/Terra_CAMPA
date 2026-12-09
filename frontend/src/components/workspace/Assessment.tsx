import { apiUrl } from '@/api/client'
import type { SiteDetail } from '@/api/types'
import type { VerdictPayload } from '@/api/workspace'
import {
  ASSESSMENT_STATE_COPY,
  fieldVerificationForPayload,
  sanitiseGateReason,
  type VerdictMapping,
} from '@/copy/verdictMapping'
import { NOT_AVAILABLE } from '@/copy/ui'

type Props = {
  site: SiteDetail | undefined
  verdict: VerdictPayload | undefined
  mapping: VerdictMapping
  verdictArtifactId?: string | null
  runId: string
}

function humaniseCheck(check: string): string {
  return check
    .replace(/^G1_/, 'Data sufficiency · ')
    .replace(/^N1[abc]?_/, 'Loss check · ')
    .replace(/^P1_/, 'Positive-evidence check · ')
    .replace(/_/g, ' ')
}

function consistency(mapping: VerdictMapping, adminAvailable: boolean): string {
  if (!adminAvailable) return 'cannot assess'
  if (mapping.state === 'positive') return 'consistent'
  if (mapping.state === 'review') return 'needs review'
  return 'cannot assess'
}

export function Assessment({ site, verdict, mapping, verdictArtifactId, runId }: Props) {
  const admin = site?.site.progress_status
  const adminAvailable = Boolean(admin?.status)
  const satellite = ASSESSMENT_STATE_COPY[mapping.state]
  const gates = verdict?.decision_trace ?? []
  const confidence = verdict?.confidence
  const confidenceLabel = verdict?.confidence_label
  const notApplicable = verdict != null && confidence == null
  const notApplicableReason =
    verdict?.data_sufficiency?.failed_gates?.map(sanitiseGateReason).join('; ') ||
    (verdict?.reasons ?? []).map(sanitiseGateReason).join('; ')
  const verdictLink = verdictArtifactId
    ? apiUrl(`/api/v1/runs/${runId}/artifacts/${verdictArtifactId}`)
    : null
  const fieldNotice = fieldVerificationForPayload(verdict)

  return (
    <section className="panel assessment" aria-label="Assessment" data-testid="assessment">
      <header className="assessment__head">
        <h2 className="panel__title">Assessment</h2>
        {verdictLink ? (
          <a className="small" href={verdictLink}>
            Source: verdict.json ↗
          </a>
        ) : null}
      </header>

      <div className="tracks">
        <article className="track track--admin" data-testid="track-administrative">
          <p className="eyebrow">Administrative progress</p>
          <p className="track__value">{adminAvailable ? admin?.status : NOT_AVAILABLE}</p>
          {admin?.date ? <p className="muted small">Reported {admin.date}</p> : null}
          {admin?.source_url ? (
            <a className="small" href={admin.source_url}>
              Source record ↗
            </a>
          ) : (
            <p className="muted xs">From the site record, not from satellite imagery.</p>
          )}
        </article>
        <article className="track track--satellite" data-testid="track-satellite">
          <p className="eyebrow">Satellite vegetation evidence</p>
          <p className="track__value">{satellite.label}</p>
          <p className="small">{satellite.sentence}</p>
          {fieldNotice ? (
            <p
              className={`assessment__field assessment__field--${fieldNotice.kind}`}
              data-testid="field-verification-line"
            >
              <strong>{fieldNotice.label}</strong>
              {fieldNotice.detail ? ` — ${fieldNotice.detail}` : ''}
            </p>
          ) : null}
          <p className="muted xs">{mapping.justification}</p>
        </article>
      </div>

      <p className="assessment__consistency" data-testid="consistency">
        <strong>Consistency:</strong> {consistency(mapping, adminAvailable)}
        {!adminAvailable ? ' — administrative progress is not available in the source record.' : ''}
      </p>

      <div className="assessment__gates">
        <h3 className="panel__subtitle">Evidence gates</h3>
        {gates.length === 0 ? (
          <p className="muted small">No gates were returned by this run.</p>
        ) : (
          <ul className="gate-list">
            {gates.map((gate, index) => (
              <li key={`${gate.check ?? 'gate'}-${index}`} className="gate" data-status={gate.passed ? 'passed' : 'failed'}>
                <span className="gate__status">{gate.passed ? 'Passed' : 'Failed'}</span>
                <span className="gate__name">{humaniseCheck(gate.check ?? 'gate')}</span>
                <span className="gate__reason muted small">{sanitiseGateReason(gate.reason ?? '')}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="assessment__confidence">
        <h3 className="panel__subtitle">Confidence</h3>
        {confidence != null ? (
          <p className="small">
            {confidenceLabel ?? 'confidence'}: <strong>{confidence.toFixed(2)}</strong> (heuristic evidence strength,
            not a probability)
          </p>
        ) : notApplicable ? (
          <p className="small">
            Confidence not applicable for this result
            {confidenceLabel ? ` (${confidenceLabel})` : ''}
            {notApplicableReason ? ` — ${notApplicableReason}` : ''}.
          </p>
        ) : (
          <p className="small muted">No confidence value was returned.</p>
        )}
      </div>
    </section>
  )
}