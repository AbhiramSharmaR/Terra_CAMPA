import { REPLAY } from '@/copy'

/**
 * Persistent banner for a replay run. Replay is never presented as fresh; the
 * banner appears wherever a run id is shown and in the report pages.
 */
export function ReplayBanner({
  replayOf,
  className,
}: {
  replayOf?: string | null
  className?: string
}) {
  if (!replayOf) return null
  return (
    <div
      className={['replay-banner', className].filter(Boolean).join(' ')}
      role="status"
      data-testid="replay-banner"
    >
      <span className="replay-banner__tag">{REPLAY.label}</span>
      <span className="replay-banner__text">
        {REPLAY.line} · {REPLAY.sourcePrefix} <code>{replayOf}</code>
      </span>
    </div>
  )
}
