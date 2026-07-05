import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useUIStore } from '@/store/ui'

export function useDlq(limit = 50) {
  return useQuery({
    queryKey: ['dlq', limit],
    queryFn: () => api.listDlq(limit),
    refetchInterval: 15000,
    staleTime: 8000,
  })
}

export function useDlqCount() {
  const { data } = useDlq(100)
  return data?.filter((d) => d.status === 'dead').length ?? 0
}

export function useRequeueDlq() {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)
  return useMutation({
    mutationFn: (dlqId: string) => api.requeueDlq(dlqId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['dlq'] })
      qc.invalidateQueries({ queryKey: ['runs'] })
      addToast({ type: 'success', message: 'Event requeued' })
    },
    onError: (e: Error) => addToast({ type: 'error', message: e.message }),
  })
}
