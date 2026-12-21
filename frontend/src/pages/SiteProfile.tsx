import { Link, useParams } from 'react-router-dom'
import type { ReactNode } from 'react'
import { useState } from 'react'

import { thumbnailUrl } from '@/api/workspace'
import { GradeBadge } from '@/components/common/GradeBadge'
import { PageTransition } from '@/components/common/PageTransition'
import { SourceValue } from '@/components/common/SourceValue'
import { StatePanel } from '@/components/common/StatePanel'
import { GridDistortionFX } from '@/components/fx/GridDistortionFX'
import { SiteMapLazy as SiteMap } from '@/components/map/SiteMapLazy'
import { AcquisitionTimeline, type TimelineMark } from '@/components/site/AcquisitionTimeline'
import { DataReadiness } from '@/components/site/DataReadiness'
import { ExamplePlotChip } from '@/components/site/ExamplePlotChip'
import { ReadinessChecklist } from '@/components/site/ReadinessChecklist'
import {
  DISCLAIMER,
  EXAMPLE,
  FIELD_LABELS,
  NOT_AVAILABLE,
  RUN_STATUS,
  SITE_PROFILE,
} from '@/copy'
import { useSite, useSiteRuns } from '@/hooks/useCampa'
import { useThumbnail } from '@/hooks/useWorkspace'
import { formatDate, formatDateRange, formatDateTime, formatHectares } from '@/lib/format'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="field">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

export function SiteProfile() {
  const { siteId } = useParams<{ siteId: string }>()
  const detail = useSite(siteId)
  const runs = useSiteRuns(siteId)
  const thumbnail = useThumbnail(siteId)
  const [fxActive, setFxActive] = useState(false)

  if (detail.isPending) {
    return (
      <PageTransition>
        <div className="page">
          <p className="section__note">Reading the site record…</p>
        </div>
      </PageTransition>
    )
  }

  if (detail.isError || !detail.data) {
    const message =
      detail.error instanceof Error
        ? detail.error.message
        : 'The site record could not be loaded from the read-only API.'
    return (
      <PageTransition>
        <div className="page">
          <StatePanel
            eyebrow={siteId ?? 'CAMPA site'}
            title="Site record unavailable"
            actions={
              <Link className="btn" to="/sites">
                {SITE_PROFILE.backToSites}
              </Link>
            }
          >
            <p>{message}</p>
          </StatePanel>
        </div>
      </PageTransition>
    )
  }

  const {
    site,
    readiness,
    boundary,
    cache,
    config,
    is_fixture: isFixture,
    site_kind: siteKind,
    display_name: displayNameRaw,
    example,
  } = detail.data
  const isExample = siteKind === 'example'
  const displayName = displayNameRaw ?? site.site_name
  const documents = site.supporting_documents ?? []
  const limitations = site.limitations ?? []
  const period = cache?.date_range ?? site.satellite_period
  const periodLabel = formatDateRange(period)
  const sensors =
    cache?.manifest?.sources
      ?.map((source) => source.name)
      .filter(Boolean)
      .join(', ') || NOT_AVAILABLE
  const sourceLine =
    site.source_url ?? site.boundary_file.original_filename ?? site.boundary_file.path

  const marks: TimelineMark[] = [
    {
      label: SITE_PROFILE.registrationLabel,
      date: site.registration_date,
      kind: 'registration',
    },
    {
      label: SITE_PROFILE.plantationLabel,
      date: site.plantation_date,
      kind: 'plantation',
    },
    {
      label: SITE_PROFILE.completionLabel,
      date: site.completion_date,
      kind: 'completion',
    },
  ]

  const mapSite = {
    site_id: site.site_id,
    site_name: displayName,
    site_kind: siteKind,
    display_name: displayName,
    accent_color: detail.data.accent_color ?? null,
    state: site.state,
    district: site.district,
    division: site.division,
    range: site.range,
    work_type: site.work_type,
    activity_type: site.activity_type,
    reported_work_year: site.reported_work_year,
    plantation_date: site.plantation_date,
    reported_area_ha: site.reported_area_ha,
    progress_status: site.progress_status,
    readiness_grade: readiness.grade,
    readiness_reasons: readiness.reasons,
    satellite_period: site.satellite_period,
    cache_date_range: cache?.date_range ?? null,
    cache_status: cache?.status ?? null,
    boundary_geometry: boundary?.geometry ?? null,
    boundary_centroid: boundary?.centroid_lonlat ?? null,
    boundary_area_ha: boundary?.area_ha_projected ?? null,
    boundary_valid: boundary?.geometry_valid ?? null,
    is_fixture: isFixture,
  }

  return (
    <PageTransition>
      <div className="page">
        <Link className="back-link" to="/sites">
          ← {SITE_PROFILE.backToSites}
        </Link>

        <header
          className="profile-head"
          onMouseEnter={() => setFxActive(true)}
          onMouseLeave={() => setFxActive(false)}
          onFocus={() => setFxActive(true)}
          onBlur={() => setFxActive(false)}
        >
          <div className="profile-head__text">
            {isExample ? (
              <ExamplePlotChip />
            ) : (
              <p className="eyebrow mono">{site.site_id}</p>
            )}
            <h1 className="page__title">{displayName}</h1>
            <div className="row">
              {isExample ? null : <GradeBadge grade={readiness.grade} />}
              {isFixture && !isExample ? <span className="badge badge--B">Fixture</span> : null}
              {isExample ? (
                <span className="section__note">{site.site_name}</span>
              ) : (
                <span className="section__note">
                  <SourceValue value={site.state} /> · <SourceValue value={site.district} />
                </span>
              )}
              <Link className="btn btn--solid" to={`/sites/${site.site_id}/run`}>
                Run analysis
              </Link>
            </div>
          </div>
          <GridDistortionFX
            geometry={boundary?.geometry}
            imageSrc={
              thumbnail.data?.available && siteId ? thumbnailUrl(siteId) : undefined
            }
            active={fxActive}
            className="profile-head__fx"
            label={`Boundary outline for ${displayName}`}
            caption={
              thumbnail.data?.available ? (
                <>
                  <span>Sensor: {thumbnail.data.sensor}</span>
                  <span>{thumbnail.data.date}</span>
                  <span>Source: prepared cache</span>
                </>
              ) : (
                <>
                  <span>Sensor: {sensors}</span>
                  <span>{periodLabel ?? NOT_AVAILABLE}</span>
                  <span>Source: {sourceLine}</span>
                </>
              )
            }
          />
        </header>

        <section className="section" aria-labelledby="profile-fields">
          <div className="section__head">
            <h2 id="profile-fields" className="section__title">
              {isExample ? EXAMPLE.aboutTitle : SITE_PROFILE.profileTitle}
            </h2>
            <span className="section__note">
              {isExample ? EXAMPLE.aboutBody : SITE_PROFILE.profileNote}
            </span>
          </div>
          {isExample && example ? (
            <div className="example-panel" data-testid="example-panel">
              <DataReadiness facts={example} />
              <details className="campa-collapse" data-testid="campa-collapse">
                <summary>{EXAMPLE.campaLine}</summary>
                <p>{EXAMPLE.campaCollapsed}</p>
              </details>
            </div>
          ) : (
          <div className="profile-grid">
            <dl className="fields">
              <Field label={FIELD_LABELS.site_id}>
                <span className="mono">{site.site_id}</span>
              </Field>
              <Field label={FIELD_LABELS.site_name}>{site.site_name}</Field>
              <Field label={FIELD_LABELS.state}>
                <SourceValue value={site.state} />
              </Field>
              <Field label={FIELD_LABELS.district}>
                <SourceValue value={site.district} />
              </Field>
              <Field label={FIELD_LABELS.division}>
                <SourceValue value={site.division} />
              </Field>
              <Field label={FIELD_LABELS.range}>
                <SourceValue value={site.range} />
              </Field>
              <Field label={FIELD_LABELS.work_type}>
                <SourceValue value={site.work_type} />
              </Field>
              <Field label={FIELD_LABELS.fca_project_id}>
                <SourceValue value={site.fca_project_id} />
              </Field>
              <Field label={FIELD_LABELS.activity_type}>
                <SourceValue value={site.activity_type} />
              </Field>
              <Field label={FIELD_LABELS.reported_work_year}>
                <SourceValue value={site.reported_work_year} />
              </Field>
              <Field label={FIELD_LABELS.registration_date}>
                <SourceValue value={formatDate(site.registration_date)} />
              </Field>
              <Field label={FIELD_LABELS.plantation_date}>
                <SourceValue value={formatDate(site.plantation_date)} />
              </Field>
              <Field label={FIELD_LABELS.completion_date}>
                <SourceValue value={formatDate(site.completion_date)} />
              </Field>
              <Field label={FIELD_LABELS.reported_area_ha}>
                <SourceValue value={formatHectares(site.reported_area_ha)} />
                {site.reported_area_source_value ? (
                  <span className="field__note">{site.reported_area_source_value}</span>
                ) : null}
              </Field>
              <Field label={FIELD_LABELS.boundary_file}>
                <span className="mono">{site.boundary_file.path}</span>
                <span className="field__note">
                  {site.boundary_file.original_filename ?? NOT_AVAILABLE} ·{' '}
                  {site.boundary_file.format ?? 'format not recorded'}
                </span>
                <span className="field__note mono">
                  sha256:{site.boundary_file.checksum}
                </span>
              </Field>
              <Field label={FIELD_LABELS.progress_status}>
                <SourceValue value={site.progress_status?.status} />
                {site.progress_status?.date ? (
                  <span className="field__note">Recorded {formatDate(site.progress_status.date)}</span>
                ) : null}
              </Field>
              <Field label={FIELD_LABELS.satellite_period}>
                <SourceValue value={formatDateRange(site.satellite_period)} />
              </Field>
              <Field label={FIELD_LABELS.readiness_grade}>
                {site.readiness_grade ? (
                  <GradeBadge grade={site.readiness_grade} />
                ) : (
                  <SourceValue value={null} />
                )}
                {site.readiness_explanation ? (
                  <span className="field__note">{site.readiness_explanation}</span>
                ) : null}
              </Field>
              <Field label={FIELD_LABELS.source_url}>
                {site.source_url ? (
                  <a href={site.source_url} rel="noreferrer noopener" target="_blank">
                    {site.source_url}
                  </a>
                ) : (
                  <SourceValue value={null} />
                )}
              </Field>
              <Field label={FIELD_LABELS.retrieved_date}>
                <SourceValue value={formatDate(site.retrieved_date)} />
              </Field>
            </dl>

            <aside className="profile-side">
              <h3 className="section__title">{SITE_PROFILE.readinessTitle}</h3>
              <ReadinessChecklist readiness={readiness} />
              {config ? (
                <p className="section__note mono">
                  config.yaml · plot_id {config.plot_id ?? NOT_AVAILABLE} · sha256 {config.sha256.slice(0, 12)}…
                </p>
              ) : null}
            </aside>
          </div>
          )}
        </section>

        <section className="section" aria-labelledby="timeline-title">
          <div className="section__head">
            <h2 id="timeline-title" className="section__title">
              {SITE_PROFILE.timelineTitle}
            </h2>
            <span className="section__note">{SITE_PROFILE.timelineNote}</span>
          </div>
          <AcquisitionTimeline period={period} marks={marks} />
        </section>

        <section className="section" aria-labelledby="boundary-title">
          <div className="section__head">
            <h2 id="boundary-title" className="section__title">
              {SITE_PROFILE.mapTitle}
            </h2>
            <span className="section__note">
              {boundary?.crs_projected ?? 'Local UTM projection'} · scale bar in metres
            </span>
          </div>
          <SiteMap sites={[mapSite]} selectedId={site.site_id} height={460} showScaleBar />
          <div className="boundary-notes">
            <p>{SITE_PROFILE.crsNote}</p>
            <p>
              <span className="eyebrow">{SITE_PROFILE.boundarySource}</span>{' '}
              <span className="mono">{boundary?.path ?? site.boundary_file.path}</span>
              {boundary?.checksum_ok === false ? (
                <span className="boundary-notes__warn">Checksum does not match the record.</span>
              ) : null}
            </p>
            <p className="mono">
              Projected area {formatHectares(boundary?.area_ha_projected) ?? NOT_AVAILABLE} · geodesic{' '}
              {formatHectares(boundary?.area_ha_geodesic) ?? NOT_AVAILABLE} · reported{' '}
              {formatHectares(site.reported_area_ha) ?? NOT_AVAILABLE}
            </p>
            <p>
              <span className="eyebrow">{SITE_PROFILE.sourceLine}</span>{' '}
              {sourceLine}
              {site.retrieved_date ? ` · ${SITE_PROFILE.retrievedLine} ${formatDate(site.retrieved_date)}` : ''}
            </p>
          </div>
        </section>

        <section className="section" aria-labelledby="documents-title">
          <div className="section__head">
            <h2 id="documents-title" className="section__title">
              {SITE_PROFILE.documentsTitle}
            </h2>
          </div>
          {documents.length ? (
            <ul className="documents">
              {documents.map((document, index) => (
                <li key={`${document.title ?? 'document'}-${index}`}>
                  <span>{document.title ?? NOT_AVAILABLE}</span>
                  <span className="mono">
                    {document.document_type ?? 'type not recorded'}
                    {document.retrieved_date ? ` · retrieved ${formatDate(document.retrieved_date)}` : ''}
                  </span>
                  {document.url ? (
                    <a href={document.url} rel="noreferrer noopener" target="_blank">
                      {document.url}
                    </a>
                  ) : (
                    <SourceValue value={null} />
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <SourceValue value={null} />
          )}
        </section>

        <section className="section" aria-labelledby="limitations-title">
          <div className="section__head">
            <h2 id="limitations-title" className="section__title">
              {SITE_PROFILE.limitationsTitle}
            </h2>
          </div>
          {limitations.length ? (
            <ul className="limitations">
              {limitations.map((limitation) => (
                <li key={limitation}>{limitation}</li>
              ))}
            </ul>
          ) : (
            <SourceValue value={null} />
          )}
        </section>

        <section className="section" aria-labelledby="site-runs-title">
          <div className="section__head">
            <h2 id="site-runs-title" className="section__title">
              Runs
            </h2>
            <span className="section__note">
              Every run is run-scoped; open one to inspect its stages, verdict and artifacts.
            </span>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Run</th>
                  <th scope="col">Requested</th>
                  <th scope="col">Status</th>
                  <th scope="col">Bundle</th>
                </tr>
              </thead>
              <tbody>
                {(runs.data ?? []).length === 0 ? (
                  <tr>
                    <td colSpan={4} className="data-table__empty">
                      No runs have been created for this site.
                    </td>
                  </tr>
                ) : (
                  (runs.data ?? []).map((run) => (
                    <tr key={run.run_id}>
                      <td className="mono">
                        <Link to={`/sites/${site.site_id}/runs/${run.run_id}`}>{run.run_id}</Link>
                      </td>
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
