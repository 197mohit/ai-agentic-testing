import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, ExternalLink, RotateCcw } from 'lucide-react'
import { useBatch, useRetryBatch } from '@/hooks/useBatches'
import { StatusBadge } from '@/components/ui/StatusBadge'
import { fmtRelative, fmtDuration, fmtDateTime } from '@/lib/utils'
import type { BatchMember } from '@/lib/types'

const BATCH_STATUS_COLORS: Record<string, string> = {
  context_building: 'text-blue-400',
  generating:       'text-indigo-400',
  completed:        'text-emerald-400',
  failed:           'text-red-400',
}

const BATCH_STATUS_LABELS: Record<string, string> = {
  context_building: 'Building Context',
  generating:       'Generating Tests',
  completed:        'Completed',
  failed:           'Failed',
}

function ContextStatusDot({ status }: { status: string }) {
  const cls = {
    pending: 'bg-gray-500',
    ready:   'bg-emerald-500',
    failed:  'bg-red-500',
  }[status] ?? 'bg-gray-500'
  return <span className={`w-2 h-2 rounded-full flex-shrink-0 ${cls}`} />
}

function MemberRow({ m }: { m: BatchMember }) {
  return (
    <div className="grid grid-cols-[120px_120px_96px_96px_96px_1fr_80px] gap-3 px-4 py-3 text-xs items-center hover:bg-[#111114] transition-colors">
      <span className="font-mono font-semibold text-[#d0d0d8]">{m.jira_id}</span>
      <span className="text-[#5a5a6a] truncate">{m.service || '—'}</span>

      {/* Context prep status */}
      <span className="flex items-center gap-1.5">
        <ContextStatusDot status={m.context_status} />
        <span className={
          m.context_status === 'ready'  ? 'text-emerald-400' :
          m.context_status === 'failed' ? 'text-red-400' : 'text-[#5a5a6a]'
        }>
          {m.context_status}
        </span>
      </span>

      {/* Run status */}
      {m.run_status ? (
        <StatusBadge status={m.run_status} />
      ) : (
        <span className="text-[#5a5a6a]">—</span>
      )}

      {/* Current stage */}
      <span className="text-[#5a5a6a]">{m.current_stage || '—'}</span>

      {/* Error / PR URL */}
      <div className="min-w-0">
        {m.pr_url ? (
          <a
            href={m.pr_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-indigo-400 hover:text-indigo-300 truncate"
          >
            PR <ExternalLink size={10} />
          </a>
        ) : m.error ? (
          <span className="text-red-400 truncate block" title={m.error}>{m.error}</span>
        ) : (
          <span className="text-[#5a5a6a]">—</span>
        )}
      </div>

      {/* Run detail link */}
      <div className="text-right">
        <Link
          to={`/runs/${m.run_id}`}
          className="text-[10px] text-[#5a5a6a] hover:text-indigo-400 font-mono"
        >
          {m.run_id.slice(0, 8)}
        </Link>
      </div>
    </div>
  )
}

export function BatchDetail() {
  const { batchId } = useParams<{ batchId: string }>()
  const { data: batch, isLoading } = useBatch(batchId ?? '')
  const retry = useRetryBatch()

  if (isLoading) {
    return <div className="px-8 py-16 text-center text-xs text-[#5a5a6a]">Loading…</div>
  }

  if (!batch) {
    return (
      <div className="px-8 py-16 text-center space-y-2">
        <p className="text-xs text-[#5a5a6a]">Batch not found.</p>
        <Link to="/batches" className="text-xs text-indigo-400 hover:text-indigo-300">← Back to Batches</Link>
      </div>
    )
  }

  const members = batch.members ?? []
  const readyCount  = members.filter((m) => m.context_status === 'ready').length
  const failedCount = members.filter((m) => m.context_status === 'failed').length
  const pct = batch.total_count > 0 ? Math.round((readyCount / batch.total_count) * 100) : 0

  return (
    <div className="max-w-6xl mx-auto px-4 py-6 space-y-5">
      {/* Header */}
      <div className="flex items-start gap-4">
        <Link to="/batches" className="mt-0.5 text-[#5a5a6a] hover:text-[#d0d0d8] transition-colors">
          <ArrowLeft size={14} />
        </Link>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-sm font-semibold text-[#f0f0f3] truncate">
              {batch.name || <span className="font-mono text-[#5a5a6a]">{batch.batch_id.slice(0, 16)}…</span>}
            </h1>
            <span className={`text-xs font-medium ${BATCH_STATUS_COLORS[batch.status] ?? 'text-[#5a5a6a]'}`}>
              {BATCH_STATUS_LABELS[batch.status] ?? batch.status}
            </span>
          </div>
          <p className="text-[10px] text-[#5a5a6a] font-mono mt-0.5">{batch.batch_id}</p>
        </div>
        {batch.status === 'failed' && (
          <button
            onClick={() => retry.mutate(batch.batch_id)}
            disabled={retry.isPending}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-indigo-600/15 text-indigo-400 border border-indigo-500/20 hover:bg-indigo-600/25 transition-colors disabled:opacity-40"
          >
            <RotateCcw size={12} className={retry.isPending ? 'animate-spin' : ''} />
            {retry.isPending ? 'Retrying…' : 'Retry Batch'}
          </button>
        )}
      </div>

      {/* Stats cards */}
      <div className="grid grid-cols-4 gap-3">
        {[
          { label: 'Total', value: batch.total_count },
          { label: 'Context Ready', value: readyCount, color: 'text-emerald-400' },
          { label: 'Failed', value: failedCount, color: failedCount > 0 ? 'text-red-400' : undefined },
          { label: 'Policy', value: batch.on_context_failure === 'require_all' ? 'Strict' : 'Best-effort', color: 'text-amber-400' },
        ].map(({ label, value, color }) => (
          <div key={label} className="card px-4 py-3">
            <div className="text-[10px] text-[#5a5a6a] uppercase tracking-widest mb-1">{label}</div>
            <div className={`text-lg font-semibold font-mono ${color ?? 'text-[#f0f0f3]'}`}>{value}</div>
          </div>
        ))}
      </div>

      {/* Progress bar */}
      <div className="card px-4 py-3 space-y-1.5">
        <div className="flex items-center justify-between text-[10px] text-[#5a5a6a]">
          <span>Context preparation progress</span>
          <span className="font-mono">{pct}%</span>
        </div>
        <div className="h-1.5 rounded-full bg-[#1e1e24] overflow-hidden">
          <div className="h-full bg-indigo-500 transition-all" style={{ width: `${pct}%` }} />
        </div>
        <div className="flex items-center justify-between text-[10px] text-[#5a5a6a]">
          <span>Started {fmtRelative(batch.started_at)} · {fmtDateTime(batch.started_at)}</span>
          <span>Duration: {fmtDuration(batch.started_at, batch.updated_at)}</span>
        </div>
      </div>

      {batch.error && (
        <div className="card px-4 py-3 border border-red-500/20 bg-red-500/5">
          <p className="text-xs text-red-400 font-mono">{batch.error}</p>
        </div>
      )}

      {/* Members table */}
      <div className="card overflow-hidden">
        <div className="px-4 py-3 border-b border-[#33333d]">
          <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest">
            Members ({members.length})
          </h2>
        </div>

        <div className="grid grid-cols-[120px_120px_96px_96px_96px_1fr_80px] gap-3 px-4 py-2 border-b border-[#33333d] text-[10px] text-[#5a5a6a] font-semibold uppercase tracking-widest">
          <span>Ticket</span>
          <span>Service</span>
          <span>Context</span>
          <span>Run Status</span>
          <span>Stage</span>
          <span>Error / PR</span>
          <span className="text-right">Run ID</span>
        </div>

        {!members.length && (
          <div className="px-4 py-10 text-center text-xs text-[#5a5a6a]">No members.</div>
        )}

        <div className="divide-y divide-[#33333d]/60">
          {members.map((m) => <MemberRow key={m.run_id} m={m} />)}
        </div>
      </div>
    </div>
  )
}
