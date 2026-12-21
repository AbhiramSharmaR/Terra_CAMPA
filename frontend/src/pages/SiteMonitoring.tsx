import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'

import type { MonitoringEntry, RunSummary, SiteSummary } from '@/api/types'
import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { ExamplePlotChip } from '@/components/site/ExamplePlotChip'
import { MONITORING } from '@/copy'
import { ASSESSMENT_STATE_COPY, mapVerdictPayload } from '@/copy/verdictMapping'
import { useMonitoring, useRuns, useSites, useStartRun } from '@/hooks/useCampa'
import { formatDateTime } from '@/lib/format'

/** Small SVG sparkline of verified-run verdict states, with true gaps. */
function VerdictSparkline({ runs }: { runs: RunSummary[] }) {
  const points = runs
    .slice()
    .sort((a, b) => a.created_at.localeCompare(b.created_at))
    .map((run) => ({ value: run.bundle_verified && run.status === 'completed' ? 1 : null }))
  if (points.length === 0) return null
  const width = 120
  const height = 28
  const step = points.length > 1 ? width / (points.length - 1) : 0
  const segments: string[] = []
  let current: string[] = []
  points.forEach((point, index) => {
    if (point.value === null) {
      if (current.length) segments.push(current.join(' '))
      current = []
      return
    }
    current.push(`${(index * step).toFixed(1)},${(height - 4).toFixed(1)}`)
  })
  if (current.length) segments.push(current.join(' '))
  return (
    <svg
      className="sparkline"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label="Verdict history"
      data-testid="verdict-sparkline"
    >
      {segments.map((segment, index) => (
        <polyline key={index} points={segment} fill="none" stroke="var(--forest)" strokeWidth="2" />
      ))}
      {points.map((point, index) =>
        point.value === null ? null : (
          <circle key={index} cx={index * step} cy={height - 4} r="2.4" fill="var(--forest)" />
        ),
      )}
    </svg>
  )
}

function SiteBadge({ site }: { site: SiteSummary }) {
  return site.site_kind === 'example' ? (
    <ExamplePlotChip />
  ) : (
    <p className="eyebrow mono">{site.site_id}</p>
  )
}

function MonitoringCard({
  entry,
  site,
  runs,
}: {
  entry: MonitoringEntry
  site: SiteSummary
  runs: RunSummary[]
}) {
  const navigate = useNavigate()
  const assessmentKey = useMemo(() => mapVerdictPayload({ state: entry.verdict }).state, [entry.verdict])
  const displayName = entry.display_name ?? site.display_name ?? site.site_name

  return (
    <article className="monitor-card panel panel--raised" data-testid="monitor-card">
      <header className="monitor-card__head">
        <SiteBadge site={site} />
        <h2 className="monitor-card__name">{displayName}</h2>
      </header>

      <dl className="monitor-card__facts">
        <div>
          <dt>{MONITORING.assessment}</dt>
          <dd>
            <span className={`badge badge--assess-${assessmentKey}`}>
              {ASSESSMENT_STATE_COPY[assessmentKey].label}
            </span>
          </dd>
        </div>
        <div>
          <dt>{MONITORING.fieldVerification}</dt>
          <dd>
            {entry.verdict === 'needs_field_verification' ? (
              <span className="monitor-card__flag">Recommended by the pipeline</span>
            ) : (
              <span className="muted">Not flagged</span>
            )}
          </dd>
        </div>
        <div>
          <dt>{MONITORING.latestRun}</dt>
          <dd className="mono">
            {entry.run_id}
            {entry.finished_at ? ` · ${formatDateTime(entry.finished_at)}` : ''}
          </dd>
        </div>
        <div>
          <dt>{MONITORING.trend}</dt>
          <dd>
            <VerdictSparkline runs={runs} />
          </dd>
        </div>
      </dl>

      <div className="monitor-card__actions">
        <button
          type="button"
          className="btn btn--solid"
          onClick={() => navigate(`/sites/${entry.site_id}/runs/${entry.run_id}`)}
        >
          {MONITORING.openWorkspace}
        </button>
      </div>
    </article>
  )
}

function EmptyCard({ site }: { site: SiteSummary }) {
  const navigate = useNavigate()
  const start = useStartRun(site.site_id)
  const displayName = site.display_name ?? site.site_name
  return (
    <article className="monitor-card monitor-card--empty panel panel--raised" data-testid="monitor-card">
      <header className="monitor-card__head">
        <SiteBadge site={site} />
        <h2 className="monitor-card__name">{displayName}</h2>
      </header>
      <p className="muted small">{MONITORING.noRun}</p>
      <div className="monitor-card__actions">
        <button
          type="button"
          className="btn btn--solid"
          disabled={start.isPending}
          onClick={() =>
            start.mutate(undefined, {
              onSuccess: (run) => navigate(`/runs/${run.run_id}/live`),
            })
          }
        >
          {start.isPending ? 'Creating run…' : MONITORING.startAnalysis}
        </button>
      </div>
      {start.isError ? (
        <p className="site-card__error" role="alert">
          {start.error instanceof Error ? start.error.message : 'The run could not be created.'}
        </p>
      ) : null}
    </article>
  )
}

export function SiteMonitoring() {
  const monitoring = useMonitoring()
  const sitesQuery = useSites()
  const runs = useRuns()

  const entries = monitoring.data ?? []
  const sites = sitesQuery.data ?? []
  const allRuns = runs.data ?? []

  const entryBySite = useMemo(
    () => new Map(entries.map((entry) => [entry.site_id, entry])),
    [entries],
  )
  const runsBySite = useMemo(() => {
    const grouped = new Map<string, RunSummary[]>()
    for (const run of allRuns) {
      const list = grouped.get(run.site_id) ?? []
      list.push(run)
      grouped.set(run.site_id, list)
    }
    return grouped
  }, [allRuns])

  return (
    <PageTransition>
      <div className="page">
        <header className="page__head">
          <div>
            <p className="eyebrow">Map-first workspace</p>
            <h1 className="page__title">{MONITORING.title}</h1>
            <p className="page__lede">{MONITORING.lede}</p>
          </div>
        </header>

        {sitesQuery.isPending ? (
          <StatePanel title="Loading monitoring data" />
        ) : sites.length === 0 ? (
          <StatePanel title={MONITORING.empty} />
        ) : (
          <section className="section">
            <div className="monitor-grid">
              {sites.map((site) => {
                const entry = entryBySite.get(site.site_id)
                return entry ? (
                  <MonitoringCard
                    key={site.site_id}
                    entry={entry}
                    site={site}
                    runs={runsBySite.get(site.site_id) ?? []}
                  />
                ) : (
                  <EmptyCard key={site.site_id} site={site} />
                )
              })}
            </div>
          </section>
        )}

        <section className="section" aria-labelledby="activity-title">
          <div className="section__head">
            <h2 id="activity-title" className="section__title">
              {MONITORING.recentActivity}
            </h2>
          </div>
          <div className="monitor-activity">
            {allRuns.slice(0, 12).map((run) => (
              <span key={run.run_id} className="monitor-activity__item mono">
                {run.site_id} · {run.status}
              </span>
            ))}
            {allRuns.length === 0 ? <span className="muted small">No runs yet.</span> : null}
          </div>
        </section>
      </div>
    </PageTransition>
  )
}
