import { NavLink } from 'react-router-dom'

import { APP_NAME, APP_SUBTITLE, NAV_ITEMS } from '@/copy'

import { SettingsControls } from './SettingsControls'

export function SideRail() {
  return (
    <aside className="rail">
      <div className="rail__brand">
        <p className="rail__name">{APP_NAME}</p>
        <p className="rail__subtitle">{APP_SUBTITLE}</p>
      </div>
      <nav aria-label="Primary" className="rail__nav">
        <ul>
          {NAV_ITEMS.map((item) => (
            <li key={item.to}>
              <NavLink
                to={item.to}
                end={item.to === '/'}
                className={({ isActive }) =>
                  ['rail__link', isActive ? 'rail__link--active' : ''].filter(Boolean).join(' ')
                }
              >
                <span>{item.label}</span>
                {item.phase ? <span className="rail__phase">Phase {item.phase}</span> : null}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <div className="rail__footer">
        <SettingsControls />
      </div>
    </aside>
  )
}
