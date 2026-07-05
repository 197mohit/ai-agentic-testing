import { Search, X } from 'lucide-react'
import { useUIStore } from '@/store/ui'
import { cn } from '@/lib/utils'
import type { RunStatus } from '@/lib/types'

const STATUSES: Array<{ value: RunStatus | 'all'; label: string }> = [
  { value: 'all',       label: 'All' },
  { value: 'running',   label: 'Running' },
  { value: 'completed', label: 'Done' },
  { value: 'failed',    label: 'Failed' },
  { value: 'queued',    label: 'Queued' },
]

export function RunFilters() {
  const { statusFilter, searchQuery, setStatusFilter, setSearchQuery } = useUIStore()
  return (
    <div className="flex items-center gap-3 px-4 py-3 border-b border-[#33333d]">
      {/* Search */}
      <div className="relative">
        <Search size={13} className="absolute left-3 top-1/2 -translate-y-1/2 text-[#5a5a6a]" />
        <input
          className="input pl-8 w-48 py-1.5 text-xs"
          placeholder="Search ticket, service…"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
        />
        {searchQuery && (
          <button onClick={() => setSearchQuery('')} className="absolute right-2 top-1/2 -translate-y-1/2 text-[#5a5a6a] hover:text-[#9090a0]">
            <X size={11} />
          </button>
        )}
      </div>

      {/* Status tabs */}
      <div className="flex items-center gap-1">
        {STATUSES.map((s) => (
          <button
            key={s.value}
            onClick={() => setStatusFilter(s.value)}
            className={cn(
              'px-3 py-1 rounded text-xs font-medium transition-colors',
              statusFilter === s.value
                ? 'bg-indigo-600/20 text-indigo-400 border border-indigo-500/30'
                : 'text-[#5a5a6a] hover:text-[#9090a0] hover:bg-[#18181d]',
            )}
          >
            {s.label}
          </button>
        ))}
      </div>
    </div>
  )
}
