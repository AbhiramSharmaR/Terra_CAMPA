import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { ProvenanceChainNode, ReportRecord, VerifyResult } from '@/api/workspace'
import { HashChain, chainStatuses, shortHash } from '@/components/provenance/HashChain'
import { ReplayBanner } from '@/components/run/ReplayBanner'
import { ScanWipe } from '@/components/workspace/ScanWipe'
import { verificationLabel } from '@/pages/Reports'
import { overallLabel } from '@/pages/Preflight'

const NODES: ProvenanceChainNode[] = [
  { id: 'boundary', label: 'Boundary file', hash: 'a'.repeat(64), covers: 'boundary' },
  { id: 'source_cache', label: 'Source cache', hash: 'b'.repeat(64), covers: 'cache' },
  { id: 'config', label: 'Config', hash: 'c'.repeat(64), covers: 'config' },
  { id: 'analysis', label: 'Analysis', hash: 'd'.repeat(64), covers: 'analysis' },
  { id: 'bundle', label: 'Bundle', hash: 'e'.repeat(64), covers: 'bundle' },
  { id: 'report:geocam-assessment', label: 'Report', hash: 'f'.repeat(64), covers: 'report' },
]

const PASS_RESULTS: VerifyResult[] = [
  { node: 'bundle', status: 'pass', output: 'PASS: bundle is consistent.' },
  { node: 'report', status: 'pass', problems: [] },
]

describe('hash chain', () => {
  it('shows idle statuses and no animation before any results', () => {
    const { container } = render(<HashChain nodes={NODES} results={null} reduceEffects={false} />)
    expect(container.querySelector('.chain--animate')).toBeNull()
    for (const node of screen.getAllByTestId('chain-node')) {
      expect(node.getAttribute('data-status')).toBe('idle')
    }
  })

  it('lights up only from returned results', () => {
    const { container } = render(<HashChain nodes={NODES} results={PASS_RESULTS} reduceEffects={false} />)
    expect(container.querySelector('.chain--animate')).not.toBeNull()
    expect(chainStatuses(NODES, PASS_RESULTS).bundle).toBe('verified')
    expect(chainStatuses(NODES, PASS_RESULTS)['report:geocam-assessment']).toBe('verified')
    expect(chainStatuses(NODES, null).bundle).toBe('idle')
  })

  it('stops the chain in error colour when verification does not pass', () => {
    const failed: VerifyResult[] = [{ node: 'bundle', status: 'fail', output: 'bundle hash mismatch' }]
    const statuses = chainStatuses(NODES, failed)
    expect(statuses.bundle).toBe('failed')
    expect(statuses.analysis).toBe('idle')
    render(<HashChain nodes={NODES} results={failed} reduceEffects />)
    expect(screen.getByTestId('chain-error')).toBeInTheDocument()
  })

  it('disables the animation under Reduce effects', () => {
    const { container } = render(<HashChain nodes={NODES} results={PASS_RESULTS} reduceEffects />)
    expect(container.querySelector('.chain--animate')).toBeNull()
  })

  it('shortens hashes', () => {
    expect(shortHash('a'.repeat(64))).toBe('aaaaaaaaaa…')
    expect(shortHash(null)).toBe('—')
  })
})

describe('replay banner', () => {
  it('renders only for a replay and names the source run', () => {
    const { rerender } = render(<ReplayBanner replayOf={null} />)
    expect(screen.queryByTestId('replay-banner')).toBeNull()
    rerender(<ReplayBanner replayOf="01ARZ3NDEKTSV4RRFFQ69G5FAV" />)
    const banner = screen.getByTestId('replay-banner')
    expect(banner).toHaveTextContent('REPLAY')
    expect(banner).toHaveTextContent('not a fresh run')
    expect(banner).toHaveTextContent('01ARZ3NDEKTSV4RRFFQ69G5FAV')
  })
})

describe('scan wipe', () => {
  it('is absent when inactive and present when active', () => {
    const { rerender } = render(<ScanWipe active={false} />)
    expect(screen.queryByTestId('scan-wipe')).toBeNull()
    rerender(<ScanWipe active />)
    expect(screen.getByTestId('scan-wipe')).toBeInTheDocument()
  })
})

describe('preflight overall state', () => {
  it('labels each overall state', () => {
    expect(overallLabel('ready')).toBe('Ready for demo')
    expect(overallLabel('attention')).toBe('Needs attention')
    expect(overallLabel('blocked')).toBe('Blocked')
  })
})

describe('report screen states', () => {
  const base: ReportRecord = {
    report_id: 'pipeline-x',
    type: 'pipeline',
    label: 'Pipeline report',
    status: 'generated',
    path: 'x',
    sha256: 'a'.repeat(64),
    generated_utc: '2026-12-01T00:00:00Z',
    verification: { status: 'pass', problems: [] },
    run_ids: ['r'],
  }
  it('summarises verification states', () => {
    expect(verificationLabel(base)).toBe('Verified')
    expect(verificationLabel({ ...base, verification: { status: 'fail', problems: ['x'] } })).toBe(
      'Verification did not pass',
    )
    expect(verificationLabel({ ...base, status: 'html_only' })).toContain('HTML only')
    expect(verificationLabel({ ...base, verification: { status: 'not_applicable', problems: [] } })).toBe(
      'Not applicable',
    )
  })
})
