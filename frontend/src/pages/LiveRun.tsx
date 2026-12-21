import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { ReplayBanner } from '@/components/run/ReplayBanner'
import { RunTerminal } from '@/components/run/RunTerminal'
import { StageRail } from '@/components/run/StageRail'
import { LIVE_RUN, REPLAY, RUN_STATUS } from '@/copy'
import { isTerminalStatus, useCancelRun, useJob, useRun, useRunLog } from '@/hooks/useCampa'
import { useFallback, useStartReplay } from '@/hooks/useManagement'
import { formatDateTime } from '@/lib/format'

export function LiveRun() {
  const { runId } = useParams<{ runId: string }>()
  const navigate = useNavigate()
  const job = useJob(runId)
  const run = useRun(runId)
  const cancel = useCancelRun(runId)
  const fallback = useFallback(run.data?.run.site_id)
  const replay = useStartReplay(run.data?.run.site_id)
  const [stream, setStream] = useState<'stdout' | 'stderr'>('stdout')

  const status = job.data?.status
  const finished = isTerminalStatus(status)
  const logs = useRunLog(runId, !finished)

  if (job.isError) {
    return (
      <PageTransition>
        <div className="page">
          <StatePanel title="Run not found" eyebrow={runId ?? 'Run'} />
        </div>
      </PageTransition>
    )
  }

  const lines = stream === 'stdout' ? logs.stdout : logs.stderr
  const detailLink =
    run.data?.run.site_id && runId ? `/sites/${run.data.run.site_id}/runs/${runId}` : null

  return (
    <PageTransition>
      <div className="page page--wide">
        <ReplayBanner replayOf={run.data?.is_replay ? run.data.run.replay_of : null} />
        {status === 'failed' && fallback.data?.available && run.data?.run.site_id ? (
          <p className="fallback-offer" data-testid="fallback-offer">
            <button
              type="button"
              className="btn"
              disabled={replay.isPending}
              onClick={async () => {
                const created = await replay.mutateAsync(fallback.data!.run_id as string)
                navigate(`/sites/${run.data!.run.site_id}/runs/${created.run_id}`)
              }}
            >
              {replay.isPending
                ? REPLAY.preparing
                : `${REPLAY.openFallback} ${fallback.data.run_id}`}
            </button>
            <span className="muted xs"> {REPLAY.line}; clearly labelled as a replay.</span>
          </p>
        ) : null}
        <header className="page__head">
          <div>
            <p className="eyebrow mono">{runId}</p>
            <h1 className="page__title">{LIVE_RUN.title}</h1>
            <p className="page__lede">
              {run.data?.run.site_id ? `Site ${run.data.run.site_id} · ` : ''}
              {status ? (RUN_STATUS[status] ?? status) : 'Loading…'}
              {job.data?.started_at ? ` · started ${formatDateTime(job.data.started_at)}` : ''}
            </p>
          </div>
          <div className="run-head__actions">
            {!finished && status !== 'pending' ? (
              <button
                type="button"
                className="btn"
                onClick={() => cancel.mutate()}
                disabled={cancel.isPending}
              >
                {cancel.isPending ? LIVE_RUN.cancelling : LIVE_RUN.cancelAction}
              </button>
            ) : null}
            {detailLink && status === 'completed' ? (
              <Link className="btn btn--solid live-open" to={detailLink}>
                {LIVE_RUN.openDetail}
              </Link>
            ) : (
              <button
                type="button"
                className="btn"
                disabled
                title={LIVE_RUN.openWorkspaceHint}
              >
                {LIVE_RUN.openDetail}
              </button>
            )}
          </div>
        </header>

        <div className="run-live">
          <section className="section" aria-labelledby="live-stages">
            <div className="section__head">
              <h2 id="live-stages" className="section__title">
                {LIVE_RUN.stageTitle}
              </h2>
            </div>
            <StageRail steps={job.data?.steps ?? []} />
          </section>

          <section className="section" aria-labelledby="live-console">
            <div className="section__head">
              <h2 id="live-console" className="section__title">
                {LIVE_RUN.consoleTitle}
              </h2>
              <span className="section__note">{LIVE_RUN.consoleNote}</span>
            </div>
            <div className="run-console">
              <div className="run-console__tabs" role="tablist" aria-label={LIVE_RUN.consoleTitle}>
                {(['stdout', 'stderr'] as const).map((name) => (
                  <button
                    key={name}
                    type="button"
                    role="tab"
                    aria-selected={stream === name}
                    className={stream === name ? 'run-console__tab run-console__tab--active' : 'run-console__tab'}
                    onClick={() => setStream(name)}
                  >
                    {name}
                  </button>
                ))}
              </div>
              <RunTerminal
                lines={lines}
                paused={finished}
                label={LIVE_RUN.consoleTitle}
              />
              {finished ? <p className="section__note">{LIVE_RUN.finishedNote}</p> : null}
            </div>
          </section>
        </div>
      </div>
    </PageTransition>
  )
}
