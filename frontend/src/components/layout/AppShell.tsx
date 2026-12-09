import { NavLink, Outlet } from 'react-router-dom'

import { hasFixture, useSites } from '@/hooks/useCampa'

import { ApiStatus } from './ApiStatus'
import { BootSplash } from './BootSplash'
import { ErrorScreen } from './ErrorScreen'
import { FixtureBanner } from './FixtureBanner'
import { SideRail } from './SideRail'

export function AppShell() {
  const sites = useSites()

  if (sites.isPending) return <BootSplash />
  if (sites.isError) {
    return (
      <ErrorScreen
        message={sites.error instanceof Error ? sites.error.message : undefined}
        onRetry={() => void sites.refetch()}
      />
    )
  }

  return (
    <div className="shell">
      <FixtureBanner visible={hasFixture(sites.data)} />
      <div className="shell__body">
        <SideRail />
        <div className="shell__content">
          <div className="topbar">
            <NavLink to="/preflight" className="topbar__link">
              Preflight
            </NavLink>
            <ApiStatus />
          </div>
          <main className="shell__main" id="main">
            <Outlet />
          </main>
        </div>
      </div>
    </div>
  )
}
