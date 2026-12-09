import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { apiUrl } from '@/api/client'
import type { PreviewRecord, SampleResponse } from '@/api/workspace'
import { fetchSample } from '@/api/workspace'
import { StatePanel } from '@/components/common/StatePanel'
import { useEffects } from '@/context/EffectsContext'
import { useRun, useSite } from '@/hooks/useCampa'
import { useCandidates, useCharts, useLayers, useTimeseries, useVerdict } from '@/hooks/useWorkspace'
import { formatDate, formatDateTime } from '@/lib/format'
import { ASSESSMENT_STATE_COPY, mapPipelineVerdict } from '@/copy/verdictMapping'

import { Assessment } from '@/components/workspace/Assessment'
import { BeforeAfterSwipe } from '@/components/workspace/BeforeAfterSwipe'
import { LayerPanel } from '@/components/workspace/LayerPanel'
import { SpatialEvidence } from '@/components/workspace/SpatialEvidence'
import { TechnicalDrawer } from '@/components/workspace/TechnicalDrawer'
import { TrajectoryPanel } from '@/components/workspace/TrajectoryPanel'
import { WorkspaceMap } from '@/components/workspace/WorkspaceMap'
import { ScanWipe } from '@/components/workspace/ScanWipe'
import { ReplayBanner } from '@/components/run/ReplayBanner'
import { useGenerateAssessmentReport } from '@/hooks/useManagement'
import '@/components/workspace/workspace.css'

type Inspector =
  | { kind: 'pixel'; sample: SampleResponse }
  | { kind: 'polygon'; properties: Record<string, unknown> }
  | null

function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="skeleton" aria-hidden="true">
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="skeleton__line" />
      ))}
    </div>
  )
}

function kindLabel(kind: string): string {
  return kind.replace(/_/g, ' ')
}

export function Workspace() {
  const { siteId, runId } = useParams<{ siteId: string; runId: string }>()
  const { effectsEnabled } = useEffects()
  const reduceEffects = !effectsEnabled

  const site = useSite(siteId)
  const run = useRun(runId)
  const layers = useLayers(runId)
  const timeseries = useTimeseries(runId)
  const candidates = useCandidates(runId)
  const charts = useCharts(runId)
  const verdictResponse = useVerdict(runId)
  const report = useGenerateAssessmentReport(runId)

  const [activeId, setActiveId] = useState<string | null>(null)
  const [activeKind, setActiveKind] = useState('true_colour')
  const [activeDate, setActiveDate] = useState<string | null>(null)
  const [opacity, setOpacity] = useState(0.9)
  const [view, setView] = useState<'map' | 'swipe'>('map')
  const [inspector, setInspector] = useState<Inspector>(null)
  const [highlightCandidate, setHighlightCandidate] = useState<number | null>(null)

  const allItems = useMemo(
    () => (layers.data?.groups ?? []).flatMap((group) => group.items),
    [layers.data],
  )
  const inputItems = allItems.filter((item) => item.role === 'input')
  const outputItems = allItems.filter((item) => item.role === 'output')
  const dates = layers.data?.dates ?? []

  const date = activeDate ?? dates[dates.length - 1] ?? null
  const dateKindItem = inputItems.find((item) => item.kind === activeKind && item.date === date)
  const dateItem = dateKindItem ?? inputItems.find((item) => item.date === date)
  const selected = allItems.find((item) => item.preview_id === activeId)
  const activePreview =
    selected ??
    dateItem ??
    outputItems.find((item) => item.kind === 'ndvi') ??
    outputItems[0] ??
    allItems[0] ??
    null

  const verdict = verdictResponse.data?.verdict
  const mapping = mapPipelineVerdict({
    state: verdict?.state ?? run.data?.verdict?.state,
    reasons: verdict?.reasons,
    headline: verdict?.headline ?? run.data?.verdict?.headline,
    confidenceLabel: verdict?.confidence_label ?? run.data?.verdict?.confidence_label,
    dataSufficiencyPassed: verdict?.data_sufficiency?.passed,
    decisionTrace: verdict?.decision_trace,
  })
  const badge = ASSESSMENT_STATE_COPY[mapping.state]

  const before = inputItems.find(
    (item) => item.kind === 'true_colour' && item.date === dates[0],
  )
  const after = inputItems.find(
    (item) => item.kind === 'true_colour' && item.date === dates[dates.length - 1],
  )

  const changesArtifact = (run.data?.artifacts ?? []).find((artifact) => artifact.path.endsWith('changes.geojson'))
  const downloadUrl = changesArtifact
    ? apiUrl(`/api/v1/runs/${runId}/artifacts/${changesArtifact.id}`)
    : null

  const onSelectLayer = (item: PreviewRecord) => {
    setActiveId(item.preview_id)
    if (item.role === 'input') {
      setActiveKind(item.kind)
      if (item.date) setActiveDate(item.date)
    }
  }

  const onSample = async (lon: number, lat: number) => {
    if (!runId || !activePreview?.source_artifact_id) return
    try {
      const sample = await fetchSample(runId, activePreview.source_artifact_id, lon, lat)
      setInspector({ kind: 'pixel', sample })
    } catch {
      setInspector({
        kind: 'pixel',
        sample: {
          run_id: runId,
          artifact_id: activePreview.source_artifact_id,
          lon,
          lat,
          layer: activePreview.source_path,
          value: null,
          nodata: true,
          outside_extent: false,
        },
      })
    }
  }

  if (site.isPending || run.isPending) {
    return (
      <div className="workspace">
        <Skeleton rows={2} />
        <Skeleton rows={8} />
      </div>
    )
  }
  if (site.isError || run.isError || !site.data || !run.data) {
    return (
      <StatePanel eyebrow="Site monitoring" title="This run could not be loaded">
        <p>Check that the API is reachable and the run id is correct.</p>
        <p className="mono small">{siteId} / {runId}</p>
      </StatePanel>
    )
  }

  const siteRecord = site.data.site
  const runSummary = run.data.run

  return (
    <div className="workspace" data-testid="workspace">
      <ReplayBanner replayOf={run.data.is_replay ? run.data.replay_of : null} />
      <header className="workspace__header">
        <div className="workspace__identity">
          <p className="eyebrow">
            <Link to={`/sites/${siteId}`}>{siteRecord.site_name}</Link> · {siteRecord.site_id}
          </p>
          <h1 className="workspace__title">Monitoring workspace</h1>
          <p className="muted small">
            Run <span className="mono">{runSummary.run_id}</span> · {formatDateTime(runSummary.created_at)} ·{' '}
            {runSummary.status}
          </p>
        </div>
        <div className="workspace__header-side">
          <Link to={`/runs/${runSummary.run_id}/provenance`} className="btn btn--ghost btn--small">
            View provenance
          </Link>
          <button
            type="button"
            className="btn btn--small"
            disabled={report.isPending}
            onClick={() => report.mutate()}
            data-testid="generate-report"
          >
            {report.isPending ? 'Generating…' : 'Generate report'}
          </button>
          {report.isSuccess ? (
            <Link to="/reports" className="small">
              Open reports
            </Link>
          ) : null}
          {report.isError ? <span className="muted xs">{report.error.message}</span> : null}
          <span className={`assessment-badge assessment-badge--${mapping.state}`} data-testid="assessment-badge">
            {badge.label}
          </span>
          <TechnicalDrawer
            runId={runSummary.run_id}
            bundleId={run.data.bundle_id}
            artifacts={run.data.artifacts ?? []}
            inputs={run.data.inputs ?? []}
            verdictResponse={verdictResponse.data}
          />
        </div>
      </header>

      <div className="workspace__body">
        <div className="workspace__map-column">
          <div className="workspace__map-head">
            <div className="segmented" role="group" aria-label="Map view">
              <button type="button" aria-pressed={view === 'map'} onClick={() => setView('map')}>
                Map
              </button>
              <button
                type="button"
                aria-pressed={view === 'swipe'}
                onClick={() => setView('swipe')}
                disabled={!before || !after}
              >
                Before / after
              </button>
            </div>
            {activePreview ? (
              <p className="muted small" data-testid="map-source-line">
                {kindLabel(activePreview.kind)} · {activePreview.date ?? activePreview.period ?? 'no date'} ·{' '}
                {activePreview.source_crs ?? 'CRS n/a'}
                {activePreview.source_resolution ? ` · ${activePreview.source_resolution} m` : ''}
              </p>
            ) : null}
          </div>

          {layers.isPending ? (
            <Skeleton rows={9} />
          ) : layers.data?.available === false ? (
            <StatePanel title="Map previews unavailable">
              <p>{layers.data.reason ?? 'This run has no map previews.'}</p>
            </StatePanel>
          ) : view === 'swipe' && before && after ? (
            <div className="workspace__map-shell">
              <ScanWipe active={effectsEnabled} />
              <BeforeAfterSwipe
                boundary={site.data.boundary?.geometry}
                before={before}
                after={after}
                reduceEffects={reduceEffects}
              />
            </div>
          ) : (
            <div className="workspace__map-shell">
              <ScanWipe active={effectsEnabled} />
              <WorkspaceMap
                boundary={site.data.boundary?.geometry}
                candidates={candidates.data?.features ?? []}
                activePreview={activePreview}
                opacity={opacity}
                reduceEffects={reduceEffects}
                highlightCandidate={highlightCandidate}
                onSample={(lon, lat) => void onSample(lon, lat)}
                onCandidate={(properties) => setInspector({ kind: 'polygon', properties })}
              />
            </div>
          )}

          {activePreview?.legend ? (
            <div className="map-legend" data-testid="map-legend">
              <p className="eyebrow">{kindLabel(activePreview.kind)}</p>
              {activePreview.legend.type === 'categorical' ? (
                <ul className="legend-stops">
                  {activePreview.legend.stops.map((stop) => (
                    <li key={`${stop.value}-${stop.color}`}>
                      <span className="legend-swatch" style={{ background: stop.color }} />
                      {stop.label ?? stop.value}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="legend-ramp">
                  <span>{activePreview.legend.min ?? '—'}</span>
                  <span className="legend-ramp__bar" />
                  <span>
                    {activePreview.legend.max ?? '—'} {activePreview.legend.units ?? ''}
                  </span>
                </div>
              )}
              <p className="muted xs">{activePreview.legend.description}</p>
              {activePreview.legend.subtraction_order ? (
                <p className="muted xs">Subtraction order: {activePreview.legend.subtraction_order}</p>
              ) : null}
            </div>
          ) : null}

          {dates.length > 0 ? (
            <div className="scrubber" data-testid="date-scrubber">
              <label className="small" htmlFor="date-scrubber">
                Date <span className="mono">{date ?? '—'}</span>
              </label>
              <input
                id="date-scrubber"
                type="range"
                min={0}
                max={Math.max(0, dates.length - 1)}
                value={Math.max(0, dates.indexOf(date ?? dates[dates.length - 1]))}
                onChange={(event) => {
                  const next = dates[Number(event.target.value)]
                  setActiveDate(next)
                  setActiveId(null)
                }}
              />
              <div className="scrubber__ticks" aria-hidden="true">
                {dates.map((tick) => (
                  <span key={tick} className={tick === date ? 'scrubber__tick scrubber__tick--active' : 'scrubber__tick'} />
                ))}
              </div>
            </div>
          ) : null}
        </div>

        <aside className="workspace__side">
          {layers.data ? (
            <LayerPanel
              layers={layers.data}
              activeId={activePreview?.preview_id ?? null}
              opacity={opacity}
              onSelect={onSelectLayer}
              onOpacity={setOpacity}
            />
          ) : (
            <Skeleton rows={6} />
          )}

          <section className="panel inspector" aria-label="Inspector" data-testid="inspector">
            <h2 className="panel__title">Inspector</h2>
            {inspector === null ? (
              <p className="empty">Click the map to sample a pixel, or a candidate area to inspect its properties.</p>
            ) : inspector.kind === 'pixel' ? (
              <div className="inspector__pixel">
                <span className="pulse-marker" aria-hidden="true" />
                <p className="small mono">
                  {inspector.sample.lat.toFixed(5)}, {inspector.sample.lon.toFixed(5)}
                </p>
                {inspector.sample.outside_extent ? (
                  <p className="state state--none">Outside the raster extent</p>
                ) : inspector.sample.nodata ? (
                  <p className="state state--unavailable">NoData at this point</p>
                ) : (
                  <dl className="inspector__values">
                    {inspector.sample.bands ? (
                      Object.entries(inspector.sample.bands).map(([key, value]) => (
                        <div key={key}>
                          <dt>{key}</dt>
                          <dd className="mono">{value === null ? 'NoData' : Number(value).toFixed(4)}</dd>
                        </div>
                      ))
                    ) : (
                      <div>
                        <dt>Value</dt>
                        <dd className="mono">
                          {typeof inspector.sample.value === 'number'
                            ? inspector.sample.value.toFixed(4)
                            : '—'}
                        </dd>
                      </div>
                    )}
                  </dl>
                )}
                <p className="muted xs">
                  Layer {inspector.sample.layer} · {activePreview?.date ?? activePreview?.period ?? 'no date'}
                </p>
              </div>
            ) : (
              <dl className="inspector__values">
                {Object.entries(inspector.properties)
                  .filter(([key]) => key !== '__index' && key !== '__selected')
                  .map(([key, value]) => (
                    <div key={key}>
                      <dt>{key.replace(/_/g, ' ')}</dt>
                      <dd className="mono">{typeof value === 'number' ? value.toFixed(3) : String(value)}</dd>
                    </div>
                  ))}
              </dl>
            )}
          </section>

          {candidates.isPending ? (
            <Skeleton rows={5} />
          ) : candidates.data ? (
            <SpatialEvidence
              candidates={candidates.data}
              activeIndex={highlightCandidate}
              onHover={setHighlightCandidate}
              onSelect={(index) => setHighlightCandidate(index)}
              downloadUrl={downloadUrl}
            />
          ) : null}
        </aside>
      </div>

      <div className="workspace__trajectory">
        {timeseries.isPending ? (
          <Skeleton rows={8} />
        ) : timeseries.data ? (
          <TrajectoryPanel
            timeseries={timeseries.data}
            verdict={verdict}
            charts={charts.data}
            plantationDate={siteRecord.plantation_date}
            reduceEffects={reduceEffects}
          />
        ) : null}
      </div>

      <div className="workspace__assessment">
        {verdictResponse.isPending ? (
          <Skeleton rows={6} />
        ) : (
          <Assessment
            site={site.data}
            verdict={verdict}
            mapping={mapping}
            verdictArtifactId={verdictResponse.data?.source_artifact_id}
            runId={runSummary.run_id}
          />
        )}
      </div>

      <footer className="workspace__footer muted xs">
        <span>
          Candidate areas are for field verification. Satellite evidence does not certify planting completion or legal
          compliance.
        </span>
        {activePreview ? <span className="mono">{formatDate(activePreview.date)}</span> : null}
      </footer>
    </div>
  )
}