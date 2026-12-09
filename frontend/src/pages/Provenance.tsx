import { useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { type Artifact, type RunSummary } from '@/api/types'
import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { HashChain } from '@/components/provenance/HashChain'
import { ReplayBanner } from '@/components/run/ReplayBanner'
import { useEffects } from '@/context/EffectsContext'
import { PROVENANCE } from '@/copy'
import { useRun, useRunArtifacts, useRuns, useSite } from '@/hooks/useCampa'
import { useProvenance, useVerifyProvenance } from '@/hooks/useManagement'
import { formatDateTime } from '@/lib/format'

function VirtualInputList({ items }: { items: Artifact[] }) {
  const [filter, setFilter] = useState('')
  const [scrollTop, setScrollTop] = useState(0)
  const rowHeight = 26
  const containerHeight = 320
  const ref = useRef<HTMLDivElement>(null)
  const filtered = useMemo(
    () => items.filter((item) => item.path.toLowerCase().includes(filter.toLowerCase())),
    [items, filter],
  )
  const start = Math.max(0, Math.floor(scrollTop / rowHeight) - 4)
  const visible = filtered.slice(start, start + Math.ceil(containerHeight / rowHeight) + 8)

  return (
    <div className="virtual-list">
      <input
        type="search"
        className="virtual-list__filter"
        placeholder={PROVENANCE.filterInputs}
        value={filter}
        onChange={(event) => setFilter(event.target.value)}
      />
      <div
        className="virtual-list__scroll"
        style={{ height: containerHeight }}
        ref={ref}
        onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
        data-testid="input-raster-list"
      >
        <div style={{ height: filtered.length * rowHeight, position: 'relative' }}>
          {visible.map((item, index) => (
            <p
              key={item.id}
              className="virtual-list__row mono xs"
              style={{ position: 'absolute', top: (start + index) * rowHeight, height: rowHeight }}
            >
              {item.path}
            </p>
          ))}
        </div>
      </div>
      <p className="muted xs">
        {filtered.length} input raster(s){filter ? ` matching “${filter}”` : ''}.
      </p>
    </div>
  )
}

function RasterMetaTable({ artifacts }: { artifacts: Artifact[] }) {
  const rasters = artifacts.filter((artifact) => artifact.meta && artifact.kind !== 'input_raster')
  if (rasters.length === 0) return <p className="muted small">No analysis raster metadata is indexed.</p>
  return (
    <div className="table-scroll">
      <table className="data-table">
        <thead>
          <tr>
            <th>Raster</th>
            <th>CRS</th>
            <th>Size</th>
            <th>Resolution</th>
            <th>Bands</th>
            <th>NoData</th>
          </tr>
        </thead>
        <tbody>
          {rasters.slice(0, 40).map((artifact) => {
            const meta = (artifact.meta ?? {}) as Record<string, unknown>
            const descriptions = (meta.descriptions as string[] | undefined) ?? []
            return (
              <tr key={artifact.id}>
                <td className="mono xs">{artifact.path.split('/').slice(-1)[0]}</td>
                <td>{String(meta.crs ?? '—')}</td>
                <td>
                  {meta.width ? `${meta.width}×${meta.height}` : '—'}
                </td>
                <td>{meta.resolution_m ? `${meta.resolution_m} m` : '—'}</td>
                <td className="xs">{descriptions.join(', ') || '—'}</td>
                <td>{meta.nodata === null ? 'none' : String(meta.nodata ?? '—')}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function RunProvenance({ runId }: { runId: string }) {
  const { reduceEffects } = useEffects()
  const provenance = useProvenance(runId)
  const verify = useVerifyProvenance(runId)
  const artifacts = useRunArtifacts(runId)
  const run = useRun(runId)
  const site = useSite(run.data?.run.site_id)
  const [showJson, setShowJson] = useState(false)

  if (provenance.isPending) return <StatePanel title="Loading provenance" />
  if (provenance.isError || !provenance.data)
    return (
      <StatePanel title="Provenance unavailable">
        <p>This run could not be read.</p>
      </StatePanel>
    )

  const data = provenance.data
  const inputs = (artifacts.data?.inputs ?? []).slice()
  const documents = site.data?.site.supporting_documents ?? []

  return (
    <>
      <ReplayBanner replayOf={run.data?.is_replay ? run.data.run.replay_of : null} />
      <section className="panel">
        <header className="panel__head">
          <h2 className="panel__title">{PROVENANCE.chainTitle}</h2>
          <button
            type="button"
            className="btn btn--small"
            disabled={verify.isPending}
            onClick={() => verify.mutate()}
          >
            {verify.isPending ? PROVENANCE.verifying : PROVENANCE.verifyNow}
          </button>
        </header>
        <p className="muted small">{PROVENANCE.chainNote}</p>
        {data.available ? (
          <HashChain nodes={data.chain} results={verify.data?.results ?? null} reduceEffects={reduceEffects} />
        ) : (
          <p className="muted small">{PROVENANCE.bundleMissing}</p>
        )}
        {verify.isError ? <p className="muted small">{verify.error.message}</p> : null}
      </section>

      {data.environment ? (
        <section className="panel">
          <h2 className="panel__title">{PROVENANCE.environmentTitle}</h2>
          <table className="data-table">
            <tbody>
              {Object.entries(data.environment).map(([key, value]) => (
                <tr key={key}>
                  <th>{key}</th>
                  <td className="mono xs">{String(value ?? '—')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ) : null}

      <section className="panel">
        <h2 className="panel__title">{PROVENANCE.provenanceJsonTitle}</h2>
        <button type="button" className="btn btn--ghost btn--small" onClick={() => setShowJson((v) => !v)}>
          {showJson ? 'Hide' : 'Show'} provenance.json
        </button>
        {showJson ? (
          <pre className="json-view" data-testid="provenance-json">
            {JSON.stringify(data.provenance, null, 2)}
          </pre>
        ) : null}
      </section>

      <section className="panel">
        <h2 className="panel__title">{PROVENANCE.inputsTitle}</h2>
        <VirtualInputList items={inputs} />
      </section>

      <section className="panel">
        <h2 className="panel__title">{PROVENANCE.rasterTitle}</h2>
        <RasterMetaTable artifacts={artifacts.data?.artifacts ?? []} />
      </section>

      <section className="panel">
        <h2 className="panel__title">{PROVENANCE.documentsTitle}</h2>
        {documents.length ? (
          <ul className="doc-list">
            {documents.map((doc, index) => (
              <li key={`${doc.url ?? doc.title ?? 'doc'}-${index}`}>
                <a href={doc.url ?? '#'}>{doc.title ?? doc.document_type ?? 'Document'}</a>
                {doc.retrieved_date ? <span className="muted xs"> · retrieved {doc.retrieved_date}</span> : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted small">No supporting documents are recorded for this site.</p>
        )}
      </section>
    </>
  )
}

function ProvenanceIndex() {
  const runs = useRuns()
  const completed = (runs.data ?? []).filter((run: RunSummary) => run.status === 'completed')
  return (
    <section className="panel">
      <h2 className="panel__title">Choose a run</h2>
      {completed.length === 0 ? (
        <p className="muted small">No completed runs yet.</p>
      ) : (
        <ul className="run-picker">
          {completed.map((run) => (
            <li key={run.run_id}>
              <Link to={`/runs/${run.run_id}/provenance`}>
                <span className="mono small">{run.run_id}</span>
                <span className="muted xs"> · {run.site_id}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export function Provenance() {
  const { runId } = useParams()
  return (
    <PageTransition>
      <div className="page">
        <header className="page__head">
          <h1 className="page__title">{PROVENANCE.title}</h1>
          <p className="page__lede">{PROVENANCE.lede}</p>
        </header>
        {runId ? <RunProvenance runId={runId} /> : <ProvenanceIndex />}
      </div>
    </PageTransition>
  )
}
