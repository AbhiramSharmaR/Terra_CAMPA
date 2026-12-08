import { useState } from 'react'
import { Link } from 'react-router-dom'

import type { SiteSummary } from '@/api/types'
import { thumbnailUrl } from '@/api/workspace'
import { GradeBadge } from '@/components/common/GradeBadge'
import { PageTransition } from '@/components/common/PageTransition'
import { SourceValue } from '@/components/common/SourceValue'
import { StatePanel } from '@/components/common/StatePanel'
import { GridDistortionFX } from '@/components/fx/GridDistortionFX'
import { SITES } from '@/copy'
import { useSites } from '@/hooks/useCampa'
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
  const period = formatDateRange(site.cache_date_range ?? site.satellite_period)
  const thumbnail = useThumbnail(site.site_id)
  const meta = thumbnail.data
  return (
    <article
      className="site-card panel panel--raised"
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
        label={`Boundary outline for ${site.site_name}`}
        caption={
          meta?.available ? (
            <>
              <span>{meta.sensor}</span>
              <span>{meta.date}</span>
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
          <p className="eyebrow mono">{site.site_id}</p>
          <GradeBadge grade={site.readiness_grade} />
        </div>
        <h2 className="site-card__name">
          <Link to={`/sites/${site.site_id}`}>{site.site_name}</Link>
        </h2>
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
        <div className="site-card__actions">
          <Link className="site-card__open" to={`/sites/${site.site_id}`}>
            {SITES.openProfile} →
          </Link>
          <Link className="site-card__run" to={`/sites/${site.site_id}/run`}>
            Run analysis
          </Link>
        </div>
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
