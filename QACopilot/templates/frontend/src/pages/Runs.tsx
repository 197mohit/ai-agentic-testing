import { useMemo } from 'react'
import { RunRow } from '@/components/workflow/RunRow'
import { useRuns } from '@/hooks/useRuns'
import { useUIStore } from '@/store/ui'

export function Runs() {
  const { data: runs, isLoading } = useRuns(100)
  const { statusFilter, searchQuery, serviceFilter } = useUIStore()

  const filtered = useMemo(() => {
    if (!runs) return []
    return runs.filter((r) => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false
      const q = searchQuery.toLowerCase()
      if (q && !r.jira_id.toLowerCase().includes(q) && !(r.service ?? '').toLowerCase().includes(q)) return false
      if (serviceFilter && !(r.service ?? '').toLowerCase().includes(serviceFilter.toLowerCase())) return false
      return true
    })
  }, [runs, statusFilter, searchQuery, serviceFilter])

  return (
    <div className="max-w-6xl mx-auto px-4 py-6">
      <div className="card overflow-hidden">
        <div className="px-4 py-3 border-b border-[#33333d]">
          <h1 className="text-sm font-semibold text-[#f0f0f3]">
            Run History
            {runs && <span className="ml-2 text-xs text-[#5a5a6a] font-normal">{runs.length} total</span>}
          </h1>
        </div>

        {/* Column headers */}
        <div className="grid grid-cols-[16px_128px_144px_96px_96px_80px_64px_1fr_80px_80px] gap-3 px-4 py-2 border-b border-[#33333d] text-xs text-[#5a5a6a]">
          <span />
          <span>Ticket</span>
          <span>Service</span>
          <span>Status</span>
          <span>Stage</span>
          <span>Duration</span>
          <span>LLM</span>
          <span>Error</span>
          <span className="text-right">When</span>
          <span />
        </div>

        {isLoading && (
          <div className="px-4 py-16 text-center text-xs text-[#5a5a6a]">Loading…</div>
        )}

        {!isLoading && !filtered.length && (
          <div className="px-4 py-16 text-center text-xs text-[#5a5a6a]">
            {runs?.length ? 'No runs match the current filters.' : 'No runs yet.'}
          </div>
        )}

        <div className="divide-y divide-[#33333d]/60">
          {filtered.map((r) => <RunRow key={r.run_id} run={r} />)}
        </div>
      </div>
    </div>
  )
}
