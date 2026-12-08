import { apiUrl } from './client'

export type PreviewLegend = {
  type: 'sequential' | 'diverging' | 'categorical'
  stops: Array<{ value?: number | null; color: string; label?: string | null }>
  min?: number | null
  max?: number | null
  units?: string | null
  subtraction_order?: string | null
  description?: string | null
}

export type PreviewRecord = {
  preview_id: string
  run_id: string
  source_artifact_id: string | null
  kind: string
  role: 'input' | 'output'
  relative_path: string
  url: string
  date: string | null
  period: string | null
  corners: number[][]
  legend: PreviewLegend
  source_crs: string | null
  source_resolution: number | null
  stretch: Record<string, number[]> | null
  sha256: string
  png_sha256: string
  source_path: string
  width: number
  height: number
  subtitle: string | null
}

export type LayerGroup = { role: 'input' | 'output'; label: string; items: PreviewRecord[] }

export type LayersResponse = {
  run_id: string
  available: boolean
  status: string
  reason?: string | null
  groups: LayerGroup[]
  dates: string[]
}

export type TimeseriesPoint = {
  // A missing period is emitted by the backend with only `season_year` and
  // `missing` set, so every field except `missing` is optional.
  season_year?: number | null
  season_start?: string | null
  season_end?: string | null
  is_baseline?: boolean | null
  date?: string | null
  plot?: Record<string, number | null> | null
  control?: Record<string, number | null> | null
  rainfall?: {
    mm?: number | null
    anomaly_pct?: number | null
    prev_monsoon_mm?: number | null
    prev_monsoon_anomaly_pct?: number | null
    units?: string
    aggregation?: string
  } | null
  missing: boolean
}

export type TimeseriesResponse = {
  run_id: string
  available: boolean
  status: string
  reason?: string | null
  source_artifact?: string | null
  source_csv?: string | null
  schema?: Array<{
    key: string
    label: string
    units?: string | null
    aggregation?: string | null
    derived?: boolean
    source_column?: string | null
  }>
  series: TimeseriesPoint[]
  missing_periods: TimeseriesPoint[]
  notes: string[]
}

export type CandidateFeature = {
  type: string
  geometry: unknown
  properties: Record<string, unknown> | null
}

export type CandidatesResponse = {
  run_id: string
  status: string
  reason?: string | null
  method?: string | null
  crs: string
  feature_count: number
  features: CandidateFeature[]
  note?: string | null
}

export type ChartRecord = {
  chart_id: string
  name: string
  title: string
  description: string
  url: string
  sha256: string
  size: number
  source_path: string
  shared_with: string[]
}

export type ChartsResponse = {
  run_id: string
  available: boolean
  status: string
  reason?: string | null
  charts: ChartRecord[]
}

export type ThumbnailMeta = {
  site_id: string
  available: boolean
  status: string
  reason?: string | null
  sensor?: string | null
  date?: string | null
  source?: string | null
  url?: string | null
  sha256?: string | null
  width?: number | null
  height?: number | null
  caption?: string | null
}

export type SampleResponse = {
  run_id: string
  artifact_id: string
  lon: number
  lat: number
  date?: string | null
  layer: string
  value: number | Record<string, number | null> | null
  bands?: Record<string, number | null> | null
  nodata: boolean
  outside_extent: boolean
  units?: string | null
}

export type VerdictGate = {
  check?: string
  passed?: boolean
  reason?: string
  value?: unknown
  source_key?: string
}

export type VerdictPayload = {
  state?: string
  confidence?: number | null
  confidence_label?: string | null
  phase_mode?: string
  headline?: string
  reasons?: string[]
  evidence?: Array<Record<string, unknown>>
  decision_trace?: VerdictGate[]
  data_quality?: Record<string, unknown>
  data_sufficiency?: { passed?: boolean; failed_gates?: string[] }
  evidence_summary?: Record<string, unknown>
  thresholds_used?: Record<string, number>
  limitations?: string[]
}

export type VerdictResponse = {
  run_id: string
  available: boolean
  reason?: string
  source_path?: string | null
  source_artifact_id?: string | null
  verdict?: VerdictPayload
}

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(apiUrl(path), { headers: { Accept: 'application/json' } })
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`)
  return (await response.json()) as T
}

export const fetchLayers = (runId: string) =>
  getJson<LayersResponse>(`/api/v1/runs/${runId}/layers`)
export const fetchTimeseries = (runId: string) =>
  getJson<TimeseriesResponse>(`/api/v1/runs/${runId}/timeseries`)
export const fetchCandidates = (runId: string) =>
  getJson<CandidatesResponse>(`/api/v1/runs/${runId}/candidates`)
export const fetchCharts = (runId: string) =>
  getJson<ChartsResponse>(`/api/v1/runs/${runId}/charts`)
export const fetchVerdict = (runId: string) =>
  getJson<VerdictResponse>(`/api/v1/runs/${runId}/verdict`)
export const fetchThumbnailMeta = (siteId: string) =>
  getJson<ThumbnailMeta>(`/api/v1/campa/sites/${siteId}/thumbnail/meta`)

export async function fetchSample(
  runId: string,
  artifactId: string,
  lon: number,
  lat: number,
): Promise<SampleResponse> {
  return getJson<SampleResponse>(
    `/api/v1/runs/${runId}/layers/${artifactId}/sample?lon=${lon}&lat=${lat}`,
  )
}

export const thumbnailUrl = (siteId: string) =>
  apiUrl(`/api/v1/campa/sites/${siteId}/thumbnail`)
export const previewUrl = (url: string) => apiUrl(url)