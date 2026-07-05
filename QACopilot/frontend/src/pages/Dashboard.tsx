import { Link } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import { TriggerForm } from '@/components/workflow/TriggerForm'
import { RunRow } from '@/components/workflow/RunRow'
import { useRuns } from '@/hooks/useRuns'

export function Dashboard() {
  const { data: runs, isLoading } = useRuns(10)
  return (
    <div className="max-w-5xl mx-auto px-4 py-6 space-y-5">
      <TriggerForm />

      <div className="card overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3 border-b border-[#33333d]">
          <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest">Recent Runs</h2>
          <Link to="/runs" className="btn-ghost text-xs py-1 px-2">
            View all <ArrowRight size={11} />
          </Link>
        </div>

        {isLoading && (
          <div className="px-4 py-10 text-center text-xs text-[#5a5a6a]">Loading…</div>
        )}

        {!isLoading && !runs?.length && (
          <div className="px-4 py-10 text-center text-xs text-[#5a5a6a]">No runs yet.</div>
        )}

        {runs?.length ? (
          <div className="divide-y divide-[#33333d]/60">
            {/* Table header */}
            <div className="grid grid-cols-[16px_128px_144px_96px_96px_80px_64px_1fr_80px] gap-3 px-4 py-2 text-xs text-[#5a5a6a]">
              <span />
              <span>Ticket</span>
              <span>Service</span>
              <span>Status</span>
              <span>Stage</span>
              <span>Duration</span>
              <span>LLM</span>
              <span />
              <span className="text-right">When</span>
            </div>
            {runs.map((r) => (
              <RunRow key={r.run_id} run={r} />
            ))}
          </div>
        ) : null}
      </div>
    </div>
  )
}
