import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import type { RunSummary, SiteSummary } from '@/api/types'
import { EffectsProvider } from '@/context/EffectsContext'
import { ThemeProvider } from '@/context/ThemeContext'

const startMutate = vi.fn()

const sampleSite: SiteSummary = {
  site_id: 'DEV-EXAMPLE',
  site_name: 'Dev Example Site',
  state: null,
  district: null,
  division: null,
  range: null,
  work_type: null,
  activity_type: null,
  reported_work_year: null,
  plantation_date: null,
  reported_area_ha: null,
  progress_status: null,
  readiness_grade: 'C',
  readiness_reasons: [],
  satellite_period: null,
  cache_date_range: { start: '2022-01-01', end: '2023-04-30' },
  cache_status: 'ready',
  boundary_geometry: null,
  boundary_centroid: null,
  boundary_area_ha: null,
  boundary_valid: true,
  is_fixture: true,
  site_kind: 'example',
  display_name: 'Example plot A · 2022–2023',
  cache_path: 'data/audit/example',
  cache_key: '5e62bd9684316b7f113568b457e59950',
}

const runSummary: RunSummary = {
  run_id: '01M9CFTMNVTAVC3CJ3NT4TCMW1',
  site_id: 'DEV-EXAMPLE',
  status: 'running',
  created_at: '2026-12-09T00:00:00Z',
  finished_at: null,
  bundle_id: null,
  bundle_verified: null,
  verdict: null,
  is_fixture: true,
  is_replay: false,
  replay_of: null,
}

const completedRun: RunSummary = {
  ...runSummary,
  status: 'completed',
  bundle_id: 'bundle-1',
  bundle_verified: true,
}

vi.mock('@/hooks/useCampa', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/hooks/useCampa')>()
  return {
    ...actual,
    useSites: () => ({ data: [sampleSite], isPending: false, isError: false }),
    useStartRun: () => ({ mutate: startMutate, isPending: false, isError: false }),
    useMonitoring: () => ({ data: [], isPending: false, isError: false }),
    useRuns: () => ({ data: [completedRun], isPending: false }),
    useJob: () => ({ data: { status: 'running', steps: [] }, isError: false }),
    useRun: () => ({ data: { run: runSummary, is_replay: false }, isError: false }),
    useCancelRun: () => ({ mutate: vi.fn(), isPending: false }),
    useRunLog: () => ({ stdout: [], stderr: [] }),
  }
})

vi.mock('@/hooks/useWorkspace', () => ({
  useThumbnail: () => ({ data: { available: false } }),
}))

vi.mock('@/hooks/useManagement', () => ({
  useFallback: () => ({ data: { available: false } }),
  useStartReplay: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useRunReports: () => ({ data: { reports: [] } }),
  useConsolidatedReports: () => ({ data: { reports: [] } }),
  useGeneratePipelineReport: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
  useGenerateAssessmentReport: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
  useCreateConsolidatedReport: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}))

vi.mock('@/api/workspace', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/workspace')>()
  return {
    ...actual,
    thumbnailUrl: (siteId: string) => `/thumb/${siteId}`,
    reportUrl: (runId: string, reportId: string) => `/report/${runId}/${reportId}`,
  }
})

function Providers({ children }: { children: React.ReactNode }) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <EffectsProvider>{children}</EffectsProvider>
      </ThemeProvider>
    </QueryClientProvider>
  )
}

describe('site card', () => {
  it('shows the example chip (once), no CAMPA grade, and a Start analysis action', async () => {
    const { Sites } = await import('@/pages/Sites')
    const user = userEvent.setup()
    render(
      <Providers>
        <MemoryRouter>
          <Sites />
        </MemoryRouter>
      </Providers>,
    )
    expect(screen.getAllByTestId('example-plot-chip')).toHaveLength(1)
    expect(screen.queryByText(/· Demonstration-ready/)).toBeNull()
    expect(screen.getByText('Example plot A · 2022–2023')).toBeInTheDocument()
    startMutate.mockClear()
    await user.click(screen.getByRole('button', { name: 'Start analysis' }))
    expect(startMutate).toHaveBeenCalled()
  })
})

describe('reports layout', () => {
  it('lays out a main run column and a sticky consolidated aside', async () => {
    const { Reports } = await import('@/pages/Reports')
    const { container } = render(
      <Providers>
        <MemoryRouter>
          <Reports />
        </MemoryRouter>
      </Providers>,
    )
    expect(container.querySelector('.reports-grid')).not.toBeNull()
    expect(container.querySelector('.reports-grid__main')).not.toBeNull()
    expect(container.querySelector('.reports-grid__aside')).not.toBeNull()
    expect(container.querySelector('.builder-sticky')).not.toBeNull()
  })
})

describe('live run open workspace', () => {
  it('is disabled while the run is not completed', async () => {
    const { LiveRun } = await import('@/pages/LiveRun')
    render(
      <Providers>
        <MemoryRouter initialEntries={['/runs/01M9CFTMNVTAVC3CJ3NT4TCMW1/live']}>
          <Routes>
            <Route path="/runs/:runId/live" element={<LiveRun />} />
          </Routes>
        </MemoryRouter>
      </Providers>,
    )
    expect(screen.getByRole('button', { name: 'Open workspace' })).toBeDisabled()
  })
})
