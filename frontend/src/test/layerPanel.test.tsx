import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { LayersResponse, PreviewRecord } from '@/api/workspace'
import { LayerPanel } from '@/components/workspace/LayerPanel'

function preview(overrides: Partial<PreviewRecord>): PreviewRecord {
  return {
    preview_id: 'p1',
    run_id: 'r1',
    source_artifact_id: 'a1',
    kind: 'true_colour',
    role: 'input',
    relative_path: 'previews/p1.png',
    url: '/api/v1/runs/r1/previews/p1.png',
    date: '2023-04-23',
    period: null,
    corners: [],
    legend: { type: 'categorical', stops: [{ value: 1, color: '#2f7d4f', label: 'Colour' }] },
    source_crs: 'EPSG:32643',
    source_resolution: 10,
    stretch: null,
    sha256: 'abc',
    png_sha256: 'def',
    source_path: 'cache/s2/a.tif',
    width: 100,
    height: 100,
    subtitle: null,
    ...overrides,
  }
}

const LAYERS: LayersResponse = {
  run_id: 'r1',
  available: true,
  status: 'ok',
  reason: null,
  dates: ['2023-04-23'],
  groups: [
    {
      role: 'input',
      label: 'Inputs (satellite imagery)',
      items: [
        preview({ preview_id: 'in1', kind: 'true_colour' }),
        preview({ preview_id: 'in2', kind: 'false_colour' }),
      ],
    },
    {
      role: 'output',
      label: 'Analysis outputs',
      items: [preview({ preview_id: 'out1', kind: 'ndvi', role: 'output', date: null, period: '2023' })],
    },
  ],
}

describe('layer panel', () => {
  it('lists only the returned layers, grouped by input and output', () => {
    render(<LayerPanel layers={LAYERS} activeId="in1" opacity={0.9} onSelect={vi.fn()} onOpacity={vi.fn()} />)
    expect(screen.getByText('Inputs (satellite imagery)')).toBeInTheDocument()
    expect(screen.getByText('Analysis outputs')).toBeInTheDocument()
    const items = screen.getAllByTestId('layer-item')
    expect(items).toHaveLength(3)
    expect(items.filter((item) => item.getAttribute('data-role') === 'input')).toHaveLength(2)
    expect(items.filter((item) => item.getAttribute('data-role') === 'output')).toHaveLength(1)
    // No layer outside the response is rendered.
    expect(screen.queryByText(/plot mask/i)).not.toBeInTheDocument()
  })

  it('renders an explicit unavailable state', () => {
    render(
      <LayerPanel
        layers={{ run_id: 'r1', available: false, status: 'not_produced', reason: 'no previews', groups: [], dates: [] }}
        activeId={null}
        opacity={0.9}
        onSelect={vi.fn()}
        onOpacity={vi.fn()}
      />,
    )
    expect(screen.getByText(/were not produced/i)).toBeInTheDocument()
    expect(screen.queryAllByTestId('layer-item')).toHaveLength(0)
  })
})