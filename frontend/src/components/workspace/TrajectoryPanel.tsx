import { AxisBottom, AxisLeft } from '@visx/axis'
import { curveMonotoneX } from '@visx/curve'
import { GridRows } from '@visx/grid'
import { Group } from '@visx/group'
import { scaleLinear } from '@visx/scale'
import { Bar, LinePath } from '@visx/shape'
import { useMemo, useState } from 'react'

import { apiUrl } from '@/api/client'
import type { ChartsResponse, TimeseriesPoint, TimeseriesResponse, VerdictPayload } from '@/api/workspace'
import { sanitiseGateReason } from '@/copy/verdictMapping'
import { formatDateTime } from '@/lib/format'

type Props = {
  timeseries: TimeseriesResponse
  verdict?: VerdictPayload
  charts?: ChartsResponse
  plantationDate?: string | null
  reduceEffects: boolean
}

const WIDTH = 760
const MARGIN = { top: 16, right: 18, bottom: 34, left: 58 }
const HEIGHT_MAIN = 190
const HEIGHT_RAIN = 96
const HEIGHT_VALID = 64

function yearOf(point: TimeseriesPoint): number | null {
  return point.season_year ?? null
}

/**
 * Series rendering skips missing periods entirely (true gaps); nothing is
 * interpolated across a gap. Exposed for the chart-gap test.
 */
export function nonMissingPoints(points: TimeseriesPoint[]): TimeseriesPoint[] {
  return points.filter((point) => !point.missing)
}

function plotValue(point: TimeseriesPoint): number | null {
  const value = point.plot?.ndvi_mean
  return typeof value === 'number' ? value : null
}

function controlValue(point: TimeseriesPoint): number | null {
  const value = point.control?.ndvi_mean
  return typeof value === 'number' ? value : null
}

function rainValue(point: TimeseriesPoint): number | null {
  const value = point.rainfall?.mm
  return typeof value === 'number' ? value : null
}

function validValue(point: TimeseriesPoint): number | null {
  const value = point.plot?.valid_pixels
  return typeof value === 'number' ? value : null
}

function decimalYear(date: string): number | null {
  const parsed = new Date(date)
  if (Number.isNaN(parsed.getTime())) return null
  const year = parsed.getUTCFullYear()
  const start = Date.UTC(year, 0, 1)
  const end = Date.UTC(year + 1, 0, 1)
  return year + (parsed.getTime() - start) / (end - start)
}

export function TrajectoryPanel({
  timeseries,
  verdict,
  charts,
  plantationDate,
  reduceEffects,
}: Props) {
  const [hover, setHover] = useState<number | null>(null)
  const [compare, setCompare] = useState(false)

  const points = timeseries.series
  const years = points.map(yearOf).filter((year): year is number => year !== null)
  const domain: [number, number] =
    years.length > 1 ? [Math.min(...years), Math.max(...years)] : [years[0] ?? 2020, (years[0] ?? 2020) + 1]

  const x = useMemo(
    () =>
      scaleLinear<number>({
        domain,
        range: [MARGIN.left, WIDTH - MARGIN.right],
      }),
    [domain[0], domain[1]],
  )

  const ndviValues = points.flatMap((point) =>
    [plotValue(point), controlValue(point)].filter((value): value is number => value !== null),
  )
  const ndviMin = ndviValues.length ? Math.min(...ndviValues) : 0
  const ndviMax = ndviValues.length ? Math.max(...ndviValues) : 1
  const pad = Math.max(0.02, (ndviMax - ndviMin) * 0.15)
  const yMain = scaleLinear<number>({
    domain: [ndviMin - pad, ndviMax + pad],
    range: [HEIGHT_MAIN - MARGIN.bottom, MARGIN.top],
  })
  const rainValues = points.map(rainValue).filter((value): value is number => value !== null)
  const yRain = scaleLinear<number>({
    domain: [0, Math.max(1, ...rainValues)],
    range: [HEIGHT_RAIN - 22, 4],
    nice: true,
  })
  const validValues = points.map(validValue).filter((value): value is number => value !== null)
  const yValid = scaleLinear<number>({
    domain: [0, Math.max(1, ...validValues)],
    range: [HEIGHT_VALID - 12, 4],
    nice: true,
  })

  const totalHeight = HEIGHT_MAIN + HEIGHT_RAIN + HEIGHT_VALID
  const plotPoints = points.filter((point) => plotValue(point) !== null && yearOf(point) !== null)
  const controlPoints = points.filter((point) => controlValue(point) !== null && yearOf(point) !== null)
  const rainfallPoints = points.filter((point) => rainValue(point) !== null && yearOf(point) !== null)
  const validPoints = points.filter((point) => validValue(point) !== null && yearOf(point) !== null)

  const hovered = hover !== null ? points[hover] : null
  const hoverX = hovered && yearOf(hovered) !== null ? x(yearOf(hovered) as number) : null

  const plantationYear = plantationDate ? decimalYear(plantationDate) : null
  const plantationX =
    plantationYear !== null && plantationYear >= domain[0] && plantationYear <= domain[1]
      ? x(plantationYear)
      : null

  const animation = reduceEffects ? '' : 'traj--animate'
  const trajectoryChart = charts?.charts.find((chart) => chart.name === 'trajectory.png')

  const didGate = (verdict?.decision_trace ?? []).find((gate) => gate.check === 'P1_latest_did')
  const sufficiencyFailed = verdict?.data_sufficiency?.passed === false
  const didAvailable = Boolean(didGate && didGate.passed && !sufficiencyFailed)
  const gateReason = sufficiencyFailed
    ? (verdict?.data_sufficiency?.failed_gates ?? []).map(sanitiseGateReason).join('; ')
    : didGate?.reason
      ? sanitiseGateReason(didGate.reason)
      : 'The difference-in-differences gate did not pass for this run.'

  if (!timeseries.available) {
    return (
      <section className="panel trajectory" aria-label="Vegetation trajectory">
        <h2 className="panel__title">Vegetation trajectory</h2>
        <p className="empty">No trajectory series were produced for this run.</p>
        {timeseries.reason ? <p className="muted small">{timeseries.reason}</p> : null}
      </section>
    )
  }

  const handleMove = (clientX: number, target: SVGSVGElement) => {
    const rect = target.getBoundingClientRect()
    const scale = WIDTH / rect.width
    const localX = (clientX - rect.left) * scale
    const year = x.invert(localX)
    let best = 0
    let bestDistance = Infinity
    points.forEach((point, index) => {
      const py = yearOf(point)
      if (py === null) return
      const distance = Math.abs(py - year)
      if (distance < bestDistance) {
        bestDistance = distance
        best = index
      }
    })
    setHover(best)
  }

  return (
    <section className="panel trajectory" aria-label="Vegetation trajectory" data-testid="trajectory-panel">
      <header className="trajectory__head">
        <div>
          <h2 className="panel__title">Vegetation trajectory</h2>
          <p className="muted small">
            {domain[0]}–{domain[1]} · {plotPoints.length} plot observation(s)
            {controlPoints.length ? ` · ${controlPoints.length} control` : ''} · source{' '}
            <code>{timeseries.source_csv ?? 'annual_summary.csv'}</code>
          </p>
        </div>
        {trajectoryChart ? (
          <button type="button" className="btn btn--ghost btn--small" onClick={() => setCompare((v) => !v)}>
            {compare ? 'Hide pipeline chart' : 'Compare with pipeline chart'}
          </button>
        ) : null}
      </header>

      {compare && trajectoryChart ? (
        <figure className="trajectory__compare">
          <img src={apiUrl(trajectoryChart.url)} alt="Pipeline trajectory chart" />
          <figcaption className="muted small">
            {trajectoryChart.description} (pipeline PNG, {trajectoryChart.sha256.slice(0, 12)})
          </figcaption>
        </figure>
      ) : null}

      <div className={['trajectory__chart', animation].filter(Boolean).join(' ')}>
        <svg
          viewBox={`0 0 ${WIDTH} ${totalHeight}`}
          role="img"
          aria-label="NDVI, rainfall and valid-pixel trajectory"
          onMouseMove={(event) => handleMove(event.clientX, event.currentTarget)}
          onMouseLeave={() => setHover(null)}
        >
          <Group top={0}>
            <GridRows scale={yMain} width={WIDTH - MARGIN.left - MARGIN.right} left={MARGIN.left} stroke="var(--line)" strokeOpacity={0.4} />
            <AxisLeft scale={yMain} left={MARGIN.left} label="NDVI" labelOffset={34} stroke="var(--line)" tickStroke="var(--line)" tickLabelProps={{ fill: 'var(--muted)', fontSize: 10 }} />
            <LinePath
              data={plotPoints}
              x={(point) => x(yearOf(point) as number)}
              y={(point) => yMain(plotValue(point) as number)}
              stroke="var(--forest)"
              strokeWidth={2.2}
              curve={curveMonotoneX}
              className="traj-line"
            />
            {controlPoints.length ? (
              <LinePath
                data={controlPoints}
                x={(point) => x(yearOf(point) as number)}
                y={(point) => yMain(controlValue(point) as number)}
                stroke="var(--amber, #b7791f)"
                strokeWidth={1.8}
                strokeDasharray="5 4"
                curve={curveMonotoneX}
                className="traj-line"
              />
            ) : null}
            {plantationX !== null ? (
              <line x1={plantationX} x2={plantationX} y1={MARGIN.top} y2={HEIGHT_MAIN - MARGIN.bottom} stroke="var(--muted)" strokeDasharray="2 3" />
            ) : null}
            {hoverX !== null ? (
              <line x1={hoverX} x2={hoverX} y1={MARGIN.top} y2={totalHeight - 8} stroke="var(--text)" strokeOpacity={0.35} />
            ) : null}
            <Group top={HEIGHT_MAIN}>
              <AxisLeft scale={yRain} left={MARGIN.left} label="mm" labelOffset={34} stroke="var(--line)" tickStroke="var(--line)" tickLabelProps={{ fill: 'var(--muted)', fontSize: 10 }} numTicks={3} />
              {rainfallPoints.map((point, index) => {
                const year = yearOf(point) as number
                const value = rainValue(point) as number
                const barWidth = 14
                return (
                  <Bar
                    key={`rain-${year}`}
                    x={x(year) - barWidth / 2}
                    y={yRain(value)}
                    width={barWidth}
                    height={Math.max(1, yRain(0) - yRain(value))}
                    fill="var(--rain, #3f6e7a)"
                    className="traj-bar"
                    style={{ animationDelay: `${index * 60}ms` }}
                  />
                )
              })}
              <text x={MARGIN.left} y={HEIGHT_RAIN - 4} className="traj-axis-title">
                Rainfall (mm · season window)
              </text>
            </Group>
            <Group top={HEIGHT_MAIN + HEIGHT_RAIN}>
              <AxisLeft scale={yValid} left={MARGIN.left} label="px" labelOffset={34} stroke="var(--line)" tickStroke="var(--line)" tickLabelProps={{ fill: 'var(--muted)', fontSize: 10 }} numTicks={2} />
              <LinePath
                data={validPoints}
                x={(point) => x(yearOf(point) as number)}
                y={(point) => yValid(validValue(point) as number)}
                stroke="var(--muted)"
                strokeWidth={1.4}
                curve={curveMonotoneX}
                className="traj-line"
              />
              <text x={MARGIN.left} y={HEIGHT_VALID - 2} className="traj-axis-title">
                Valid pixels (plot)
              </text>
            </Group>
            <Group top={totalHeight - MARGIN.bottom}>
              <AxisBottom
                scale={x}
                top={0}
                tickFormat={(value) => String(Math.round(Number(value)))}
                stroke="var(--line)"
                tickStroke="var(--line)"
                tickLabelProps={{ fill: 'var(--muted)', fontSize: 10 }}
              />
            </Group>
          </Group>
        </svg>

        {hovered ? (
          <div className="trajectory__tooltip" data-testid="trajectory-tooltip">
            <p className="mono small">Season {hovered.season_year ?? '—'}</p>
            <p className="small">
              Plot NDVI <strong>{plotValue(hovered)?.toFixed(3) ?? '—'}</strong>{' '}
              {controlValue(hovered) !== null ? (
                <>
                  · Control <strong>{controlValue(hovered)?.toFixed(3)}</strong>
                </>
              ) : null}
            </p>
            <p className="small">
              Rainfall <strong>{rainValue(hovered)?.toFixed(1) ?? '—'} mm</strong> · Valid pixels{' '}
              <strong>{validValue(hovered) ?? '—'}</strong>
            </p>
            {hovered.missing ? <p className="small muted">Missing period (no interpolation)</p> : null}
          </div>
        ) : null}
      </div>

      <div className="trajectory__legend">
        <span className="legend-key"><span className="legend-line legend-line--plot" /> Plot NDVI</span>
        {controlPoints.length ? (
          <span className="legend-key"><span className="legend-line legend-line--control" /> Control NDVI</span>
        ) : null}
        <span className="legend-key"><span className="legend-swatch" style={{ background: 'var(--rain, #3f6e7a)' }} /> Rainfall</span>
        {plantationX !== null ? <span className="legend-key">Plantation date {plantationDate}</span> : null}
      </div>

      <div className="diagnostics" data-testid="diagnostics">
        <h3 className="panel__subtitle">Difference-in-differences and matching</h3>
        {didAvailable ? (
          <p className="small">
            Latest DiD gate passed; see the run's own <code>did_seasons.csv</code> for the estimate, interval and placebo p-value.
          </p>
        ) : (
          <p className="small muted">
            Diagnostics unavailable — {gateReason || 'the gate did not pass.'}
          </p>
        )}
        <p className="muted xs">
          Updated {timeseries.source_artifact ? `from artifact ${timeseries.source_artifact}` : 'from the run series'} ·{' '}
          {formatDateTime(new Date().toISOString())}
        </p>
      </div>
    </section>
  )
}