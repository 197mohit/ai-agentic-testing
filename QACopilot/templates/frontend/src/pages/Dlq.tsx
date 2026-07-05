import { RefreshCw } from 'lucide-react'
import { DlqTable } from '@/components/dlq/DlqTable'
import { useDlq } from '@/hooks/useDlq'

export function Dlq() {
  const { data: events = [], isLoading, refetch, isFetching } = useDlq(100)
  const dead = events.filter((e) => e.status === 'dead').length

  return (
    <div className="max-w-5xl mx-auto px-4 py-6">
      <div className="card overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3 border-b border-[#33333d]">
          <div>
            <h1 className="text-sm font-semibold text-[#f0f0f3]">Dead Letter Queue</h1>
            <p className="text-xs text-[#5a5a6a] mt-0.5">
              {isLoading ? 'Loading…' : `${dead} dead · ${events.length - dead} requeued`}
            </p>
          </div>
          <button onClick={() => refetch()} disabled={isFetching} className="btn-ghost text-xs">
            <RefreshCw size={12} className={isFetching ? 'animate-spin' : ''} />
            Refresh
          </button>
        </div>
        {!isLoading && <DlqTable events={events} />}
      </div>
    </div>
  )
}
