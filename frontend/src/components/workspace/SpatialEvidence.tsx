import type { CandidatesResponse } from '@/api/workspace'

type Props = {
  candidates: CandidatesResponse
  activeIndex: number | null
  onHover: (index: number | null) => void
  onSelect: (index: number) => void
  downloadUrl?: string | null
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'number') return Number.isInteger(value) ? String(value) : value.toFixed(3)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  return String(value)
}

export function SpatialEvidence({ candidates, activeIndex, onHover, onSelect, downloadUrl }: Props) {
  if (candidates.status === 'not_produced') {
    return (
      <section className="panel evidence" aria-label="Spatial evidence" data-testid="spatial-evidence">
        <h2 className="panel__title">Spatial evidence</h2>
        <p className="state state--unavailable">Not produced by this run</p>
        <p className="muted small">{candidates.reason}</p>
      </section>
    )
  }
  if (candidates.feature_count === 0) {
    return (
      <section className="panel evidence" aria-label="Spatial evidence" data-testid="spatial-evidence">
        <h2 className="panel__title">Spatial evidence</h2>
        <p className="state state--none">No change detected by the configured method</p>
        <p className="muted small">{candidates.note}</p>
        {candidates.method ? <p className="muted xs">Method: {candidates.method.replace(/_/g, ' ')}</p> : null}
      </section>
    )
  }
  return (
    <section className="panel evidence" aria-label="Spatial evidence" data-testid="spatial-evidence">
      <h2 className="panel__title">Spatial evidence</h2>
      <p className="muted small">
        Candidate areas for review ({candidates.feature_count}). These are areas for field verification, not a confirmed
        outcome.
      </p>
      <ol className="candidate-list">
        {candidates.features.map((feature, index) => {
          const props = feature.properties ?? {}
          return (
            <li key={index}>
              <button
                type="button"
                className={['candidate', activeIndex === index ? 'candidate--active' : ''].filter(Boolean).join(' ')}
                onMouseEnter={() => onHover(index)}
                onMouseLeave={() => onHover(null)}
                onFocus={() => onHover(index)}
                onBlur={() => onHover(null)}
                onClick={() => onSelect(index)}
              >
                <span className="candidate__title">
                  Candidate {index + 1} · {formatValue(props.change_class)}
                </span>
                <span className="candidate__meta mono small">
                  {formatValue(props.area_ha)} ha · {formatValue(props.n_pixels)} px · persists {formatValue(props.persists)}
                </span>
                <span className="candidate__meta mono xs">
                  {formatValue(props.first_date)} → {formatValue(props.last_date)} · {formatValue(props.method)}
                </span>
              </button>
            </li>
          )
        })}
      </ol>
      {downloadUrl ? (
        <a className="btn btn--ghost btn--small" href={downloadUrl}>
          Download change GeoJSON (run-scoped)
        </a>
      ) : null}
    </section>
  )
}