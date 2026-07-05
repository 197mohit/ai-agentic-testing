import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'

export function useRun(id: string) {
  return useQuery({
    queryKey: ['run', id],
    queryFn: () => api.getRun(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      if (!status || status === 'completed' || status === 'failed') return false
      return 3000
    },
    staleTime: 1000,
    enabled: !!id,
  })
}

export function useRunEvents(id: string) {
  return useQuery({
    queryKey: ['run-events', id],
    queryFn: () => api.getEvents(id),
    refetchInterval: 3000,
    staleTime: 1000,
    enabled: !!id,
  })
}

export function useRunArtifacts(id: string, enabled = true, runStatus?: string) {
  const isLive = runStatus === 'running' || runStatus === 'queued'
  return useQuery({
    queryKey: ['run-artifacts', id],
    queryFn: () => api.getArtifacts(id),
    staleTime: isLive ? 1000 : 10000,
    refetchInterval: isLive ? 3000 : false,
    enabled: !!id && enabled,
  })
}

export function useRunTokens(id: string, enabled = true) {
  return useQuery({
    queryKey: ['run-tokens', id],
    queryFn: () => api.getTokens(id),
    staleTime: 10000,
    enabled: !!id && enabled,
  })
}
