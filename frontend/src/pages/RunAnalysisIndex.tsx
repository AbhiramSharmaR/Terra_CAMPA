import { useState } from 'react'
import { Link } from 'react-router-dom'

import type { SiteSummary } from '@/api/types'
import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { ExamplePlotChip } from '@/components/site/ExamplePlotChip'
import { RUN_ANALYSIS } from '@/copy'
import { useSites } from '@/hooks/useCampa'

function CacheKey({ value }: { value: string }) {
  const [copied, setCopied] = useState(false)
  const short = value.slice(0, 16)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }
  return (
    <span className="cache-key">
      <code className="mono">{short}…</code>
      <button type="button" className="btn btn--ghost btn--small" onClick={() => void copy()}>
        {copied ? 'Copied' : 'Copy'}
      </button>
    </span>
  )
}

function SiteRow({ site }: { site: SiteSummary }) {
  const isExample = site.site_kind === 'example'
  const displayName = site.display_name ?? site.site_name
  return (
    <li className="run-site panel panel--raised" data-site-kind={site.site_kind}>
      <div className="run-site__body">
        {isExample ? (
          <ExamplePlotChip />
        ) : (
          <p className="eyebrow mono">{site.site_id}</p>
        )}
        <h2 className="run-site__name">{displayName}</h2>
        <dl className="run-site__cache">
          <div>
            <dt>{RUN_ANALYSIS.sourceLine}</dt>
            <dd className="mono">{site.cache_path ?? 'Not resolved'}</dd>
          </div>
          <div>
            <dt>Cache key</dt>
            <dd>
              {site.cache_key ? (
                <CacheKey value={site.cache_key} />
              ) : (
                <span className="mono">Not recorded</span>
              )}
            </dd>
          </div>
        </dl>
      </div>
      <Link className="btn btn--solid" to={`/sites/${site.site_id}/run`}>
        {RUN_ANALYSIS.title}
      </Link>
    </li>
  )
}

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
                <SiteRow key={site.site_id} site={site} />
              ))}
            </ul>
          )}
        </section>
      </div>
    </PageTransition>
  )
}
