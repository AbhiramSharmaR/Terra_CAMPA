import { useEffect, useMemo, useState } from 'react'

import type { ProvenanceChainNode, VerifyResult } from '@/api/workspace'
import { PROVENANCE } from '@/copy'

type NodeStatus = 'idle' | 'verified' | 'failed'

export function shortHash(hash?: string | null): string {
  if (!hash) return '—'
  return `${hash.slice(0, 10)}…`
}

/**
 * Statuses only ever come from real verification results.  A passing bundle
 * verification transitively covers the boundary, cache, config and analysis
 * nodes because those hashes are inside the bundle's own chain.
 */
export function chainStatuses(
  nodes: ProvenanceChainNode[],
  results: VerifyResult[] | null,
): Record<string, NodeStatus> {
  const statuses: Record<string, NodeStatus> = {}
  if (!results) {
    for (const node of nodes) statuses[node.id] = 'idle'
    return statuses
  }
  const bundle = results.find((result) => result.node === 'bundle')
  const bundlePass = bundle?.status === 'pass'
  for (const node of nodes) {
    if (node.id.startsWith('report:')) {
      const reportResult = results.find((result) => result.node === 'report')
      statuses[node.id] = reportResult ? (reportResult.status === 'pass' ? 'verified' : 'failed') : 'idle'
    } else if (node.id === 'bundle') {
      statuses[node.id] = bundle ? (bundlePass ? 'verified' : 'failed') : 'idle'
    } else {
      // Covered by the bundle hash chain.
      statuses[node.id] = bundlePass ? 'verified' : 'idle'
    }
  }
  return statuses
}

export function HashChain({
  nodes,
  results,
  reduceEffects,
}: {
  nodes: ProvenanceChainNode[]
  results: VerifyResult[] | null
  reduceEffects: boolean
}) {
  const statuses = useMemo(() => chainStatuses(nodes, results), [nodes, results])
  const [revealed, setRevealed] = useState(nodes.length)
  const [copied, setCopied] = useState<string | null>(null)

  useEffect(() => {
    if (!results) {
      setRevealed(nodes.length)
      return
    }
    if (reduceEffects) {
      setRevealed(nodes.length)
      return
    }
    setRevealed(0)
    let index = 0
    const timer = window.setInterval(() => {
      index += 1
      setRevealed(index)
      if (index >= nodes.length) window.clearInterval(timer)
    }, 220)
    return () => window.clearInterval(timer)
  }, [results, reduceEffects, nodes.length])

  const animate = Boolean(results) && !reduceEffects
  const failureIndex = results
    ? nodes.findIndex((node) => statuses[node.id] === 'failed')
    : -1

  const copy = async (value: string, id: string) => {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(id)
      window.setTimeout(() => setCopied(null), 1500)
    } catch {
      setCopied(null)
    }
  }

  return (
    <div className={['chain', animate ? 'chain--animate' : ''].filter(Boolean).join(' ')}>
      {nodes.map((node, index) => {
        const status = statuses[node.id]
        const beforeFailure = failureIndex === -1 || index <= failureIndex
        const visible = !animate || index < revealed
        return (
          <div
            key={node.id}
            className={[
              'chain__node',
              `chain__node--${status}`,
              beforeFailure ? '' : 'chain__node--muted',
            ]
              .filter(Boolean)
              .join(' ')}
            data-testid="chain-node"
            data-status={visible ? status : 'revealing'}
          >
            <div className="chain__link" aria-hidden="true" />
            <div className="chain__card">
              <p className="chain__label">{node.label}</p>
              <button
                type="button"
                className="chain__hash mono"
                onClick={() => void copy(node.hash ?? '', node.id)}
                title="Copy full hash"
              >
                {copied === node.id ? PROVENANCE.copied : shortHash(node.hash)}
              </button>
              <p className="chain__covers muted xs">
                {PROVENANCE.covers}: {node.covers}
              </p>
              <p className="chain__status small">
                {status === 'verified' ? PROVENANCE.verified : status === 'failed' ? PROVENANCE.failed : PROVENANCE.idle}
              </p>
            </div>
          </div>
        )
      })}
      {failureIndex !== -1 ? (
        <p className="chain__error" role="alert" data-testid="chain-error">
          {PROVENANCE.failed} at {nodes[failureIndex].label}.
          {results?.find((result) => result.node === 'bundle')?.output
            ? ` ${results.find((result) => result.node === 'bundle')?.output}`
            : ''}
        </p>
      ) : null}
    </div>
  )
}
