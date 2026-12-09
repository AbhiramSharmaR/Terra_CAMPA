import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { PREFLIGHT } from '@/copy'
import { usePreflight } from '@/hooks/useManagement'
import { formatDateTime } from '@/lib/format'

export function overallLabel(overall: string): string {
  if (overall === 'ready') return PREFLIGHT.ready
  if (overall === 'blocked') return PREFLIGHT.blocked
  return PREFLIGHT.attention
}

export function Preflight() {
  const preflight = usePreflight()

  if (preflight.isPending) return <StatePanel title="Running preflight checks" />
  if (preflight.isError || !preflight.data)
    return (
      <StatePanel
        title="Preflight unavailable"
        actions={
          <button type="button" className="btn" onClick={() => void preflight.refetch()}>
            Try again
          </button>
        }
      >
        <p>The preflight endpoint could not be reached.</p>
      </StatePanel>
    )

  const { overall, items, checked_utc } = preflight.data

  return (
    <PageTransition>
      <div className="page">
      <header className="page__head">
        <h1 className="page__title">{PREFLIGHT.title}</h1>
        <p className="page__lede">{PREFLIGHT.lede}</p>
      </header>

      <div className="preflight-overall" data-status={overall} data-testid="preflight-overall">
        <strong>{overallLabel(overall)}</strong>
        <span className="muted xs">
          {PREFLIGHT.checked} {formatDateTime(checked_utc) ?? '—'}
        </span>
      </div>

      <ul className="preflight-list" data-testid="preflight-list">
        {items.map((item) => (
          <li key={item.key} className="preflight-item" data-status={item.status} data-testid="preflight-item">
            <span className="preflight-item__dot" aria-hidden="true" />
            <div className="preflight-item__body">
              <p className="preflight-item__label">{item.label}</p>
              <p className="muted small">{item.detail}</p>
              {item.fix ? (
                <p className="preflight-item__fix">
                  <span className="eyebrow">{PREFLIGHT.fix}</span>
                  <code className="mono xs">{item.fix}</code>
                </p>
              ) : null}
            </div>
          </li>
        ))}
      </ul>
      </div>
    </PageTransition>
  )
}
