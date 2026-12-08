import { useState } from 'react'
import { Link } from 'react-router-dom'

import type { SiteSummary } from '@/api/types'
import { GradeBadge } from '@/components/common/GradeBadge'
import { PageTransition } from '@/components/common/PageTransition'
import { SourceValue } from '@/components/common/SourceValue'
import { StatePanel } from '@/components/common/StatePanel'
import { GridDistortionFX } from '@/components/fx/GridDistortionFX'
import { ParticlesFX } from '@/components/fx/ParticlesFX'
import { SiteMapLazy as SiteMap } from '@/components/map/SiteMapLazy'
import { ReadinessChecklist } from '@/components/site/ReadinessChecklist'
import { DISCLAIMER, OVERVIEW, RUNS, RUN_STATUS, SATELLITE_EVIDENCE_EMPTY } from '@/copy'
import { useRuns, useSite, useSites } from '@/hooks/useCampa'
import { formatDateRange, formatDateTime } from '@/lib/format'

function SiteSummaryCard({
  site,
  latestRun,
  active,
  onActivate,
}: {
  site: SiteSummary
  latestRun?: import('@/api/types').RunSummary
  active: boolean
  onActivate: (siteId: string | null) => void
}) {
  const period = site.cache_date_range ?? site.satellite_period
  const periodLabel = formatDateRange(period)

  return (
    <article
      className="site-summary"
      onMouseEnter={() => onActivate(site.site_id)}
      onMouseLeave={() => onActivate(null)}
      onFocus={() => onActivate(site.site_id)}
      onBlur={() => onActivate(null)}
    >
      <GridDistortionFX
        geometry={site.boundary_geometry}
        active={active}
        className="site-summary__fx"
        label={`Boundary outline for ${site.site_name}`}
        caption={
          <>
            <span>Boundary outline</span>
            <span>{periodLabel ?? 'Period not recorded'}</span>
            <span>Source: site record</span>
          </>
        }
      />
      <div className="site-summary__body">
        <p className="eyebrow mono">{site.site_id}</p>
        <h3 className="site-summary__name">
          <Link to={`/sites/${site.site_id}`}>{site.site_name}</Link>
        </h3>
        <dl className="site-summary__facts">
          <div>
            <dt>Official status</dt>
            <dd>
              <SourceValue value={site.progress_status?.status} />
            </dd>
          </div>
          <div>
            <dt>Satellite evidence</dt>
            <dd>
              {latestRun
                ? RUN_STATUS[latestRun.status] ?? latestRun.status
                : SATELLITE_EVIDENCE_EMPTY}
            </dd>
          </div>
          <div>
            <dt>Acquisition period</dt>
            <dd>
              <SourceValue value={periodLabel} />
            </dd>
          </div>
          <div>
            <dt>Readiness</dt>
            <dd>
              <GradeBadge grade={site.readiness_grade} />
            </dd>
          </div>
        </dl>
      </div>
    </article>
  )
}

export function Overview() {
  const sitesQuery = useSites()
  const sites = sitesQuery.data ?? []
  const runsQuery = useRuns()
  const runs = runsQuery.data ?? []
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [hoveredCard, setHoveredCard] = useState<string | null>(null)

  const activeId = sites.some((site) => site.site_id === selectedId)
    ? selectedId
    : (sites[0]?.site_id ?? null)
  const activeSite = sites.find((site) => site.site_id === activeId) ?? null
  const detail = useSite(activeId ?? undefined)

  return (
    <PageTransition>
      <div className="page">
        <section className="overview-band" aria-labelledby="overview-title">
          <ParticlesFX height={260} className="overview-band__fx" />
          <div className="overview-band__panel">
            <p className="eyebrow">CAMPA site monitoring</p>
            <h1 id="overview-title" className="page__title">
              {OVERVIEW.title}
            </h1>
            <p className="page__lede">{OVERVIEW.lede}</p>
          </div>
        </section>

        {sites.length === 0 ? (
          <section className="section">
            <StatePanel
              eyebrow="Read-only registry"
              title={OVERVIEW.emptyTitle}
              actions={
                <Link className="btn" to="/sites">
                  Open CAMPA sites
                </Link>
              }
            >
              <p>{OVERVIEW.emptyBody}</p>
              <ol className="steps">
                {OVERVIEW.emptySteps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </StatePanel>
          </section>
        ) : (
          <>
            <section className="section" aria-labelledby="map-title">
              <div className="section__head">
                <h2 id="map-title" className="section__title">
                  {OVERVIEW.mapTitle}
                </h2>
                <span className="section__note">{OVERVIEW.mapNote}</span>
              </div>
              <div className="overview-map">
                <SiteMap
                  sites={sites}
                  selectedId={activeId}
                  onSelect={setSelectedId}
                  height={430}
                />
                <aside className="overview-map__side panel panel--raised" aria-live="polite">
                  {activeSite ? (
                    <>
                      <p className="eyebrow mono">{activeSite.site_id}</p>
                      <h3 className="overview-map__name">{activeSite.site_name}</h3>
                      <ReadinessChecklist
                        readiness={detail.data?.readiness}
                        loading={detail.isPending}
                      />
                    </>
                  ) : null}
                </aside>
              </div>
            </section>

            <section className="section" aria-labelledby="summaries-title">
              <div className="section__head">
                <h2 id="summaries-title" className="section__title">
                  {OVERVIEW.summariesTitle}
                </h2>
                <span className="section__note">
                  Official record first; satellite evidence remains empty until a run exists.
                </span>
              </div>
              <div className="site-summary-list">
                {sites.map((site) => (
                  <SiteSummaryCard
                    key={site.site_id}
                    site={site}
                    latestRun={runs.find((run) => run.site_id === site.site_id)}
                    active={hoveredCard === site.site_id}
                    onActivate={setHoveredCard}
                  />
                ))}
              </div>
            </section>
          </>
        )}

        <section className="section" aria-labelledby="runs-title">
          <div className="section__head">
            <h2 id="runs-title" className="section__title">
              {OVERVIEW.recentRunsTitle}
            </h2>
            <span className="section__note">{OVERVIEW.recentRunsNote}</span>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  {RUNS.columns.map((column) => (
                    <th key={column} scope="col">
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {runs.length === 0 ? (
                  <tr>
                    <td colSpan={RUNS.columns.length} className="data-table__empty">
                      {RUNS.empty}
                    </td>
                  </tr>
                ) : (
                  runs.slice(0, 8).map((run) => (
                    <tr key={run.run_id}>
                      <td className="mono">
                        <Link to={`/sites/${run.site_id}/runs/${run.run_id}`}>{run.run_id}</Link>
                      </td>
                      <td>{run.site_id}</td>
                      <td>{formatDateTime(run.created_at) ?? '—'}</td>
                      <td>{RUN_STATUS[run.status] ?? run.status}</td>
                      <td className="mono">{run.bundle_id ?? '—'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>

        <p className="disclaimer">{DISCLAIMER}</p>
      </div>
    </PageTransition>
  )
}
