import { Suspense, lazy } from 'react'
import { Route, Routes } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { NotFoundScreen } from '@/components/layout/NotFoundScreen'
import { NAV_ITEMS } from '@/copy'
import { DevFx } from '@/pages/DevFx'
import { DevStates } from '@/pages/DevStates'
import { LiveRun } from '@/pages/LiveRun'
import { Overview } from '@/pages/Overview'
import { Preflight } from '@/pages/Preflight'
import { Provenance } from '@/pages/Provenance'
import { Reports } from '@/pages/Reports'
import { RunAnalysis } from '@/pages/RunAnalysis'
import { RunAnalysisIndex } from '@/pages/RunAnalysisIndex'
import { RunDetail } from '@/pages/RunDetail'
import { SiteProfile } from '@/pages/SiteProfile'
import { Sites } from '@/pages/Sites'
import { Unbuilt } from '@/pages/Unbuilt'

// MapLibre and the monitoring workspace are code-split into a lazy route chunk.
const Workspace = lazy(() =>
  import('@/pages/Workspace').then((module) => ({ default: module.Workspace })),
)

function WorkspaceRoute() {
  return (
    <Suspense
      fallback={
        <div className="workspace">
          <div className="skeleton">
            <div className="skeleton__line" />
            <div className="skeleton__line" />
            <div className="skeleton__line" />
          </div>
        </div>
      }
    >
      <Workspace />
    </Suspense>
  )
}

function navItem(label: string) {
  const item = NAV_ITEMS.find((entry) => entry.label === label)
  if (!item) throw new Error(`Unknown navigation item: ${label}`)
  return item
}

export function App() {
  return (
    <Routes>
      <Route path="/dev/fx" element={<DevFx />} />
      <Route path="/dev/states" element={<DevStates />} />
      <Route element={<AppShell />}>
        <Route index element={<Overview />} />
        <Route path="sites" element={<Sites />} />
        <Route path="sites/:siteId" element={<SiteProfile />} />
        <Route path="sites/:siteId/run" element={<RunAnalysis />} />
        <Route path="sites/:siteId/runs/:runId" element={<WorkspaceRoute />} />
        <Route path="runs/:runId/detail" element={<RunDetail />} />
        <Route path="runs/:runId/live" element={<LiveRun />} />
        <Route path="runs/:runId/provenance" element={<Provenance />} />
        <Route path="monitoring" element={<Unbuilt item={navItem('Site Monitoring')} />} />
        <Route path="run-analysis" element={<RunAnalysisIndex />} />
        <Route path="reports" element={<Reports />} />
        <Route path="provenance" element={<Provenance />} />
        <Route path="data-provenance" element={<Provenance />} />
        <Route path="preflight" element={<Preflight />} />
      </Route>
      <Route path="*" element={<NotFoundScreen />} />
    </Routes>
  )
}
