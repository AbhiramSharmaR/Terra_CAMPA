import { NavLink, Link } from 'react-router-dom'
import type { ReactNode } from 'react'

import { APP_NAME } from '@/copy'

import { SettingsControls } from './SettingsControls'

export function DevChrome({ children }: { children: ReactNode }) {
  return (
    <div className="dev">
      <header className="dev__bar">
        <Link className="dev__back" to="/">
          ← {APP_NAME}
        </Link>
        <nav className="dev__nav" aria-label="Development">
          <NavLink to="/dev/fx" className={({ isActive }) => (isActive ? 'is-active' : '')}>
            FX laboratory
          </NavLink>
          <NavLink to="/dev/states" className={({ isActive }) => (isActive ? 'is-active' : '')}>
            Application states
          </NavLink>
        </nav>
        <SettingsControls />
      </header>
      <main className="dev__main">{children}</main>
    </div>
  )
}
