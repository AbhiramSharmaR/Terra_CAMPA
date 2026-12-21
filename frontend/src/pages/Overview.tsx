import { useState } from 'react'
import { Link } from 'react-router-dom'

import type { RunSummary, SiteSummary } from '@/api/types'
import { thumbnailUrl } from '@/api/workspace'
import { PageTransition } from '@/components/common/PageTransition'
import { SourceValue } from '@/components/common/SourceValue'
import { StatePanel } from '@/components/common/StatePanel'
import { GridDistortionFX } from '@/components/fx/GridDistortionFX'
import { SiteMapLazy as SiteMap } from '@/components/map/SiteMapLazy'
import { ExamplePlotChip } from '@/components/site/ExamplePlotChip'
import { ReadinessChecklist } from '@/components/site/ReadinessChecklist'
import { DISCLAIMER, OVERVIEW, RUNS, RUN_STATUS, SATELLITE_EVIDENCE_EMPTY } from '@/copy'
import { useRuns, useSite, useSites } from '@/hooks/useCampa'
import { useThumbnail } from '@/hooks/useWorkspace'
import { formatDateRange, formatDateTime } from '@/lib/format'

function SiteSummaryCard({
  site,
  latestRun,
  active,
  onActivate,
}: {
  site: SiteSummary
  latestRun?: RunSummary
  active: boolean
  onActivate: (siteId: string | null) => void
}) {
  const period = site.cache_date_range ?? site.satellite_period
  const periodLabel = formatDateRange(period)
  const isExample = site.site_kind === 'example'
  const displayName = site.display_name ?? site.site_name
  const thumbnail = useThumbnail(site.site_id)
  const meta = thumbnail.data

  return (
    <article
      className="site-summary"
      data-site-kind={site.site_kind}
      onMouseEnter={() => onActivate(site.site_id)}
      onMouseLeave={() => onActivate(null)}
      onFocus={() => onActivate(site.site_id)}
      onBlur={() => onActivate(null)}
    >
      <GridDistortionFX
        geometry={site.boundary_geometry}
        imageSrc={meta?.available ? thumbnailUrl(site.site_id) : undefined}
        active={active}
        className="site-summary__fx"
        label={`Boundary outline for ${displayName}`}
        caption={
          meta?.available ? (
            <>
              <span>{meta.resolution_m ? `${meta.resolution_m} m pixels` : 'Prepared cache'}</span>
              <span>{meta.coverage_km ? `${meta.coverage_km} km across` : meta.date}</span>
            </>
          ) : (
            <>
              <span>Boundary outline</span>
              <span>{periodLabel ?? 'Period not recorded'}</span>
              <span>Source: site record</span>
            </>
          )
        }
      />
      <div className="site-summary__body">
        {isExample ? (
          <ExamplePlotChip />
        ) : (
          <p className="eyebrow mono">{site.site_id}</p>
        )}
        <h3 className="site-summary__name">
          <Link to={`/sites/${site.site_id}`}>{displayName}</Link>
        </h3>
        <dl className="site-summary__facts">
          <div>
            <dt>Official status</dt>
            <dd>
              {isExample ? (
                <span className="muted">Demonstration plot</span>
              ) : (
                <SourceValue value={site.progress_status?.status} />
              )}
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
              {isExample ? (
                <span className="muted">Coverage only</span>
              ) : (
                <span className={`badge badge--${site.readiness_grade}`}>
                  {site.readiness_grade}
                </span>
              )}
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
  const activeThumbnail = useThumbnail(activeId ?? undefined)

  return (
    <PageTransition>
      <div className="page">
        <header className="page__head">
          <div>
            <p className="eyebrow">CAMPA site monitoring</p>
            <h1 className="page__title">{OVERVIEW.title}</h1>
            <p className="page__lede">{OVERVIEW.lede}</p>
          </div>
        </header>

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
                      {activeSite.site_kind === 'example' ? (
                        <ExamplePlotChip />
                      ) : (
                        <p className="eyebrow mono">{activeSite.site_id}</p>
                      )}
                      <h3 className="overview-map__name">
                        {activeSite.display_name ?? activeSite.site_name}
                      </h3>
                      {activeThumbnail.data?.available && activeId ? (
                        <figure className="overview-map__inset">
                          <img
                            src={thumbnailUrl(activeId)}
                            alt={`Prepared cache thumbnail for ${activeSite.display_name ?? activeSite.site_name}`}
                          />
                          <figcaption>
                            {activeThumbnail.data.resolution_m ?? 10} m pixels
                            {activeThumbnail.data.coverage_km
                              ? ` · ${activeThumbnail.data.coverage_km} km across`
                              : ''}
                          </figcaption>
                        </figure>
                      ) : null}
                      {activeSite.site_kind === 'example' && activeSite.example ? (
                        <ul className="checklist">
                          {(activeSite.example.readiness_checks ?? []).map((check) => (
                            <li
                              key={check.key}
                              className="checklist__item"
                              data-passed={check.passed}
                            >
                              <span className="checklist__mark">
                                {check.passed ? 'Met' : 'Not met'}
                              </span>
                              <span className="checklist__text">
                                <span className="checklist__label">{check.label}</span>
                              </span>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <ReadinessChecklist
                          readiness={detail.data?.readiness}
                          loading={detail.isPending}
                        />
                      )}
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
