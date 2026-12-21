import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import { api } from '@/api/client'
import type {
  ArtifactListResponse,
  CancelResponse,
  HealthResponse,
  JobResponse,
  MonitoringEntry,
  RunDetailResponse,
  RunSummary,
  SiteDetail,
  SiteSummary,
} from '@/api/types'

function describeError(error: unknown): string {
  if (typeof error === 'string') return error
  if (error && typeof error === 'object' && 'detail' in error) {
    const detail = (error as { detail?: unknown }).detail
    if (typeof detail === 'string') return detail
    if (detail && typeof detail === 'object') {
      const message = (detail as { message?: unknown }).message
      if (typeof message === 'string') return message
      const reasons = (detail as { reasons?: unknown }).reasons
      if (Array.isArray(reasons) && reasons.length > 0) {
        return reasons.map((reason) => String(reason)).join('; ')
      }
    }
  }
  return 'The GeoCAM API request did not succeed.'
}

export function useSites() {
  return useQuery<SiteSummary[]>({
    queryKey: ['campa', 'sites'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/campa/sites')
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
  })
}

export function useSite(siteId: string | undefined) {
  return useQuery<SiteDetail>({
    queryKey: ['campa', 'site', siteId],
    enabled: Boolean(siteId),
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/campa/sites/{site_id}', {
        params: { path: { site_id: siteId as string } },
      })
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
  })
}

export function useHealth() {
  return useQuery<HealthResponse>({
    queryKey: ['campa', 'health'],
    refetchInterval: 10_000,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/health')
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
  })
}

export function useRuns() {
  return useQuery<RunSummary[]>({
    queryKey: ['campa', 'runs'],
    refetchInterval: 5_000,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/runs')
      if (!response.ok || !data) throw new Error(describeError(error))
      return data.runs
    },
  })
}

export function useSiteRuns(siteId: string | undefined) {
  return useQuery<RunSummary[]>({
    queryKey: ['campa', 'site', siteId, 'runs'],
    enabled: Boolean(siteId),
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/v1/campa/sites/{site_id}/runs',
        { params: { path: { site_id: siteId as string } } },
      )
      if (!response.ok || !data) throw new Error(describeError(error))
      return data.runs
    },
  })
}

export function useMonitoring() {
  return useQuery<MonitoringEntry[]>({
    queryKey: ['campa', 'monitoring'],
    refetchInterval: 5_000,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/monitoring')
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
  })
}

export function useRun(runId: string | undefined) {
  return useQuery<RunDetailResponse>({
    queryKey: ['campa', 'run', runId],
    enabled: Boolean(runId),
    refetchInterval: (query) => {
      const status = query.state.data?.run.status
      if (status && ['completed', 'failed', 'cancelled', 'interrupted'].includes(status)) {
        return false
      }
      return 3000
    },
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/runs/{run_id}', {
        params: { path: { run_id: runId as string } },
      })
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
  })
}

const TERMINAL_STATUSES = new Set(['completed', 'failed', 'cancelled', 'interrupted'])

export function useJob(runId: string | undefined, enabled = true) {
  return useQuery<JobResponse>({
    queryKey: ['campa', 'job', runId],
    enabled: Boolean(runId) && enabled,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      if (status && ['completed', 'failed', 'cancelled'].includes(status)) return false
      return 1500
    },
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/jobs/{run_id}', {
        params: { path: { run_id: runId as string } },
      })
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
  })
}

export function useRunArtifacts(runId: string | undefined) {
  return useQuery<ArtifactListResponse>({
    queryKey: ['campa', 'run', runId, 'artifacts'],
    enabled: Boolean(runId),
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/v1/runs/{run_id}/artifacts',
        { params: { path: { run_id: runId as string } } },
      )
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
  })
}

export function useStartRun(siteId: string) {
  const queryClient = useQueryClient()
  return useMutation<RunSummary, Error, void>({
    mutationFn: async () => {
      const { data, error, response } = await api.POST(
        '/api/v1/campa/sites/{site_id}/runs',
        {
          params: { path: { site_id: siteId } },
          body: {},
        },
      )
      if (!response.ok || !data) {
        const detail = (error as { detail?: unknown } | undefined)?.detail
        throw new Error(describeError(detail ?? error))
      }
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['campa', 'runs'] })
      void queryClient.invalidateQueries({ queryKey: ['campa', 'site', siteId, 'runs'] })
    },
  })
}

export function useCancelRun(runId: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation<CancelResponse, Error, void>({
    mutationFn: async () => {
      const { data, error, response } = await api.POST('/api/v1/jobs/{run_id}/cancel', {
        params: { path: { run_id: runId as string } },
      })
      if (!response.ok || !data) throw new Error(describeError(error))
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['campa', 'job', runId] })
    },
  })
}

export type RunLogState = {
  stdout: string[]
  stderr: string[]
}

/**
 * Poll the run log once per second while ``active`` is true and accumulate
 * real subprocess output.  No synthetic or typewriter lines are ever added;
 * the console shows exactly what the pipeline wrote.
 */
export function useRunLog(runId: string | undefined, active: boolean) {
  const [state, setState] = useState<RunLogState>({ stdout: [], stderr: [] })
  const offsets = useRef({ stdout: 0, stderr: 0 })

  useEffect(() => {
    offsets.current = { stdout: 0, stderr: 0 }
    setState({ stdout: [], stderr: [] })
  }, [runId])

  useEffect(() => {
    if (!runId) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined

    const fetchStream = async (stream: 'stdout' | 'stderr') => {
      const { data, response } = await api.GET('/api/v1/jobs/{run_id}/log', {
        params: {
          path: { run_id: runId },
          query: { stream, offset: offsets.current[stream], limit: 2000 },
        },
      })
      if (!response.ok || !data) return
      offsets.current[stream] = data.total
      if (data.lines.length > 0) {
        setState((previous) => ({
          ...previous,
          [stream]: [...previous[stream], ...data.lines],
        }))
      }
    }

    const tick = async () => {
      await Promise.all([fetchStream('stdout'), fetchStream('stderr')])
      if (!cancelled && active) {
        timer = setTimeout(tick, 1000)
      }
    }

    void tick()

    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [runId, active])

  return state
}

export function hasFixture(sites: SiteSummary[] | undefined): boolean {
  return Boolean(sites?.some((site) => site.is_fixture))
}

export function isTerminalStatus(status: string | undefined): boolean {
  return status ? TERMINAL_STATUSES.has(status) : false
}
