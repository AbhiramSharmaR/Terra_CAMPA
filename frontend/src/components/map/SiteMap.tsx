import { useQueries } from '@tanstack/react-query'
import maplibregl, {
  type GeoJSONSource,
  type LngLatBoundsLike,
  type Map as MapLibreMap,
  type StyleSpecification,
} from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useMemo, useRef } from 'react'

import { fetchThumbnailMeta, thumbnailUrl } from '@/api/workspace'
import { useTheme } from '@/context/ThemeContext'
import { asBoundaryGeometry, geometryBbox } from '@/lib/boundary'
import type { SiteSummary } from '@/api/types'

type Props = {
  sites: SiteSummary[]
  selectedId?: string | null
  onSelect?: (siteId: string) => void
  height?: number
  showScaleBar?: boolean
  className?: string
}

const BACKGROUND: Record<string, string> = {
  field: '#f2efe4',
  canopy: '#12201a',
}

const SITE_COLORS: Record<string, string[]> = {
  field: ['#1F3D2B', '#B7791F', '#3F6E7A'],
  canopy: ['#A9B59B', '#D8A24A', '#6FA3B0'],
}

function featureCollection(sites: SiteSummary[], theme: string) {
  const colors = SITE_COLORS[theme] ?? SITE_COLORS.field
  const features = sites
    .map((site, index) => {
      const geometry = asBoundaryGeometry(site.boundary_geometry)
      if (!geometry) return null
      return {
        type: 'Feature' as const,
        properties: {
          site_id: site.site_id,
          site_name: site.display_name ?? site.site_name,
          color: colors[index % colors.length],
        },
        geometry,
      }
    })
    .filter((feature): feature is NonNullable<typeof feature> => feature !== null)

  return {
    type: 'FeatureCollection' as const,
    features,
  }
}

function boundsOf(sites: SiteSummary[]): LngLatBoundsLike | null {
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  let found = false
  for (const site of sites) {
    const geometry = asBoundaryGeometry(site.boundary_geometry)
    if (!geometry) continue
    const [a, b, c, d] = geometryBbox(geometry)
    minX = Math.min(minX, a)
    minY = Math.min(minY, b)
    maxX = Math.max(maxX, c)
    maxY = Math.max(maxY, d)
    found = true
  }
  if (!found) return null
  return [
    [minX, minY],
    [maxX, maxY],
  ]
}

export function SiteMap({
  sites,
  selectedId,
  onSelect,
  height = 380,
  showScaleBar = false,
  className,
}: Props) {
  const { theme } = useTheme()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const mapRef = useRef<MapLibreMap | null>(null)

  const data = useMemo(() => featureCollection(sites, theme), [sites, theme])
  const initialBounds = useMemo(() => boundsOf(sites), [sites])
  const hasGeometry = data.features.length > 0

  // Thumbnail metadata for every site, used as image sources beneath the
  // boundary outlines.
  const thumbnails = useQueries({
    queries: sites.map((site) => ({
      queryKey: ['workspace', 'thumbnail', site.site_id],
      queryFn: () => fetchThumbnailMeta(site.site_id),
      staleTime: 5 * 60_000,
      enabled: hasGeometry,
    })),
  })

  useEffect(() => {
    const container = containerRef.current
    if (!container || mapRef.current) return undefined
    if (!hasGeometry) return undefined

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
      bounds: initialBounds ?? undefined,
      fitBoundsOptions: { padding: 36, maxZoom: 13 },
      attributionControl: false,
      interactive: true,
    })
    mapRef.current = map

    if (showScaleBar) {
      map.addControl(new maplibregl.ScaleControl({ maxWidth: 120, unit: 'metric' }), 'bottom-left')
    }

    // Root-cause fix: MapLibre sets `.maplibregl-map { position: relative }`
    // after our stylesheet, so a single-class absolute rule loses and the map
    // collapses to zero height.  Enforce the size inline and keep it in sync.
    const enforceSize = () => {
      container.style.position = 'absolute'
      container.style.inset = '0'
      map.resize()
    }
    enforceSize()

    for (const event of ['load', 'idle'] as const) {
      map.on(event, () => {
        enforceSize()
        if (initialBounds) {
          map.fitBounds(initialBounds, { padding: 36, maxZoom: 13, duration: 0 })
        }
      })
    }

    const observer =
      typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => enforceSize()) : null
    if (observer) observer.observe(container)

    return () => {
      if (observer) observer.disconnect()
      map.remove()
      mapRef.current = null
    }
  }, [hasGeometry, initialBounds, showScaleBar, theme])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return undefined
    let cancelled = false

    const apply = () => {
      if (cancelled) return
      if (!map.getSource('campa-boundaries')) {
        map.addSource('campa-boundaries', { type: 'geojson', data })
        map.addLayer({
          id: 'campa-fill',
          type: 'fill',
          source: 'campa-boundaries',
          paint: {
            'fill-color': ['get', 'color'],
            'fill-opacity': 0,
          },
        })
        map.addLayer({
          id: 'campa-line',
          type: 'line',
          source: 'campa-boundaries',
          paint: {
            'line-color': ['get', 'color'],
            'line-width': ['case', ['==', ['get', 'site_id'], selectedId ?? ''], 2.6, 1.4],
            'line-opacity': 0,
          },
        })
        map.setPaintProperty('campa-fill', 'fill-opacity-transition', { duration: 600, delay: 0 })
        map.setPaintProperty('campa-line', 'line-opacity-transition', { duration: 700, delay: 0 })
        map.setPaintProperty('campa-line', 'line-width-transition', { duration: 250, delay: 0 })
        map.on('click', 'campa-fill', (event) => {
          const feature = event.features?.[0]
          const siteId = feature?.properties?.site_id
          if (typeof siteId === 'string' && onSelect) onSelect(siteId)
        })
        map.on('mouseenter', 'campa-fill', () => {
          map.getCanvas().style.cursor = 'pointer'
        })
        map.on('mouseleave', 'campa-fill', () => {
          map.getCanvas().style.cursor = ''
        })
        // Draw-in: fade the outlines in on the next frame.
        requestAnimationFrame(() => {
          if (cancelled || !map.getLayer('campa-fill')) return
          map.setPaintProperty('campa-fill', 'fill-opacity', [
            'case',
            ['==', ['get', 'site_id'], selectedId ?? ''],
            0.24,
            0.12,
          ])
          map.setPaintProperty('campa-line', 'line-opacity', 1)
        })
      } else {
        const source = map.getSource('campa-boundaries') as GeoJSONSource
        source.setData(data)
        map.setPaintProperty('campa-fill', 'fill-opacity', [
          'case',
          ['==', ['get', 'site_id'], selectedId ?? ''],
          0.24,
          0.12,
        ])
        map.setPaintProperty('campa-line', 'line-width', [
          'case',
          ['==', ['get', 'site_id'], selectedId ?? ''],
          2.6,
          1.4,
        ])
      }

      map.setPaintProperty('background', 'background-color', BACKGROUND[theme] ?? BACKGROUND.field)
    }

    if (map.isStyleLoaded()) apply()
    else map.once('load', apply)

    return () => {
      cancelled = true
    }
  }, [data, onSelect, selectedId, theme])

  // Thumbnail image sources beneath the boundaries (drawn in on load).
  useEffect(() => {
    const map = mapRef.current
    if (!map) return undefined
    let cancelled = false

    const apply = () => {
      if (cancelled) return
      sites.forEach((site, index) => {
        const meta = thumbnails[index]?.data
        if (!meta?.available || !meta.corners || meta.corners.length !== 4) return
        const sourceId = `thumb-${site.site_id}`
        const layerId = `thumb-layer-${site.site_id}`
        const [c0, c1, c2, c3] = meta.corners as [
          [number, number],
          [number, number],
          [number, number],
          [number, number],
        ]
        const coordinates: [
          [number, number],
          [number, number],
          [number, number],
          [number, number],
        ] = [c0, c1, c2, c3]
        if (map.getSource(sourceId)) {
          ;(map.getSource(sourceId) as maplibregl.ImageSource).setCoordinates(coordinates)
        } else {
          map.addSource(sourceId, {
            type: 'image',
            url: thumbnailUrl(site.site_id),
            coordinates,
          })
          map.addLayer(
            {
              id: layerId,
              type: 'raster',
              source: sourceId,
              paint: { 'raster-opacity': 0, 'raster-fade-duration': 0, 'raster-resampling': 'nearest' },
            },
            'campa-line',
          )
          requestAnimationFrame(() => {
            if (cancelled || !map.getLayer(layerId)) return
            map.setPaintProperty(layerId, 'raster-opacity', 0.95)
          })
        }
      })
    }

    if (map.isStyleLoaded()) apply()
    else map.once('load', apply)

    return () => {
      cancelled = true
    }
  }, [sites, thumbnails])

  const selected = sites.find((site) => site.site_id === selectedId)

  useEffect(() => {
    const map = mapRef.current
    if (!map || !selected) return
    const geometry = asBoundaryGeometry(selected.boundary_geometry)
    if (!geometry) return
    const [a, b, c, d] = geometryBbox(geometry)
    map.fitBounds(
      [
        [a, b],
        [c, d],
      ],
      { padding: 64, maxZoom: 14, duration: 650 },
    )
  }, [selected])

  if (!hasGeometry) {
    return (
      <div className={['map-frame', 'map-frame--empty', className].filter(Boolean).join(' ')} style={{ minHeight: height }}>
        <span className="eyebrow">No boundary geometry is available</span>
      </div>
    )
  }

  return (
    <div
      className={['map-frame', className].filter(Boolean).join(' ')}
      style={{ height }}
      data-testid="site-map"
    >
      <div
        ref={containerRef}
        className="map-frame__canvas"
        style={{ position: 'absolute', inset: 0 }}
      />
    </div>
  )
}
