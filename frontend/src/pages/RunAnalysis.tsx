import { Link, useNavigate, useParams } from 'react-router-dom'

import { PageTransition } from '@/components/common/PageTransition'
import { SourceValue } from '@/components/common/SourceValue'
import { StatePanel } from '@/components/common/StatePanel'
import { RUN_ANALYSIS, RUN_STATUS } from '@/copy'
import { useSite, useSiteRuns, useStartRun } from '@/hooks/useCampa'
import { formatDateTime } from '@/lib/format'

export function RunAnalysis() {
  const { siteId } = useParams<{ siteId: string }>()
  const navigate = useNavigate()
  const detail = useSite(siteId)
  const runs = useSiteRuns(siteId)
  const start = useStartRun(siteId ?? '')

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
                All CAMPA sites
              </Link>
            }
          >
            <p>{message}</p>
          </StatePanel>
        </div>
      </PageTransition>
    )
  }

  const { site, pipeline, is_fixture: isFixture } = detail.data
  const available = Boolean(pipeline?.available)
  const steps = pipeline?.steps ?? []

  const onStart = () => {
    start.mutate(undefined, {
      onSuccess: (run) => {
        navigate(`/runs/${run.run_id}/live`)
      },
    })
  }

  return (
    <PageTransition>
      <div className="page">
        <Link className="back-link" to={`/sites/${site.site_id}`}>
          ← {site.site_name}
        </Link>

        <header className="page__head">
          <div>
            <p className="eyebrow mono">{site.site_id}</p>
            <h1 className="page__title">{RUN_ANALYSIS.title}</h1>
            <p className="page__lede">{RUN_ANALYSIS.lede}</p>
          </div>
          {isFixture ? <span className="badge badge--B">Fixture</span> : null}
        </header>

        <div className="run-layout">
          <section className="section" aria-labelledby="run-setup-title">
            <div className="section__head">
              <h2 id="run-setup-title" className="section__title">
                {RUN_ANALYSIS.cacheTitle}
              </h2>
            </div>
            <dl className="run-facts">
              <div>
                <dt>{RUN_ANALYSIS.sourceLine}</dt>
                <dd className="mono">
                  <SourceValue value={pipeline?.source_dir} />
                </dd>
              </div>
              <div>
                <dt>{RUN_ANALYSIS.plotLine}</dt>
                <dd className="mono">
                  <SourceValue value={pipeline?.plot_id} />
                </dd>
              </div>
              <div>
                <dt>{RUN_ANALYSIS.expectedCacheLine}</dt>
                <dd className="mono">
                  <SourceValue value={pipeline?.expected_cache_key} />
                </dd>
              </div>
            </dl>
            <p className="section__note">{RUN_ANALYSIS.isolationNote}</p>

            {available ? (
              <div className="run-start">
                <button
                  type="button"
                  className="btn btn--solid"
                  onClick={onStart}
                  disabled={start.isPending}
                >
                  {start.isPending ? RUN_ANALYSIS.starting : RUN_ANALYSIS.startAction}
                </button>
              </div>
            ) : (
              <StatePanel title={RUN_ANALYSIS.blockedTitle} eyebrow={site.site_id}>
                <p>{RUN_ANALYSIS.blockedNote}</p>
                <ul className="reasons">
                  {(pipeline?.blocked_reasons?.length
                    ? pipeline.blocked_reasons
                    : [RUN_ANALYSIS.noPipeline]
                  ).map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              </StatePanel>
            )}

            {start.isError ? (
              <div className="run-error" role="alert">
                <p className="eyebrow">Run refused</p>
                <p>{start.error instanceof Error ? start.error.message : 'The run could not be created.'}</p>
              </div>
            ) : null}
          </section>

          <section className="section" aria-labelledby="run-stages-title">
            <div className="section__head">
              <h2 id="run-stages-title" className="section__title">
                {RUN_ANALYSIS.stagesTitle}
              </h2>
              <span className="section__note">{RUN_ANALYSIS.stagesNote}</span>
            </div>
            <ol className="stage-preview">
              {steps.map((step, index) => (
                <li key={`${step.stage}-${index}`}>
                  <span className="stage-preview__num mono">{index + 1}</span>
                  <div>
                    <p className="stage-preview__stage mono">{step.stage}</p>
                    {step.blueprint_stages && step.blueprint_stages.length > 0 ? (
                      <p className="stage-preview__blueprint">
                        {step.blueprint_stages.join(' · ')}
                      </p>
                    ) : null}
                  </div>
                </li>
              ))}
            </ol>
          </section>
        </div>

        <section className="section" aria-labelledby="site-runs-title">
          <div className="section__head">
            <h2 id="site-runs-title" className="section__title">
              {RUN_ANALYSIS.recentRunsTitle}
            </h2>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Run</th>
                  <th scope="col">Requested</th>
                  <th scope="col">Status</th>
                  <th scope="col">Output</th>
                </tr>
              </thead>
              <tbody>
                {(runs.data ?? []).length === 0 ? (
                  <tr>
                    <td colSpan={4} className="data-table__empty">
                      {RUN_ANALYSIS.recentRunsEmpty}
                    </td>
                  </tr>
                ) : (
                  (runs.data ?? []).map((run) => (
                    <tr key={run.run_id}>
                      <td className="mono">{run.run_id}</td>
                      <td>{formatDateTime(run.created_at) ?? '—'}</td>
                      <td>{RUN_STATUS[run.status] ?? run.status}</td>
                      <td>
                        <Link to={`/sites/${site.site_id}/runs/${run.run_id}`}>Open</Link>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </PageTransition>
  )
}
