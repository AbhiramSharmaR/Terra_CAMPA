import { Link, useParams } from 'react-router-dom'

import { PageTransition } from '@/components/common/PageTransition'
import { SourceValue } from '@/components/common/SourceValue'
import { StatePanel } from '@/components/common/StatePanel'
import { ReplayBanner } from '@/components/run/ReplayBanner'
import { StageRail } from '@/components/run/StageRail'
import { API_BASE } from '@/api/client'
import { ASSESSMENT_DISCLAIMER } from '@/copy/assessment'
import { RUN_DETAIL, RUN_STATUS } from '@/copy'
import { useRun, useSite } from '@/hooks/useCampa'
import { formatDateTime, formatCount } from '@/lib/format'

function artifactHref(runId: string, id: string): string {
  return `${API_BASE}/api/v1/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(id)}`
}

export function RunDetail() {
  const { siteId, runId } = useParams<{ siteId: string; runId: string }>()
  const detail = useRun(runId)
  const site = useSite(siteId)

  if (detail.isPending) {
    return (
      <PageTransition>
        <div className="page">
          <p className="section__note">Reading the run…</p>
        </div>
      </PageTransition>
    )
  }

  if (detail.isError || !detail.data) {
    const message =
      detail.error instanceof Error
        ? detail.error.message
        : 'The run could not be loaded from the read-only API.'
    return (
      <PageTransition>
        <div className="page">
          <StatePanel
            eyebrow={runId ?? 'Run'}
            title="Run unavailable"
            actions={
              <Link className="btn" to={`/sites/${siteId}`}>
                {RUN_DETAIL.backToSite}
              </Link>
            }
          >
            <p>{message}</p>
          </StatePanel>
        </div>
      </PageTransition>
    )
  }

  const { run, job, verdict, bundle_id: bundleId, bundle_verified: bundleVerified } =
    detail.data
  const artifacts = detail.data.artifacts ?? []
  const steps = job.steps ?? []
  const status = RUN_STATUS[run.status] ?? run.status
  const cacheCheck = job.source_cache_unchanged

  return (
    <PageTransition>
      <div className="page page--wide">
        <ReplayBanner replayOf={detail.data.is_replay ? detail.data.replay_of : null} />
        <Link className="back-link" to={`/sites/${siteId}`}>
          ← {site.data?.site.site_name ?? RUN_DETAIL.backToSite}
        </Link>

        <header className="page__head">
          <div>
            <p className="eyebrow mono">{run.site_id} · {run.run_id}</p>
            <h1 className="page__title">{RUN_DETAIL.title}</h1>
            <p className="page__lede">
              {status}
              {job.started_at ? ` · started ${formatDateTime(job.started_at)}` : ''}
              {job.finished_at ? ` · finished ${formatDateTime(job.finished_at)}` : ''}
            </p>
          </div>
          <div className="run-head__actions">
            <Link className="btn" to={`/runs/${run.run_id}/live`}>
              {RUN_DETAIL.backToLive}
            </Link>
            <Link className="btn btn--solid" to={`/sites/${run.site_id}/run`}>
              Run again
            </Link>
          </div>
        </header>

        <div className="run-detail-grid">
          <section className="section" aria-labelledby="run-verdict">
            <div className="section__head">
              <h2 id="run-verdict" className="section__title">
                {RUN_DETAIL.verdictTitle}
              </h2>
            </div>
            {verdict ? (
              <div className="verdict-card">
                <p className="verdict-card__state mono">{verdict.state}</p>
                {verdict.headline ? <p>{verdict.headline}</p> : null}
                <p className="section__note">
                  Confidence:{' '}
                  {verdict.confidence === null || verdict.confidence === undefined
                    ? verdict.confidence_label ?? 'not applicable'
                    : verdict.confidence.toFixed(3)}
                </p>
                <p className="section__note">{ASSESSMENT_DISCLAIMER}</p>
              </div>
            ) : (
              <SourceValue value={null} />
            )}
          </section>

          <section className="section" aria-labelledby="run-provenance">
            <div className="section__head">
              <h2 id="run-provenance" className="section__title">
                {RUN_DETAIL.provenanceTitle}
              </h2>
            </div>
            <dl className="run-facts">
              <div>
                <dt>Bundle</dt>
                <dd className="mono">
                  <SourceValue value={bundleId} />
                </dd>
              </div>
              <div>
                <dt>Bundle verification</dt>
                <dd>
                  {bundleVerified === true
                    ? 'Verified by the pipeline'
                    : bundleVerified === false
                      ? 'Not verified'
                      : 'Pending'}
                </dd>
              </div>
              <div>
                <dt>{RUN_DETAIL.cacheCheckTitle}</dt>
                <dd>
                  {cacheCheck === true
                    ? RUN_DETAIL.cacheCheckOk
                    : cacheCheck === false
                      ? RUN_DETAIL.cacheCheckChanged
                      : RUN_DETAIL.cacheCheckUnknown}
                </dd>
              </div>
              <div>
                <dt>Workspace</dt>
                <dd className="mono">{detail.data.workspace}</dd>
              </div>
            </dl>
          </section>
        </div>

        <section className="section" aria-labelledby="run-stages">
          <div className="section__head">
            <h2 id="run-stages" className="section__title">
              {RUN_DETAIL.stagesTitle}
            </h2>
          </div>
          <StageRail steps={steps} />
        </section>

        <section className="section" aria-labelledby="run-artifacts">
          <div className="section__head">
            <h2 id="run-artifacts" className="section__title">
              {RUN_DETAIL.artifactsTitle}
            </h2>
            <span className="section__note">{RUN_DETAIL.artifactsNote}</span>
          </div>
          {artifacts.length === 0 ? (
            <p className="section__note">{RUN_DETAIL.artifactsEmpty}</p>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Kind</th>
                    <th scope="col">Path</th>
                    <th scope="col">Size</th>
                    <th scope="col">SHA-256</th>
                    <th scope="col" />
                  </tr>
                </thead>
                <tbody>
                  {artifacts.map((artifact) => (
                    <tr key={artifact.id}>
                      <td className="mono">{artifact.kind}</td>
                      <td className="mono">{artifact.path}</td>
                      <td>{formatCount(artifact.size)} B</td>
                      <td className="mono">{artifact.sha256.slice(0, 16)}…</td>
                      <td>
                        <a href={artifactHref(run.run_id, artifact.id)} target="_blank" rel="noreferrer noopener">
                          {RUN_DETAIL.download}
                        </a>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </PageTransition>
  )
}
