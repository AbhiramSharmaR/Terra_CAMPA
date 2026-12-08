import maplibregl, {
  type GeoJSONSource,
  type Map as MapLibreMap,
  type StyleSpecification,
} from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useMemo, useRef } from 'react'

import { previewUrl, type CandidateFeature, type PreviewRecord } from '@/api/workspace'
import { useTheme } from '@/context/ThemeContext'
import { asBoundaryGeometry, geometryBbox } from '@/lib/boundary'

type Props = {
  boundary: unknown
  candidates: CandidateFeature[]
  activePreview: PreviewRecord | null
  opacity: number
  reduceEffects: boolean
  highlightCandidate: number | null
  onSample: (lon: number, lat: number) => void
  onCandidate: (properties: Record<string, unknown>) => void
}

const BACKGROUND: Record<string, string> = {
  field: '#f2efe4',
  canopy: '#12201a',
}

const ACCENT: Record<string, string> = { field: '#1F3D2B', canopy: '#A9B59B' }

function candidateCollection(candidates: CandidateFeature[], highlight: number | null) {
  return {
    type: 'FeatureCollection' as const,
    features: candidates.map((feature, index) => ({
      type: 'Feature' as const,
      properties: { ...(feature.properties ?? {}), __index: index, __selected: index === highlight },
      geometry: feature.geometry as never,
    })),
  }
}

export function WorkspaceMap({
  boundary,
  candidates,
  activePreview,
  opacity,
  reduceEffects,
  highlightCandidate,
  onSample,
  onCandidate,
}: Props) {
  const { theme } = useTheme()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const mapRef = useRef<MapLibreMap | null>(null)
  const layerTick = useRef(0)
  const currentLayer = useRef<string | null>(null)

  const geometry = useMemo(() => asBoundaryGeometry(boundary), [boundary])
  const bounds = useMemo(() => (geometry ? geometryBbox(geometry) : null), [geometry])
  const candidatesData = useMemo(
    () => candidateCollection(candidates, highlightCandidate),
    [candidates, highlightCandidate],
  )

  useEffect(() => {
    const container = containerRef.current
    if (!container || mapRef.current) return undefined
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
      bounds: bounds
        ? [
            [bounds[0], bounds[1]],
            [bounds[2], bounds[3]],
          ]
        : undefined,
      fitBoundsOptions: { padding: 48, maxZoom: 15, duration: reduceEffects ? 0 : 900 },
      attributionControl: false,
      interactive: true,
    })
    mapRef.current = map
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 120, unit: 'metric' }), 'bottom-left')
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
    return () => {
      map.remove()
      mapRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Theme background.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const apply = () => {
      if (map.getLayer('background')) {
        map.setPaintProperty('background', 'background-color', BACKGROUND[theme] ?? BACKGROUND.field)
      }
    }
    if (map.isStyleLoaded()) apply()
    else map.once('load', apply)
  }, [theme])

  // Boundary line + candidate polygons.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return undefined
    const apply = () => {
      if (geometry && !map.getSource('boundary')) {
        map.addSource('boundary', {
          type: 'geojson',
          data: { type: 'Feature', properties: {}, geometry: geometry as never },
        })
        map.addLayer({
          id: 'boundary-line',
          type: 'line',
          source: 'boundary',
          paint: {
            'line-color': ACCENT[theme] ?? ACCENT.field,
            'line-width': 2.4,
            'line-opacity': reduceEffects ? 1 : 0,
          },
        })
        if (!reduceEffects) {
          map.setPaintProperty('boundary-line', 'line-opacity-transition', { duration: 700, delay: 0 })
          requestAnimationFrame(() => map.setPaintProperty('boundary-line', 'line-opacity', 1))
        }
      }
      if (!map.getSource('candidates')) {
        map.addSource('candidates', { type: 'geojson', data: candidatesData })
        map.addLayer({
          id: 'candidates-fill',
          type: 'fill',
          source: 'candidates',
          paint: {
            'fill-color': ['case', ['==', ['get', '__selected'], true], '#B7791F', '#9970ab'],
            'fill-opacity': 0.18,
          },
        })
        map.addLayer({
          id: 'candidates-line',
          type: 'line',
          source: 'candidates',
          paint: {
            'line-color': ['case', ['==', ['get', '__selected'], true], '#B7791F', '#6b4a80'],
            'line-width': ['case', ['==', ['get', '__selected'], true], 3, 1.6],
          },
        })
      } else {
        ;(map.getSource('candidates') as GeoJSONSource).setData(candidatesData)
      }
      map.on('click', (event) => {
        const hits = map.queryRenderedFeatures(event.point, {
          layers: ['candidates-fill'].filter((layer) => Boolean(map.getLayer(layer))),
        })
        if (hits.length > 0) {
          const properties = hits[0].properties
          if (properties) onCandidate(properties as Record<string, unknown>)
          return
        }
        onSample(event.lngLat.lng, event.lngLat.lat)
      })
      map.on('mouseenter', 'candidates-fill', () => {
        map.getCanvas().style.cursor = 'pointer'
      })
      map.on('mouseleave', 'candidates-fill', () => {
        map.getCanvas().style.cursor = ''
      })
    }
    if (map.isStyleLoaded()) apply()
    else map.once('load', apply)
    return undefined
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [geometry, candidatesData, theme, reduceEffects])

  // Active preview raster with a short crossfade.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return undefined
    const apply = () => {
      if (currentLayer.current && map.getLayer(currentLayer.current)) {
        map.removeLayer(currentLayer.current)
      }
      if (currentLayer.current && map.getSource(currentLayer.current)) {
        map.removeSource(currentLayer.current)
      }
      if (!activePreview) {
        currentLayer.current = null
        return
      }
      layerTick.current += 1
      const id = `preview-${layerTick.current % 2}`
      const url = `${previewUrl(activePreview.url)}?v=${activePreview.png_sha256.slice(0, 10)}`
      map.addSource(id, {
        type: 'image',
        url,
        coordinates: activePreview.corners as never,
      })
      map.addLayer({
        id,
        type: 'raster',
        source: id,
        paint: { 'raster-opacity': reduceEffects ? opacity : 0, 'raster-fade-duration': 0 },
      })
      if (!reduceEffects) {
        map.setPaintProperty(id, 'raster-opacity-transition', { duration: 250, delay: 0 })
        requestAnimationFrame(() => {
          if (map.getLayer(id)) map.setPaintProperty(id, 'raster-opacity', opacity)
        })
      }
      currentLayer.current = id
    }
    if (map.isStyleLoaded()) apply()
    else map.once('idle', apply)
    return undefined
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activePreview, reduceEffects])

  // Opacity updates without re-adding the layer.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const id = currentLayer.current
    if (id && map.getLayer(id)) {
      map.setPaintProperty(id, 'raster-opacity', reduceEffects ? opacity : opacity)
    }
  }, [opacity, reduceEffects])

  return (
    <div className="workspace-map" data-testid="workspace-map">
      <div ref={containerRef} className="workspace-map__canvas" />
    </div>
  )
}