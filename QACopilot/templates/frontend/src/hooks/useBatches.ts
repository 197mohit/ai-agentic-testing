import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useUIStore } from '@/store/ui'

export function useBatches(limit = 20) {
  return useQuery({
    queryKey: ['batches', limit],
    queryFn: () => api.listBatches(limit),
    refetchInterval: 5000,
    staleTime: 2000,
  })
}

export function useBatch(id: string) {
  return useQuery({
    queryKey: ['batch', id],
    queryFn: () => api.getBatch(id),
    refetchInterval: (q) => {
      const status = q.state.data?.status
      return status === 'context_building' || status === 'generating' ? 3000 : false
    },
    staleTime: 1000,
    enabled: !!id,
  })
}

export function useCreateBatch() {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)
  return useMutation({
    mutationFn: api.createBatch,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['batches'] })
      qc.invalidateQueries({ queryKey: ['runs'] })
      addToast({ type: 'success', message: 'Batch queued' })
    },
    onError: (e: Error) => addToast({ type: 'error', message: e.message }),
  })
}

export function useRetryBatch() {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)
  return useMutation({
    mutationFn: (id: string) => api.retryBatch(id),
    onSuccess: (_data, id) => {
      qc.invalidateQueries({ queryKey: ['batches'] })
      qc.invalidateQueries({ queryKey: ['batch', id] })
      qc.invalidateQueries({ queryKey: ['runs'] })
      addToast({ type: 'info', message: 'Batch retrying' })
    },
    onError: (e: Error) => addToast({ type: 'error', message: e.message }),
  })
}
