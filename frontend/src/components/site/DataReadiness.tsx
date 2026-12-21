import type { ExampleSiteFacts } from '@/api/types'
import { EXAMPLE, NOT_AVAILABLE } from '@/copy'
import { formatCount, formatDateRange } from '@/lib/format'

const WINDOW_LABEL = (facts: ExampleSiteFacts): string =>
  formatDateRange(facts.imagery_window ?? null) ?? NOT_AVAILABLE

const GRID_LABEL = (facts: ExampleSiteFacts): string => {
  const { grid_width: w, grid_height: h, resolution_m: res } = facts
  if (!w || !h) return NOT_AVAILABLE
  const across =
    facts.coverage_km != null ? ` · ${facts.coverage_km} km across` : ''
  return `${w} × ${h} px · ${res ?? '?'} m${across}`
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="field">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  )
}

/**
 * Boundary / cache / coverage readiness for an example plot.  No CAMPA grades
 * or work-status values are ever shown here.
 */
export function DataReadiness({ facts }: { facts: ExampleSiteFacts }) {
  return (
    <div className="example-readiness" data-testid="example-readiness">
      <dl className="fields example-readiness__facts">
        <Fact label={EXAMPLE.imageryWindow} value={WINDOW_LABEL(facts)} />
        <Fact
          label={EXAMPLE.scenesS2}
          value={formatCount(facts.sentinel2_scenes ?? null) ?? NOT_AVAILABLE}
        />
        <Fact
          label={EXAMPLE.scenesS1}
          value={formatCount(facts.sentinel1_scenes ?? null) ?? NOT_AVAILABLE}
        />
        <Fact
          label={EXAMPLE.rainfall}
          value={formatCount(facts.rainfall_months ?? null) ?? NOT_AVAILABLE}
        />
        <Fact label={EXAMPLE.grid} value={GRID_LABEL(facts)} />
      </dl>
      <ul className="checklist">
        {(facts.readiness_checks ?? []).map((check) => (
          <li key={check.key} className="checklist__item" data-passed={check.passed}>
            <span className="checklist__mark">{check.passed ? 'Met' : 'Not met'}</span>
            <span className="checklist__text">
              <span className="checklist__label">{check.label}</span>
              <span className="checklist__detail">{check.detail}</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}
