import { useState } from 'react'

import { API_BASE } from '@/api/client'
import { FaultyTerminalFX } from '@/components/fx/FaultyTerminalFX'
import { APP_NAME, ERROR } from '@/copy'

type Props = {
  message?: string
  onRetry?: () => void
}

const COMMANDS: { label: string; command: string }[] = [
  {
    label: 'Windows PowerShell',
    command:
      'cd <repository-root>\n' +
      'backend\\.venv\\Scripts\\python.exe backend\\scripts\\run_api.py --host 127.0.0.1 --port 8000',
  },
  {
    label: 'Windows cmd',
    command:
      'cd /d <repository-root>\n' +
      'backend\\.venv\\Scripts\\python.exe backend\\scripts\\run_api.py --host 127.0.0.1 --port 8000',
  },
]

function CommandBlock({ label, command }: { label: string; command: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(command)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }
  return (
    <div className="error-command">
      <div className="error-command__head">
        <span>{label}</span>
        <button type="button" className="btn btn--ghost btn--small" onClick={copy}>
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="error-command__code">
        <code>{command}</code>
      </pre>
    </div>
  )
}

export function ErrorScreen({ message, onRetry }: Props) {
  const tried = API_BASE || `${window.location.origin}/api/v1`
  return (
    <div className="full-screen" data-testid="error-screen">
      <FaultyTerminalFX height="100vh">
        <div className="fx-terminal__panel">
          <p className="eyebrow">{APP_NAME}</p>
          <h1 className="state-panel__title">{ERROR.title}</h1>
          <p className="state-panel__body">{ERROR.body}</p>
          <p className="mono state-panel__detail" data-testid="error-url">
            API URL tried: {tried}
          </p>
          {message ? <p className="mono state-panel__detail">{message}</p> : null}
          <p className="state-panel__body">
            Start the API from the repository root in either shell, then retry:
          </p>
          <div className="error-commands">
            {COMMANDS.map((entry) => (
              <CommandBlock key={entry.label} label={entry.label} command={entry.command} />
            ))}
          </div>
          <div className="state-panel__actions">
            <button
              type="button"
              className="btn btn--solid"
              onClick={onRetry ?? (() => window.location.reload())}
            >
              {ERROR.action}
            </button>
          </div>
        </div>
      </FaultyTerminalFX>
    </div>
  )
}