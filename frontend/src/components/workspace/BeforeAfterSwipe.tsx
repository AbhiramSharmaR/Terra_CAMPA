import maplibregl, { type Map as MapLibreMap, type StyleSpecification } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useMemo, useRef, useState } from 'react'

import { previewUrl, type PreviewRecord } from '@/api/workspace'
import { useTheme } from '@/context/ThemeContext'
import { asBoundaryGeometry, geometryBbox, type BoundaryGeometry } from '@/lib/boundary'

type Props = {
  boundary: unknown
  before: PreviewRecord | null
  after: PreviewRecord | null
  reduceEffects: boolean
}

const BACKGROUND: Record<string, string> = { field: '#f2efe4', canopy: '#12201a' }
const ACCENT: Record<string, string> = { field: '#1F3D2B', canopy: '#A9B59B' }

function buildMap(
  container: HTMLDivElement,
  geometry: BoundaryGeometry | null,
  preview: PreviewRecord | null,
  theme: string,
  reduceEffects: boolean,
): MapLibreMap {
  const style: StyleSpecification = {
    version: 8,
    sources: {},
    layers: [
      {
        id: 'background',
        type: 'background',
        paint: { 'background-color': BACKGROUND[theme] ?? BACKGROUND.field },
      },
    ],
  }
  const map = new maplibregl.Map({
    container,
    style,
    attributionControl: false,
    interactive: true,
  })
  map.on('load', () => {
    if (geometry) {
      const feature = {
        type: 'Feature' as const,
        properties: {},
        geometry: geometry as never,
      }
      map.addSource('boundary', { type: 'geojson', data: feature })
      map.addLayer({
        id: 'boundary-line',
        type: 'line',
        source: 'boundary',
        paint: { 'line-color': ACCENT[theme] ?? ACCENT.field, 'line-width': 2.2, 'line-opacity': 1 },
      })
      const box = geometryBbox(geometry)
      map.fitBounds(
        [
          [box[0], box[1]],
          [box[2], box[3]],
        ],
        { padding: 40, maxZoom: 15, duration: reduceEffects ? 0 : 700 },
      )
    }
    if (preview) {
      map.addSource('preview', {
        type: 'image',
        url: `${previewUrl(preview.url)}?v=${preview.png_sha256.slice(0, 10)}`,
        coordinates: preview.corners as never,
      })
      map.addLayer({
        id: 'preview',
        type: 'raster',
        source: 'preview',
        paint: { 'raster-opacity': 0.92, 'raster-fade-duration': 0 },
      })
    }
  })
  return map
}

/** Two synced MapLibre instances with a draggable divider and matching stretch. */
export function BeforeAfterSwipe({ boundary, before, after, reduceEffects }: Props) {
  const { theme } = useTheme()
  const baseRef = useRef<HTMLDivElement | null>(null)
  const overlayRef = useRef<HTMLDivElement | null>(null)
  const baseMap = useRef<MapLibreMap | null>(null)
  const overlayMap = useRef<MapLibreMap | null>(null)
  const syncing = useRef(false)
  const [divider, setDivider] = useState(50)

  const geometry = useMemo(() => asBoundaryGeometry(boundary), [boundary])

  useEffect(() => {
    if (!baseRef.current || !overlayRef.current) return undefined
    const base = buildMap(baseRef.current, geometry, after, theme, reduceEffects)
    const overlay = buildMap(overlayRef.current, geometry, before, theme, reduceEffects)
    baseMap.current = base
    overlayMap.current = overlay

    const sync = (from: MapLibreMap, to: MapLibreMap) => () => {
      if (syncing.current) return
      syncing.current = true
      to.jumpTo({
        center: from.getCenter(),
        zoom: from.getZoom(),
        bearing: from.getBearing(),
        pitch: from.getPitch(),
      })
      syncing.current = false
    }
    const a = sync(base, overlay)
    const b = sync(overlay, base)
    base.on('move', a)
    overlay.on('move', b)
    return () => {
      base.off('move', a)
      overlay.off('move', b)
      base.remove()
      overlay.remove()
      baseMap.current = null
      overlayMap.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [geometry, before?.preview_id, after?.preview_id, reduceEffects, theme])

  return (
    <div className="swipe" data-testid="before-after-swipe">
      <div className="swipe__label swipe__label--left">
        <strong>Before</strong>
        <span>{before?.date || before?.period || 'n/a'}</span>
      </div>
      <div className="swipe__label swipe__label--right">
        <strong>After</strong>
        <span>{after?.date || after?.period || 'n/a'}</span>
      </div>
      <div className="swipe__base" ref={baseRef} />
      <div
        className="swipe__overlay"
        ref={overlayRef}
        style={{ clipPath: `inset(0 ${100 - divider}% 0 0)` }}
      />
      <div className="swipe__divider" style={{ left: `${divider}%` }} aria-hidden="true" />
      <input
        className="swipe__range"
        type="range"
        min={0}
        max={100}
        value={divider}
        aria-label="Before/after divider"
        onChange={(event) => setDivider(Number(event.target.value))}
      />
    </div>
  )
}