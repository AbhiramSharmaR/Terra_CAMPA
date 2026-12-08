import { useState } from 'react'

import { StatePanel } from '@/components/common/StatePanel'
import { BootSplash } from '@/components/layout/BootSplash'
import { DevChrome } from '@/components/layout/DevChrome'
import { ErrorScreen } from '@/components/layout/ErrorScreen'
import { NotFoundScreen } from '@/components/layout/NotFoundScreen'
import { DEV, OVERVIEW } from '@/copy'

type Mode = 'boot' | 'empty' | 'error' | 'notfound'

const MODES: Array<{ key: Mode; label: string }> = [
  { key: 'boot', label: 'Boot / loading' },
  { key: 'empty', label: 'Empty registry' },
  { key: 'error', label: 'API error' },
  { key: 'notfound', label: 'Not found' },
]

export function DevStates() {
  const [mode, setMode] = useState<Mode>('boot')

  return (
    <DevChrome>
      <div className="dev-page">
        <header className="dev-page__head">
          <div>
            <p className="eyebrow">Development</p>
            <h1 className="page__title">{DEV.statesTitle}</h1>
            <p className="page__lede">{DEV.statesLede}</p>
          </div>
          <div className="dev-tabs" role="tablist" aria-label="States">
            {MODES.map((item) => (
              <button
                key={item.key}
                type="button"
                role="tab"
                aria-selected={mode === item.key}
                className={mode === item.key ? 'is-active' : ''}
                onClick={() => setMode(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </header>

        <div className="dev-state">
          {mode === 'boot' ? <BootSplash /> : null}
          {mode === 'error' ? <ErrorScreen /> : null}
          {mode === 'notfound' ? <NotFoundScreen /> : null}
          {mode === 'empty' ? (
            <div className="page">
              <section className="section">
                <StatePanel eyebrow="Read-only registry" title={OVERVIEW.emptyTitle}>
                  <p>{OVERVIEW.emptyBody}</p>
                  <ol className="steps">
                    {OVERVIEW.emptySteps.map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                </StatePanel>
              </section>
            </div>
          ) : null}
        </div>
      </div>
    </DevChrome>
  )
}
