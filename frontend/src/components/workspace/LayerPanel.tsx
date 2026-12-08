import type { LayersResponse, PreviewRecord } from '@/api/workspace'

const KIND_LABEL: Record<string, string> = {
  true_colour: 'True colour',
  false_colour: 'False colour',
  ndvi: 'NDVI',
  change_class: 'Change class',
  persistence_mask: 'Persistence mask',
  plot_mask: 'Plot mask',
  index: 'Index',
}

function swatch(item: PreviewRecord): string {
  return item.legend.stops.find((stop) => stop.color)?.color ?? '#8aa07a'
}

function layerLabel(item: PreviewRecord): string {
  const base = KIND_LABEL[item.kind] ?? item.kind.replace(/_/g, ' ')
  const when = item.date ?? item.period ?? ''
  return when ? `${base} · ${when}` : base
}

type Props = {
  layers: LayersResponse
  activeId: string | null
  opacity: number
  onSelect: (item: PreviewRecord) => void
  onOpacity: (value: number) => void
}

export function LayerPanel({ layers, activeId, opacity, onSelect, onOpacity }: Props) {
  if (!layers.available) {
    return (
      <section className="panel layer-panel" aria-label="Map layers">
        <h2 className="panel__title">Map layers</h2>
        <p className="empty">Map previews were not produced for this run.</p>
        {layers.reason ? <p className="muted small">{layers.reason}</p> : null}
      </section>
    )
  }
  const groups = layers.groups.filter((group) => group.items.length > 0)
  if (groups.length === 0) {
    return (
      <section className="panel layer-panel" aria-label="Map layers">
        <h2 className="panel__title">Map layers</h2>
        <p className="empty">No layers were returned for this run.</p>
      </section>
    )
  }
  return (
    <section className="panel layer-panel" aria-label="Map layers" data-testid="layer-panel">
      <h2 className="panel__title">Map layers</h2>
      {groups.map((group) => (
        <div key={group.role} className="layer-group">
          <h3 className="layer-group__title">
            {group.label}
            <span className="tag">{group.items.length}</span>
          </h3>
          <ul className="layer-list">
            {group.items.map((item) => {
              const active = item.preview_id === activeId
              return (
                <li key={item.preview_id}>
                  <button
                    type="button"
                    className={['layer-item', active ? 'layer-item--active' : ''].filter(Boolean).join(' ')}
                    onClick={() => onSelect(item)}
                    aria-pressed={active}
                    data-testid="layer-item"
                    data-role={item.role}
                  >
                    <span
                      className="layer-item__swatch"
                      style={{ background: swatch(item) }}
                      aria-hidden="true"
                    />
                    <span className="layer-item__text">
                      <span className="layer-item__label">{layerLabel(item)}</span>
                      <span className="layer-item__meta">
                        {item.role === 'input' ? 'Input' : 'Analysis output'}
                        {item.source_crs ? ` · ${item.source_crs}` : ''}
                        {item.source_resolution ? ` · ${item.source_resolution} m` : ''}
                      </span>
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </div>
      ))}
      <label className="opacity-control">
        <span>Opacity</span>
        <input
          type="range"
          min={10}
          max={100}
          value={Math.round(opacity * 100)}
          onChange={(event) => onOpacity(Number(event.target.value) / 100)}
        />
        <span className="mono small">{Math.round(opacity * 100)}%</span>
      </label>
    </section>
  )
}