import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  createConsolidatedReport,
  fetchConsolidatedReports,
  fetchFallback,
  fetchPreflight,
  fetchProvenance,
  fetchRunReports,
  generateAssessmentReport,
  generatePipelineReport,
  startReplayRun,
  verifyProvenance,
  type FallbackResponse,
  type PreflightResponse,
  type ProvenanceResponse,
  type ReportRecord,
  type ReportsResponse,
  type VerifyResponse,
  type ConsolidatedResponse,
} from '@/api/workspace'

export function useRunReports(runId: string | undefined) {
  return useQuery<ReportsResponse>({
    queryKey: ['management', 'reports', runId],
    enabled: Boolean(runId),
    queryFn: () => fetchRunReports(runId as string),
  })
}

export function useConsolidatedReports() {
  return useQuery<ConsolidatedResponse>({
    queryKey: ['management', 'consolidated'],
    queryFn: fetchConsolidatedReports,
  })
}

export function useProvenance(runId: string | undefined) {
  return useQuery<ProvenanceResponse>({
    queryKey: ['management', 'provenance', runId],
    enabled: Boolean(runId),
    queryFn: () => fetchProvenance(runId as string),
  })
}

export function usePreflight() {
  return useQuery<PreflightResponse>({
    queryKey: ['management', 'preflight'],
    refetchInterval: 20_000,
    queryFn: fetchPreflight,
  })
}

export function useFallback(siteId: string | undefined) {
  return useQuery<FallbackResponse>({
    queryKey: ['management', 'fallback', siteId],
    enabled: Boolean(siteId),
    queryFn: () => fetchFallback(siteId as string),
  })
}

export function useGeneratePipelineReport(runId: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation<ReportRecord, Error, void>({
    mutationFn: () => generatePipelineReport(runId as string),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['management', 'reports', runId] })
    },
  })
}

export function useGenerateAssessmentReport(runId: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation<ReportRecord, Error, void>({
    mutationFn: () => generateAssessmentReport(runId as string),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['management', 'reports', runId] })
    },
  })
}

export function useVerifyProvenance(runId: string | undefined) {
  return useMutation<VerifyResponse, Error, void>({
    mutationFn: () => verifyProvenance(runId as string),
  })
}

export function useCreateConsolidatedReport() {
  const queryClient = useQueryClient()
  return useMutation<ReportRecord, Error, string[]>({
    mutationFn: (runIds: string[]) => createConsolidatedReport(runIds),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['management', 'consolidated'] })
    },
  })
}

export function useStartReplay(siteId: string | undefined) {
  return useMutation({
    mutationFn: (replayOf: string) => startReplayRun(siteId as string, replayOf),
  })
}
