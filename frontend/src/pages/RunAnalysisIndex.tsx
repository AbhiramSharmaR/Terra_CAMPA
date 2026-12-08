import { Link } from 'react-router-dom'

import { GradeBadge } from '@/components/common/GradeBadge'
import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { RUN_ANALYSIS } from '@/copy'
import { useSites } from '@/hooks/useCampa'

export function RunAnalysisIndex() {
  const sites = useSites()
  const rows = sites.data ?? []

  return (
    <PageTransition>
      <div className="page">
        <header className="page__head">
          <div>
            <p className="eyebrow">Run Analysis</p>
            <h1 className="page__title">{RUN_ANALYSIS.title}</h1>
            <p className="page__lede">{RUN_ANALYSIS.lede}</p>
          </div>
        </header>

        <section className="section">
          {rows.length === 0 ? (
            <StatePanel title="No CAMPA sites are registered" eyebrow="Read-only registry">
              <p>Add a site record under data/campa_sites to start a run.</p>
            </StatePanel>
          ) : (
            <ul className="run-site-list">
              {rows.map((site) => (
                <li key={site.site_id} className="run-site panel panel--raised">
                  <div className="run-site__body">
                    <p className="eyebrow mono">{site.site_id}</p>
                    <h2 className="run-site__name">{site.site_name}</h2>
                    <div className="row">
                      <GradeBadge grade={site.readiness_grade} />
                      {site.is_fixture ? <span className="badge badge--B">Fixture</span> : null}
                    </div>
                  </div>
                  <Link className="btn btn--solid" to={`/sites/${site.site_id}/run`}>
                    {RUN_ANALYSIS.title}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </PageTransition>
  )
}
