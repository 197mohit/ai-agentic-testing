import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useDlqCount } from './useDlq'
import { useRuns } from './useRuns'

export function useSystemStatus() {
  const health = useQuery({
    queryKey: ['health'],
    queryFn: api.health,
    refetchInterval: 10000,
    staleTime: 5000,
    retry: 1,
  })

  const { data: runs } = useRuns(50)
  const dlqCount = useDlqCount()

  const activeRuns = runs?.filter((r) => r.status === 'running').length ?? 0
  const connected = health.data?.status === 'ok'

  return {
    connected,
    activeRuns,
    dlqCount,
    version: health.data?.version,
  }
}
