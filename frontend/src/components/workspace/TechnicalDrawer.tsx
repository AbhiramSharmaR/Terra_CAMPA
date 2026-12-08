import { useState } from 'react'

import { apiUrl } from '@/api/client'
import type { Artifact } from '@/api/types'
import type { VerdictPayload, VerdictResponse } from '@/api/workspace'

type Props = {
  runId: string
  bundleId?: string | null
  artifacts: Artifact[]
  inputs: Artifact[]
  verdictResponse: VerdictResponse | undefined
}

export function TechnicalDrawer({ runId, bundleId, artifacts, inputs, verdictResponse }: Props) {
  const [open, setOpen] = useState(false)
  const verdict: VerdictPayload | undefined = verdictResponse?.verdict
  const allArtifacts = [...artifacts, ...inputs]

  return (
    <>
      <button type="button" className="btn btn--ghost btn--small" onClick={() => setOpen(true)} data-testid="open-drawer">
        Technical details
      </button>
      {open ? (
        <div className="drawer-backdrop" role="presentation" onClick={() => setOpen(false)}>
          <aside
            className="drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Technical details"
            data-testid="technical-drawer"
            onClick={(event) => event.stopPropagation()}
          >
            <header className="drawer__head">
              <h2 className="panel__title">Technical details</h2>
              <button type="button" className="btn btn--ghost btn--small" onClick={() => setOpen(false)}>
                Close
              </button>
            </header>

            <dl className="drawer__meta">
              <dt>Pipeline output code</dt>
              <dd className="mono" data-testid="drawer-code">
                {verdict?.state ?? '—'}
              </dd>
              <dt>Pipeline headline</dt>
              <dd data-testid="drawer-headline">{verdict?.headline ?? '—'}</dd>
              <dt>Bundle ID</dt>
              <dd className="mono">{bundleId ?? '—'}</dd>
              <dt>Confidence label</dt>
              <dd className="mono">{verdict?.confidence_label ?? '—'}</dd>
            </dl>

            <h3 className="panel__subtitle">Raw verdict JSON</h3>
            <pre className="drawer__json" data-testid="drawer-raw">
              <code>{verdict ? JSON.stringify(verdict, null, 2) : verdictResponse?.reason ?? 'No verdict'}</code>
            </pre>

            <h3 className="panel__subtitle">Artifacts</h3>
            <table className="table table--dense">
              <thead>
                <tr>
                  <th>Role</th>
                  <th>Kind</th>
                  <th>Path</th>
                  <th>Bytes</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {allArtifacts.map((artifact) => (
                  <tr key={artifact.id}>
                    <td>{artifact.role === 'input' ? 'Input' : 'Output'}</td>
                    <td>{artifact.kind}</td>
                    <td className="mono small">{artifact.path}</td>
                    <td className="mono small">{artifact.size.toLocaleString()}</td>
                    <td>
                      <a className="small" href={apiUrl(`/api/v1/runs/${runId}/artifacts/${artifact.id}`)}>
                        Open
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </aside>
        </div>
      ) : null}
    </>
  )
}