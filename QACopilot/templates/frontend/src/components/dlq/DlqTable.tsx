import { useState } from 'react'
import { Link } from 'react-router-dom'
import { RotateCcw, ChevronDown, ChevronUp } from 'lucide-react'
import { cn, fmtRelative, STAGE_LABELS } from '@/lib/utils'
import { useRequeueDlq } from '@/hooks/useDlq'
import type { DlqEvent } from '@/lib/types'

function DlqRow({ d }: { d: DlqEvent }) {
  const [expanded, setExpanded] = useState(false)
  const { mutate: requeue, isPending } = useRequeueDlq()

  return (
    <>
      <tr className={cn(
        'border-b border-[#33333d]/60 hover:bg-[#18181d] transition-colors',
        d.status === 'requeued' && 'opacity-50',
      )}>
        <td className="px-4 py-3">
          <Link to={`/runs/${d.run_id}`} className="font-semibold font-mono text-sm text-[#f0f0f3] hover:text-indigo-400">
            {d.jira_id}
          </Link>
        </td>
        <td className="px-4 py-3 text-xs font-mono text-[#5a5a6a]">
          {d.run_id.slice(0, 8)}…
        </td>
        <td className="px-4 py-3 text-xs text-[#9090a0]">
          {STAGE_LABELS[d.stage] ?? d.stage}
        </td>
        <td className="px-4 py-3 max-w-xs">
          <div className="flex items-start gap-1">
            <button onClick={() => setExpanded((v) => !v)} className="mt-0.5 flex-shrink-0 text-[#5a5a6a] hover:text-[#9090a0]">
              {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
            </button>
            <span className={cn('text-xs font-mono text-red-400', !expanded && 'truncate')}>{d.error}</span>
          </div>
        </td>
        <td className="px-4 py-3 text-xs text-[#5a5a6a] whitespace-nowrap">
          {fmtRelative(d.received_at)}
        </td>
        <td className="px-4 py-3 text-right">
          {d.status === 'requeued' ? (
            <span className="text-xs text-[#5a5a6a]">requeued</span>
          ) : (
            <button
              disabled={isPending}
              onClick={() => requeue(d.dlq_id)}
              className="inline-flex items-center gap-1 text-xs text-amber-400 hover:text-amber-300 font-medium disabled:opacity-40"
            >
              <RotateCcw size={11} />
              Requeue
            </button>
          )}
        </td>
      </tr>
    </>
  )
}

interface DlqTableProps {
  events: DlqEvent[]
}

export function DlqTable({ events }: DlqTableProps) {
  if (!events.length) {
    return (
      <div className="flex flex-col items-center justify-center py-20 text-[#5a5a6a]">
        <span className="text-3xl mb-3">✓</span>
        <p className="text-sm">No dead-letter events. All pipelines healthy.</p>
      </div>
    )
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full">
        <thead>
          <tr className="border-b border-[#33333d] text-[#5a5a6a] text-xs">
            <th className="text-left px-4 py-2 font-medium">Ticket</th>
            <th className="text-left px-4 py-2 font-medium">Run ID</th>
            <th className="text-left px-4 py-2 font-medium">Stage</th>
            <th className="text-left px-4 py-2 font-medium">Error</th>
            <th className="text-left px-4 py-2 font-medium">Received</th>
            <th className="text-right px-4 py-2 font-medium">Action</th>
          </tr>
        </thead>
        <tbody>
          {events.map((d) => <DlqRow key={d.dlq_id} d={d} />)}
        </tbody>
      </table>
    </div>
  )
}
