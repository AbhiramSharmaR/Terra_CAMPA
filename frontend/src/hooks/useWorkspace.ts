import { useQuery } from '@tanstack/react-query'

import {
  fetchCandidates,
  fetchCharts,
  fetchLayers,
  fetchThumbnailMeta,
  fetchTimeseries,
  fetchVerdict,
  type CandidatesResponse,
  type ChartsResponse,
  type LayersResponse,
  type ThumbnailMeta,
  type TimeseriesResponse,
  type VerdictResponse,
} from '@/api/workspace'

export function useLayers(runId: string | undefined) {
  return useQuery<LayersResponse>({
    queryKey: ['workspace', 'layers', runId],
    enabled: Boolean(runId),
    queryFn: () => fetchLayers(runId as string),
  })
}

export function useTimeseries(runId: string | undefined) {
  return useQuery<TimeseriesResponse>({
    queryKey: ['workspace', 'timeseries', runId],
    enabled: Boolean(runId),
    queryFn: () => fetchTimeseries(runId as string),
  })
}

export function useCandidates(runId: string | undefined) {
  return useQuery<CandidatesResponse>({
    queryKey: ['workspace', 'candidates', runId],
    enabled: Boolean(runId),
    queryFn: () => fetchCandidates(runId as string),
  })
}

export function useCharts(runId: string | undefined) {
  return useQuery<ChartsResponse>({
    queryKey: ['workspace', 'charts', runId],
    enabled: Boolean(runId),
    queryFn: () => fetchCharts(runId as string),
  })
}

export function useVerdict(runId: string | undefined) {
  return useQuery<VerdictResponse>({
    queryKey: ['workspace', 'verdict', runId],
    enabled: Boolean(runId),
    queryFn: () => fetchVerdict(runId as string),
  })
}

export function useThumbnail(siteId: string | undefined) {
  return useQuery<ThumbnailMeta>({
    queryKey: ['workspace', 'thumbnail', siteId],
    enabled: Boolean(siteId),
    staleTime: 5 * 60_000,
    queryFn: () => fetchThumbnailMeta(siteId as string),
  })
}