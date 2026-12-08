import { API_BASE } from '@/api/client'
import { useHealth } from '@/hooks/useCampa'

export type ApiDotState = 'ok' | 'disabled' | 'down' | 'unknown'

export const API_DOT_LABEL: Record<ApiDotState, string> = {
  ok: 'API connected',
  disabled: 'API connected · runs disabled',
  down: 'API unreachable',
  unknown: 'Checking API…',
}

/**
 * Pure presentational dot. `state` is derived from `/health`:
 * green = connected, amber = connected but runs disabled, red = unreachable.
 */
export function ApiStatusDot({
  state,
  reason,
  url,
  onRetry,
}: {
  state: ApiDotState
  reason?: string | null
  url?: string
  onRetry?: () => void
}) {
  const title = [
    API_DOT_LABEL[state],
    url ? `API: ${url}` : null,
    reason ? `Reason: ${reason}` : null,
  ]
    .filter(Boolean)
    .join('\n')
  return (
    <button
      type="button"
      className="api-status"
      data-testid="api-status"
      data-state={state}
      title={title}
      aria-label={title}
      onClick={onRetry}
    >
      <span className="api-status__dot" aria-hidden="true" />
      <span className="api-status__label">{API_DOT_LABEL[state]}</span>
    </button>
  )
}

export function ApiStatus() {
  const health = useHealth()
  const url = API_BASE || `${window.location.origin}/api/v1`
  let state: ApiDotState = 'unknown'
  if (health.isError) state = 'down'
  else if (health.isSuccess) state = health.data.runs_enabled === false ? 'disabled' : 'ok'
  return (
    <ApiStatusDot
      state={state}
      reason={health.data?.runs_disabled_reason ?? null}
      url={url}
      onRetry={() => void health.refetch()}
    />
  )
}