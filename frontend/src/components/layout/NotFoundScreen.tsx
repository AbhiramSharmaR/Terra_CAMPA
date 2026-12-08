import { Link } from 'react-router-dom'

import { FaultyTerminalFX } from '@/components/fx/FaultyTerminalFX'
import { APP_NAME, NOT_FOUND } from '@/copy'

export function NotFoundScreen() {
  return (
    <div className="full-screen" data-testid="not-found-screen">
      <FaultyTerminalFX height="100vh">
        <div className="fx-terminal__panel">
          <p className="eyebrow">{APP_NAME}</p>
          <h1 className="state-panel__title">{NOT_FOUND.title}</h1>
          <p className="state-panel__body">{NOT_FOUND.body}</p>
          <div className="state-panel__actions">
            <Link className="btn btn--solid" to="/">
              {NOT_FOUND.action}
            </Link>
          </div>
        </div>
      </FaultyTerminalFX>
    </div>
  )
}
