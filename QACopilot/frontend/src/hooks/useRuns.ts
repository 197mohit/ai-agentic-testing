import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useUIStore } from '@/store/ui'

export function useRuns(limit = 50) {
  return useQuery({
    queryKey: ['runs', limit],
    queryFn: () => api.listRuns(limit),
    refetchInterval: 5000,
    staleTime: 2000,
  })
}

export function useCreateRun() {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)
  return useMutation({
    mutationFn: api.createRun,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['runs'] })
      addToast({ type: 'success', message: 'Pipeline queued' })
    },
    onError: (e: Error) => addToast({ type: 'error', message: e.message }),
  })
}

export function useRetryRun() {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)
  return useMutation({
    mutationFn: (id: string) => api.retryRun(id),
    onSuccess: (_data, id) => {
      qc.invalidateQueries({ queryKey: ['runs'] })
      qc.invalidateQueries({ queryKey: ['run', id] })
      addToast({ type: 'info', message: 'Run requeued' })
    },
    onError: (e: Error) => addToast({ type: 'error', message: e.message }),
  })
}

export function useCancelRun() {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)
  return useMutation({
    mutationFn: (id: string) => api.cancelRun(id),
    onSuccess: (data, id) => {
      qc.invalidateQueries({ queryKey: ['runs'] })
      qc.invalidateQueries({ queryKey: ['run', id] })
      if (data.cancelled) {
        addToast({
          type: 'info',
          message: data.already_cancelled ? 'Run was already cancelled' : 'Run cancelled',
        })
      } else {
        addToast({ type: 'info', message: data.message ?? 'Nothing to cancel' })
      }
    },
    onError: (e: Error) => addToast({ type: 'error', message: e.message }),
  })
}
