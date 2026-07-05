import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Plus, Layers } from 'lucide-react'
import { useBatches, useCreateBatch } from '@/hooks/useBatches'
import { fmtRelative, fmtDuration, LLM_OPTIONS, ENV_OPTIONS } from '@/lib/utils'
import type { BatchRun } from '@/lib/types'

const BATCH_STATUS_LABELS: Record<string, string> = {
  context_building: 'Building',
  generating:       'Generating',
  completed:        'Completed',
  failed:           'Failed',
}

function BatchStatusBadge({ status }: { status: string }) {
  const color = {
    context_building: 'bg-blue-500/10 text-blue-400 border-blue-500/20',
    generating:       'bg-indigo-500/10 text-indigo-400 border-indigo-500/20',
    completed:        'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
    failed:           'bg-red-500/10 text-red-400 border-red-500/20',
  }[status] ?? 'bg-gray-500/10 text-gray-400 border-gray-500/20'
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium border ${color}`}>
      {BATCH_STATUS_LABELS[status] ?? status}
    </span>
  )
}

function ProgressBar({ ready, total }: { ready: number; total: number }) {
  const pct = total > 0 ? Math.round((ready / total) * 100) : 0
  return (
    <div className="flex items-center gap-2">
      <div className="flex-1 h-1 rounded-full bg-[#1e1e24] overflow-hidden">
        <div className="h-full bg-indigo-500 transition-all" style={{ width: `${pct}%` }} />
      </div>
      <span className="text-[10px] text-[#5a5a6a] font-mono w-10 text-right">{ready}/{total}</span>
    </div>
  )
}

function BatchRow({ batch }: { batch: BatchRun }) {
  return (
    <Link
      to={`/batches/${batch.batch_id}`}
      className="grid grid-cols-[1fr_120px_140px_96px_80px_80px] gap-3 px-4 py-3 text-xs hover:bg-[#111114] transition-colors items-center"
    >
      <div className="min-w-0">
        <div className="text-[#d0d0d8] font-medium truncate">
          {batch.name || <span className="text-[#5a5a6a] font-mono">{batch.batch_id.slice(0, 8)}</span>}
        </div>
        <div className="text-[#5a5a6a] font-mono text-[10px] mt-0.5 truncate">{batch.batch_id.slice(0, 16)}…</div>
      </div>
      <BatchStatusBadge status={batch.status} />
      <ProgressBar ready={batch.context_ready_count} total={batch.total_count} />
      <span className={`text-[10px] px-1.5 py-0.5 rounded border ${
        batch.on_context_failure === 'require_all'
          ? 'bg-amber-500/10 text-amber-400 border-amber-500/20'
          : 'bg-teal-500/10 text-teal-400 border-teal-500/20'
      }`}>
        {batch.on_context_failure === 'require_all' ? 'strict' : 'best_effort'}
      </span>
      <span className="text-[#5a5a6a] text-right">{fmtDuration(batch.started_at, batch.updated_at)}</span>
      <span className="text-[#5a5a6a] text-right">{fmtRelative(batch.started_at)}</span>
    </Link>
  )
}

function CreateBatchForm({ onClose }: { onClose: () => void }) {
  const create = useCreateBatch()
  const [ticketInput, setTicketInput] = useState('')
  const [name, setName] = useState('')
  const [service, setService] = useState('')
  const [llm, setLlm] = useState('')
  const [env, setEnv] = useState('')
  const [policy, setPolicy] = useState<'require_all' | 'best_effort'>('require_all')
  const [skipMemory, setSkipMemory] = useState(false)

  const jiraIds = ticketInput
    .split(/[\s,]+/)
    .map((s) => s.trim().toUpperCase())
    .filter(Boolean)

  function submit(e: React.FormEvent) {
    e.preventDefault()
    if (jiraIds.length < 2) return
    create.mutate(
      {
        name: name || null,
        jira_ids: jiraIds,
        service: service || null,
        on_context_failure: policy,
        llm: llm || null,
        skip_memory: skipMemory,
        environment: env || null,
      },
      { onSuccess: onClose },
    )
  }

  return (
    <form onSubmit={submit} className="card p-5 space-y-4">
      <h2 className="text-sm font-semibold text-[#f0f0f3] flex items-center gap-2">
        <Layers size={14} className="text-indigo-400" />
        New Batch Run
      </h2>

      <div className="space-y-3">
        <div>
          <label className="block text-[10px] font-semibold text-[#5a5a6a] uppercase tracking-widest mb-1">
            Jira Tickets <span className="text-red-400">*</span>
          </label>
          <textarea
            value={ticketInput}
            onChange={(e) => setTicketInput(e.target.value)}
            placeholder="PG-1234 PG-5678 PG-9012  (space, comma, or newline separated)"
            rows={3}
            className="w-full px-3 py-2 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] placeholder-[#5a5a6a] focus:outline-none focus:border-indigo-500/50 transition-colors resize-none font-mono"
          />
          {jiraIds.length > 0 && (
            <div className="mt-1 flex flex-wrap gap-1">
              {jiraIds.map((id) => (
                <span key={id} className="text-[10px] bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 rounded px-1.5 py-0.5 font-mono">{id}</span>
              ))}
              {jiraIds.length < 2 && (
                <span className="text-[10px] text-amber-400">Need at least 2 tickets</span>
              )}
            </div>
          )}
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-[10px] font-semibold text-[#5a5a6a] uppercase tracking-widest mb-1">Name</label>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Sprint-42 batch"
              className="w-full px-3 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] placeholder-[#5a5a6a] focus:outline-none focus:border-indigo-500/50 transition-colors"
            />
          </div>
          <div>
            <label className="block text-[10px] font-semibold text-[#5a5a6a] uppercase tracking-widest mb-1">Service</label>
            <input
              value={service}
              onChange={(e) => setService(e.target.value)}
              placeholder="auto-detect"
              className="w-full px-3 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] placeholder-[#5a5a6a] focus:outline-none focus:border-indigo-500/50 transition-colors"
            />
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-[10px] font-semibold text-[#5a5a6a] uppercase tracking-widest mb-1">LLM</label>
            <select
              value={llm}
              onChange={(e) => setLlm(e.target.value)}
              className="w-full px-3 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] focus:outline-none focus:border-indigo-500/50 transition-colors"
            >
              {LLM_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </div>
          <div>
            <label className="block text-[10px] font-semibold text-[#5a5a6a] uppercase tracking-widest mb-1">Environment</label>
            <select
              value={env}
              onChange={(e) => setEnv(e.target.value)}
              className="w-full px-3 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] focus:outline-none focus:border-indigo-500/50 transition-colors"
            >
              <option value="">None</option>
              {ENV_OPTIONS.map((e) => <option key={e} value={e}>{e}</option>)}
            </select>
          </div>
        </div>

        <div>
          <label className="block text-[10px] font-semibold text-[#5a5a6a] uppercase tracking-widest mb-1.5">
            Context Failure Policy
          </label>
          <div className="flex gap-2">
            {(['require_all', 'best_effort'] as const).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setPolicy(p)}
                className={`flex-1 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                  policy === p
                    ? 'bg-indigo-600/20 text-indigo-300 border-indigo-500/40'
                    : 'bg-[#111114] text-[#5a5a6a] border-[#33333d] hover:text-[#d0d0d8]'
                }`}
              >
                {p === 'require_all' ? 'Strict (all must pass)' : 'Best-effort (partial OK)'}
              </button>
            ))}
          </div>
          <p className="mt-1 text-[10px] text-[#5a5a6a]">
            {policy === 'require_all'
              ? 'If any Jira fails context prep, the entire batch fails.'
              : 'Jiras that complete context prep proceed to generation even if others fail.'}
          </p>
        </div>

        <label className="flex items-center gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={skipMemory}
            onChange={(e) => setSkipMemory(e.target.checked)}
            className="rounded"
          />
          <span className="text-xs text-[#5a5a6a]">Skip memory update</span>
        </label>
      </div>

      <div className="flex gap-2 pt-1">
        <button
          type="submit"
          disabled={jiraIds.length < 2 || create.isPending}
          className="btn-primary text-xs px-4 py-1.5 disabled:opacity-40"
        >
          {create.isPending ? 'Queuing…' : `Queue ${jiraIds.length} tickets`}
        </button>
        <button type="button" onClick={onClose} className="btn-ghost text-xs px-3 py-1.5">
          Cancel
        </button>
      </div>
    </form>
  )
}

export function Batches() {
  const { data: batches, isLoading } = useBatches(50)
  const [showForm, setShowForm] = useState(false)

  return (
    <div className="max-w-5xl mx-auto px-4 py-6 space-y-5">
      {showForm ? (
        <CreateBatchForm onClose={() => setShowForm(false)} />
      ) : (
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-sm font-semibold text-[#f0f0f3]">Batch Runs</h1>
            <p className="text-[10px] text-[#5a5a6a] mt-0.5">Parallel multi-Jira orchestration</p>
          </div>
          <button onClick={() => setShowForm(true)} className="btn-primary text-xs flex items-center gap-1.5">
            <Plus size={12} />
            New Batch
          </button>
        </div>
      )}

      <div className="card overflow-hidden">
        <div className="grid grid-cols-[1fr_120px_140px_96px_80px_80px] gap-3 px-4 py-2 border-b border-[#33333d] text-[10px] text-[#5a5a6a] font-semibold uppercase tracking-widest">
          <span>Batch</span>
          <span>Status</span>
          <span>Progress</span>
          <span>Policy</span>
          <span>Duration</span>
          <span className="text-right">When</span>
        </div>

        {isLoading && (
          <div className="px-4 py-16 text-center text-xs text-[#5a5a6a]">Loading…</div>
        )}
        {!isLoading && !batches?.length && (
          <div className="px-4 py-16 text-center text-xs text-[#5a5a6a]">No batch runs yet.</div>
        )}

        <div className="divide-y divide-[#33333d]/60">
          {batches?.map((b) => <BatchRow key={b.batch_id} batch={b} />)}
        </div>
      </div>
    </div>
  )
}
