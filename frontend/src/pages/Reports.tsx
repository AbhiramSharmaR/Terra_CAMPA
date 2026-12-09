import { useMemo, useState } from 'react'

import type { RunSummary } from '@/api/types'
import { reportUrl, type ReportRecord } from '@/api/workspace'
import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { ReplayBanner } from '@/components/run/ReplayBanner'
import { useEffects } from '@/context/EffectsContext'
import { REPORTS } from '@/copy'
import { useRuns, useSites } from '@/hooks/useCampa'
import {
  useConsolidatedReports,
  useCreateConsolidatedReport,
  useGenerateAssessmentReport,
  useGeneratePipelineReport,
  useRunReports,
} from '@/hooks/useManagement'
import { formatDateTime } from '@/lib/format'

function shaShort(value: string): string {
  return `${value.slice(0, 12)}…`
}

export function verificationLabel(report: ReportRecord): string {
  if (report.status === 'html_only') return REPORTS.htmlOnly
  const status = report.verification?.status
  if (status === 'pass') return REPORTS.verificationPass
  if (status === 'fail') return REPORTS.verificationFail
  return REPORTS.notApplicable
}

function ReportCard({
  report,
  index,
  onView,
}: {
  report: ReportRecord
  index: number
  onView: (report: ReportRecord) => void
}) {
  const { effectsEnabled } = useEffects()
  const [copied, setCopied] = useState(false)
  const url = reportUrl(report.run_ids[0], report.report_id)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(report.sha256)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }
  return (
    <article
      className={['report-card', effectsEnabled ? 'report-card--stagger' : ''].filter(Boolean).join(' ')}
      style={effectsEnabled ? { animationDelay: `${index * 70}ms` } : undefined}
      data-testid="report-card"
    >
      <header className="report-card__head">
        <p className="eyebrow">{REPORTS.typeLabels[report.type] ?? report.type}</p>
        <p className="muted small">{formatDateTime(report.generated_utc) ?? '—'}</p>
      </header>
      <p className="report-card__status" data-status={report.verification?.status ?? 'n/a'}>
        {verificationLabel(report)}
      </p>
      <div className="report-card__hash">
        <code className="mono xs">{shaShort(report.sha256)}</code>
        <button type="button" className="btn btn--ghost btn--small" onClick={() => void copy()}>
          {copied ? REPORTS.copied : REPORTS.copyHash}
        </button>
      </div>
      {report.reason ? <p className="muted xs">{report.reason}</p> : null}
      <div className="report-card__actions">
        <button type="button" className="btn btn--small" onClick={() => onView(report)}>
          {REPORTS.view}
        </button>
        <a className="btn btn--ghost btn--small" href={url} download>
          {REPORTS.download}
        </a>
      </div>
    </article>
  )
}

function RunReports({ run }: { run: RunSummary }) {
  const reports = useRunReports(run.run_id)
  const pipeline = useGeneratePipelineReport(run.run_id)
  const assessment = useGenerateAssessmentReport(run.run_id)
  const [viewing, setViewing] = useState<ReportRecord | null>(null)
  const busy = pipeline.isPending || assessment.isPending || run.is_replay

  return (
    <div className="run-reports" data-testid="run-reports">
      <ReplayBanner replayOf={run.is_replay ? run.replay_of : null} />
      <div className="run-reports__head">
        <p className="mono small">{run.run_id}</p>
        <div className="run-reports__actions">
          <button
            type="button"
            className="btn btn--small"
            disabled={busy}
            onClick={() => assessment.mutate()}
          >
            {assessment.isPending ? 'Generating…' : REPORTS.generateAssessment}
          </button>
          <button
            type="button"
            className="btn btn--ghost btn--small"
            disabled={busy}
            onClick={() => pipeline.mutate()}
          >
            {pipeline.isPending ? 'Generating…' : REPORTS.generatePipeline}
          </button>
        </div>
      </div>
      {pipeline.isError ? <p className="muted xs">{pipeline.error.message}</p> : null}
      {assessment.isError ? <p className="muted xs">{assessment.error.message}</p> : null}
      {reports.data?.reports.length ? (
        <div className="report-grid">
          {reports.data.reports.map((report, index) => (
            <ReportCard key={report.report_id} report={report} index={index} onView={setViewing} />
          ))}
        </div>
      ) : (
        <p className="muted small">{REPORTS.empty}</p>
      )}
      {viewing ? (
        <div className="report-viewer" data-testid="report-viewer">
          <div className="report-viewer__bar">
            <span>{REPORTS.typeLabels[viewing.type] ?? viewing.type}</span>
            <div>
              <a className="btn btn--ghost btn--small" href={reportUrl(viewing.run_ids[0], viewing.report_id)} download>
                {REPORTS.download}
              </a>
              <button type="button" className="btn btn--small" onClick={() => setViewing(null)}>
                Close
              </button>
            </div>
          </div>
          <iframe
            title="Report viewer"
            src={reportUrl(viewing.run_ids[0], viewing.report_id)}
            className="report-viewer__frame"
          />
        </div>
      ) : null}
    </div>
  )
}

function ConsolidatedBuilder({ completedRuns, sites }: { completedRuns: RunSummary[]; sites: Map<string, string> }) {
  const consolidated = useConsolidatedReports()
  const create = useCreateConsolidatedReport()
  const [selected, setSelected] = useState<Record<string, string>>({})

  const bySite = useMemo(() => {
    const groups = new Map<string, RunSummary[]>()
    for (const run of completedRuns) {
      const list = groups.get(run.site_id) ?? []
      list.push(run)
      groups.set(run.site_id, list)
    }
    return groups
  }, [completedRuns])

  const chosen = Object.values(selected).filter(Boolean)

  return (
    <section className="panel" data-testid="consolidated-builder">
      <h2 className="panel__title">{REPORTS.builderTitle}</h2>
      <p className="muted small">{REPORTS.builderNote}</p>
      {bySite.size === 0 ? (
        <p className="muted small">{REPORTS.builderEmpty}</p>
      ) : (
        <>
          <ul className="consolidated-picker">
            {[...bySite.entries()].map(([siteId, runs]) => (
              <li key={siteId}>
                <label>
                  <span>{sites.get(siteId) ?? siteId}</span>
                  <select
                    value={selected[siteId] ?? ''}
                    onChange={(event) =>
                      setSelected((previous) => ({ ...previous, [siteId]: event.target.value }))
                    }
                  >
                    <option value="">— none —</option>
                    {runs.map((run) => (
                      <option key={run.run_id} value={run.run_id}>
                        {run.run_id}
                      </option>
                    ))}
                  </select>
                </label>
              </li>
            ))}
          </ul>
          <button
            type="button"
            className="btn"
            disabled={chosen.length === 0 || create.isPending}
            onClick={() => create.mutate(chosen)}
          >
            {create.isPending ? 'Building…' : REPORTS.generateConsolidated}
          </button>
          <p className="muted xs">{REPORTS.compareWarning}</p>
          {create.isError ? <p className="muted xs">{create.error.message}</p> : null}
          {create.data ? (
            <p className="small">
              {REPORTS.typeLabels.consolidated}:{' '}
              <a href={reportUrl(create.data.run_ids[0], create.data.report_id)}>{create.data.report_id}</a>
            </p>
          ) : null}
        </>
      )}
      {consolidated.data?.reports.length ? (
        <div className="report-grid">
          {consolidated.data.reports.map((report, index) => (
            <ReportCard
              key={report.report_id}
              report={report}
              index={index}
              onView={() => {
                window.open(reportUrl(report.run_ids[0], report.report_id), '_blank', 'noopener')
              }}
            />
          ))}
        </div>
      ) : null}
    </section>
  )
}

export function Reports() {
  const sites = useSites()
  const runs = useRuns()
  const siteNames = useMemo(
    () => new Map((sites.data ?? []).map((site) => [site.site_id, site.site_name])),
    [sites.data],
  )
  const completedRuns = useMemo(
    () => (runs.data ?? []).filter((run) => run.status === 'completed'),
    [runs.data],
  )

  return (
    <PageTransition>
      <div className="page">
      <header className="page__head">
        <h1 className="page__title">{REPORTS.title}</h1>
        <p className="page__lede">{REPORTS.lede}</p>
      </header>

      <ConsolidatedBuilder completedRuns={completedRuns} sites={siteNames} />

      {runs.isPending ? (
        <StatePanel title="Loading runs" />
      ) : completedRuns.length === 0 ? (
        <StatePanel title="No completed runs">
          <p>Complete a run to generate reports.</p>
        </StatePanel>
      ) : (
        [...siteNames.entries()].map(([siteId, siteName]) => {
          const siteRuns = completedRuns.filter((run) => run.site_id === siteId)
          if (siteRuns.length === 0) return null
          return (
            <section key={siteId} className="panel">
              <h2 className="panel__title">{siteName}</h2>
              {siteRuns.map((run) => (
                <RunReports key={run.run_id} run={run} />
              ))}
            </section>
          )
        })
      )}
      </div>
    </PageTransition>
  )
}
