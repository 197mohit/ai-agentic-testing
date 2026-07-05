import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useUIStore } from '@/store/ui'

export function useCandidates() {
  return useQuery({
    queryKey: ['knowledge', 'candidates'],
    queryFn: () => api.listCandidates(),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  })
}

export function useKnowledgeSummary() {
  return useQuery({
    queryKey: ['knowledge', 'summary'],
    queryFn: () => api.getKnowledgeSummary(),
    staleTime: 10_000,
    refetchOnWindowFocus: false,
  })
}

export function useReviewCandidate() {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)

  return useMutation({
    mutationFn: ({ rank, decision, notes, reviewer }: { rank: number; decision: string; notes: string; reviewer: string }) =>
      api.reviewCandidate(rank, decision, notes, reviewer),
    onSuccess: (_data, vars) => {
      qc.invalidateQueries({ queryKey: ['knowledge'] })
      const label = vars.decision === 'approved' ? 'Approved' : vars.decision === 'rejected' ? 'Rejected' : 'Skipped'
      addToast({ type: vars.decision === 'approved' ? 'success' : 'info', message: `${label} #${vars.rank}` })
    },
    onError: (e: Error) => addToast({ type: 'error', message: e.message }),
  })
}
