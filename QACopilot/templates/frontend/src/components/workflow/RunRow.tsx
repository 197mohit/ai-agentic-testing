import { Link } from 'react-router-dom'
import { RotateCcw, ExternalLink, Clock, Square } from 'lucide-react'
import { StatusBadge, StatusDot } from '@/components/ui/StatusBadge'
import { useRetryRun, useCancelRun } from '@/hooks/useRuns'
import { fmtRelative, fmtDuration, truncate, STAGE_LABELS } from '@/lib/utils'
import type { WorkflowRun } from '@/lib/types'

interface RunRowProps {
  run: WorkflowRun
}

export function RunRow({ run }: RunRowProps) {
  const { mutate: retry, isPending: retrying } = useRetryRun()
  const { mutate: cancel, isPending: cancelling } = useCancelRun()
  const canCancel = run.status === 'running' || run.status === 'queued'
  const config = (() => {
    try { return JSON.parse(run.config || '{}') } catch { return {} }
  })()

  return (
    <Link
      to={`/runs/${run.run_id}`}
      className="flex items-center gap-3 px-4 py-3 hover:bg-[#18181d] transition-colors group"
    >
      {/* Status dot */}
      <StatusDot status={run.status} />

      {/* Ticket + PR */}
      <div className="flex items-center gap-2 w-28 flex-shrink-0">
        <span className="font-semibold text-sm text-[#f0f0f3] font-mono">{run.jira_id}</span>
        {run.pr_url && (
          <a
            href={run.pr_url}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => e.stopPropagation()}
            className="inline-flex items-center gap-0.5 text-xs text-indigo-400 hover:text-indigo-300 bg-indigo-500/10 border border-indigo-500/20 rounded px-1.5 py-0.5"
          >
            <ExternalLink size={9} />
            PR
          </a>
        )}
      </div>

      {/* Service */}
      <span className="text-sm text-[#9090a0] w-36 truncate flex-shrink-0">
        {run.service || <span className="text-[#5a5a6a]">—</span>}
      </span>

      {/* Status badge */}
      <div className="w-24 flex-shrink-0">
        <StatusBadge status={run.status} />
      </div>

      {/* Stage */}
      <span className="text-xs text-[#5a5a6a] w-24 flex-shrink-0 font-mono">
        {run.current_stage ? STAGE_LABELS[run.current_stage] ?? run.current_stage : '—'}
      </span>

      {/* Duration */}
      <span className="text-xs text-[#5a5a6a] w-20 flex-shrink-0 flex items-center gap-1 font-mono">
        <Clock size={10} />
        {fmtDuration(run.started_at, run.status !== 'running' ? run.updated_at : undefined)}
      </span>

      {/* LLM */}
      <span className="text-xs text-[#5a5a6a] w-16 flex-shrink-0 font-mono">
        {config.llm || '—'}
      </span>

      {/* Error preview */}
      <div className="flex-1 min-w-0">
        {run.status === 'failed' && run.error && (
          <span className="text-xs text-red-400 truncate block font-mono">
            {truncate(run.error, 80)}
          </span>
        )}
      </div>

      {/* Time */}
      <span className="text-xs text-[#5a5a6a] flex-shrink-0 w-20 text-right">
        {fmtRelative(run.started_at)}
      </span>

      {/* Actions */}
      {canCancel && (
        <button
          onClick={(e) => {
            e.preventDefault()
            if (!window.confirm(`Cancel ${run.jira_id}? Workers will stop at the next checkpoint.`)) return
            cancel(run.run_id)
          }}
          disabled={cancelling}
          className="flex-shrink-0 btn-ghost text-xs py-1 px-2 text-amber-400/90 hover:text-amber-300 opacity-0 group-hover:opacity-100"
        >
          <Square size={12} />
          {cancelling ? '…' : 'Cancel'}
        </button>
      )}
      {run.status === 'failed' && (
        <button
          onClick={(e) => { e.preventDefault(); retry(run.run_id) }}
          disabled={retrying}
          className="flex-shrink-0 btn-ghost text-xs py-1 px-2 opacity-0 group-hover:opacity-100"
        >
          <RotateCcw size={12} />
          Retry
        </button>
      )}
    </Link>
  )
}
