import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import type { SiteSummary } from '@/api/types'
import { thumbnailUrl } from '@/api/workspace'
import { GradeBadge } from '@/components/common/GradeBadge'
import { PageTransition } from '@/components/common/PageTransition'
import { SourceValue } from '@/components/common/SourceValue'
import { StatePanel } from '@/components/common/StatePanel'
import { GridDistortionFX } from '@/components/fx/GridDistortionFX'
import { ExamplePlotChip } from '@/components/site/ExamplePlotChip'
import { SITES } from '@/copy'
import { useStartRun, useSites } from '@/hooks/useCampa'
import { useThumbnail } from '@/hooks/useWorkspace'
import { formatDateRange, formatHectares } from '@/lib/format'

function SiteCard({
  site,
  active,
  onActivate,
}: {
  site: SiteSummary
  active: boolean
  onActivate: (siteId: string | null) => void
}) {
  const navigate = useNavigate()
  const period = formatDateRange(site.cache_date_range ?? site.satellite_period)
  const thumbnail = useThumbnail(site.site_id)
  const meta = thumbnail.data
  const start = useStartRun(site.site_id)
  const isExample = site.site_kind === 'example'
  const displayName = site.display_name ?? site.site_name

  const openProfile = () => navigate(`/sites/${site.site_id}`)
  const onStart = () => {
    start.mutate(undefined, {
      onSuccess: (run) => navigate(`/runs/${run.run_id}/live`),
    })
  }

  return (
    <article
      className="site-card panel panel--raised"
      data-testid="site-card"
      data-site-kind={site.site_kind}
      tabIndex={0}
      role="button"
      aria-label={`Open site profile for ${displayName}`}
      onClick={openProfile}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          openProfile()
        }
      }}
      onMouseEnter={() => onActivate(site.site_id)}
      onMouseLeave={() => onActivate(null)}
      onFocus={() => onActivate(site.site_id)}
      onBlur={() => onActivate(null)}
    >
      <GridDistortionFX
        geometry={site.boundary_geometry}
        imageSrc={meta?.available ? thumbnailUrl(site.site_id) : undefined}
        active={active}
        className="site-card__fx fx-grid--thumb"
        label={`Boundary outline for ${displayName}`}
        caption={
          meta?.available ? (
            <>
              <span>{meta.resolution_m ? `${meta.resolution_m} m pixels` : meta.sensor}</span>
              <span>{meta.coverage_km ? `${meta.coverage_km} km across` : meta.date}</span>
              <span>Source: prepared cache</span>
            </>
          ) : (
            <>
              <span>Boundary outline</span>
              <span>{period ?? 'Period not recorded'}</span>
            </>
          )
        }
      />
      <div className="site-card__body">
        <div className="site-card__title-row">
          {isExample ? (
            <ExamplePlotChip />
          ) : (
            <p className="eyebrow mono">{site.site_id}</p>
          )}
          {isExample ? null : <GradeBadge grade={site.readiness_grade} />}
        </div>
        <h2 className="site-card__name">
          <Link
            to={`/sites/${site.site_id}`}
            onClick={(event) => event.stopPropagation()}
          >
            {displayName}
          </Link>
        </h2>
        {isExample ? (
          <dl className="site-card__facts">
            <div>
              <dt>Imagery window</dt>
              <dd>{period ?? 'Not recorded'}</dd>
            </div>
            <div>
              <dt>Cache</dt>
              <dd>
                <SourceValue value={site.cache_status} />
              </dd>
            </div>
          </dl>
        ) : (
          <dl className="site-card__facts">
            <div>
              <dt>State / district</dt>
              <dd>
                <SourceValue value={site.state} /> / <SourceValue value={site.district} />
              </dd>
            </div>
            <div>
              <dt>Work type</dt>
              <dd>
                <SourceValue value={site.work_type} />
              </dd>
            </div>
            <div>
              <dt>Reported work year</dt>
              <dd>
                <SourceValue value={site.reported_work_year} />
              </dd>
            </div>
            <div>
              <dt>Reported area</dt>
              <dd>
                <SourceValue value={formatHectares(site.reported_area_ha)} />
              </dd>
            </div>
          </dl>
        )}
        <div className="site-card__actions">
          <button
            type="button"
            className="btn btn--solid"
            disabled={start.isPending}
            onClick={(event) => {
              event.stopPropagation()
              onStart()
            }}
          >
            {start.isPending ? 'Creating run…' : SITES.startAnalysis}
          </button>
          <Link
            className="btn"
            to={`/sites/${site.site_id}`}
            onClick={(event) => event.stopPropagation()}
          >
            {SITES.openProfile}
          </Link>
        </div>
        {start.isError ? (
          <p className="site-card__error" role="alert">
            {start.error instanceof Error ? start.error.message : 'The run could not be created.'}
          </p>
        ) : null}
      </div>
    </article>
  )
}

export function Sites() {
  const sitesQuery = useSites()
  const sites = sitesQuery.data ?? []
  const [hovered, setHovered] = useState<string | null>(null)

  return (
    <PageTransition>
      <div className="page">
        <header className="page__head">
          <div>
            <p className="eyebrow">Catalogue</p>
            <h1 className="page__title">{SITES.title}</h1>
            <p className="page__lede">{SITES.lede}</p>
          </div>
        </header>

        <section className="section">
          {sites.length === 0 ? (
            <StatePanel title={SITES.empty} eyebrow="Read-only registry">
              <p>Add a site record under data/campa_sites to populate the catalogue.</p>
            </StatePanel>
          ) : (
            <div className="site-card-list">
              {sites.map((site) => (
                <SiteCard
                  key={site.site_id}
                  site={site}
                  active={hovered === site.site_id}
                  onActivate={setHovered}
                />
              ))}
            </div>
          )}
        </section>
      </div>
    </PageTransition>
  )
}
