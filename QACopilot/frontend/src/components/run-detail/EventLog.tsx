import { useState } from 'react'
import { ChevronDown, ChevronUp } from 'lucide-react'
import { cn, fmtTime, STAGE_LABELS } from '@/lib/utils'
import type { WorkflowEvent } from '@/lib/types'

const STATUS_COLOR: Record<string, string> = {
  started:   'text-blue-400',
  completed: 'text-emerald-400',
  failed:    'text-red-400',
}

interface EventLogProps {
  events: WorkflowEvent[]
}

export function EventLog({ events }: EventLogProps) {
  const [open, setOpen] = useState(false)
  if (!events.length) return null

  return (
    <div className="rounded-xl border border-[#33333d] bg-[#111114] overflow-hidden">
      <button
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between px-4 py-3 hover:bg-[#18181d] transition-colors"
      >
        <span className="text-sm font-medium text-[#f0f0f3]">
          Kafka Events
          <span className="ml-2 text-xs text-[#5a5a6a] font-normal">{events.length}</span>
        </span>
        {open ? <ChevronUp size={14} className="text-[#5a5a6a]" /> : <ChevronDown size={14} className="text-[#5a5a6a]" />}
      </button>
      {open && (
        <div className="border-t border-[#33333d] max-h-64 overflow-y-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-[#33333d] text-[#5a5a6a]">
                <th className="text-left px-4 py-2 font-medium w-20">Time</th>
                <th className="text-left px-4 py-2 font-medium w-28">Event</th>
                <th className="text-left px-4 py-2 font-medium w-24">Stage</th>
                <th className="text-left px-4 py-2 font-medium w-20">Status</th>
                <th className="text-left px-4 py-2 font-medium">Error</th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.event_id} className="border-b border-[#33333d]/40 hover:bg-[#18181d]">
                  <td className="px-4 py-2 font-mono text-[#5a5a6a]">{fmtTime(e.timestamp)}</td>
                  <td className="px-4 py-2 font-mono text-[#9090a0]">{e.event_type}</td>
                  <td className="px-4 py-2 text-[#9090a0]">{STAGE_LABELS[e.stage] ?? e.stage}</td>
                  <td className={cn('px-4 py-2 font-mono font-medium', STATUS_COLOR[e.status] ?? 'text-[#9090a0]')}>
                    {e.status}
                  </td>
                  <td className="px-4 py-2 text-red-400 font-mono truncate max-w-xs">
                    {e.error ?? ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
