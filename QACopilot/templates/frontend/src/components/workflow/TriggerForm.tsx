import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Play, ChevronDown, ChevronUp } from 'lucide-react'
import { useCreateRun } from '@/hooks/useRuns'
import { cn, LLM_OPTIONS, ENV_OPTIONS } from '@/lib/utils'

export function TriggerForm() {
  const navigate = useNavigate()
  const { mutateAsync: createRun, isPending } = useCreateRun()
  const [advanced, setAdvanced] = useState(false)
  const [form, setForm] = useState({
    jira_id: '',
    service: '',
    llm: '',
    environment: '',
    mode: 'full' as 'plan' | 'full',
    skip_memory: false,
    max_repair_attempts: 1,
    compile_gate_enabled: true,
  })
  const [error, setError] = useState('')

  function set<K extends keyof typeof form>(k: K, v: typeof form[K]) {
    setForm((f) => ({ ...f, [k]: v }))
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    if (!/^[A-Z]+-\d+$/.test(form.jira_id.trim())) {
      setError('Ticket must match format PG-1234')
      return
    }
    try {
      const res = await createRun({
        jira_id: form.jira_id.trim(),
        service: form.service || null,
        llm: form.llm || null,
        full: form.mode === 'full',
        skip_memory: form.skip_memory,
        max_repair_attempts: form.max_repair_attempts,
        compile_gate_enabled: form.compile_gate_enabled,
        environment: form.environment || null,
      })
      setForm((f) => ({ ...f, jira_id: '' }))
      navigate(`/runs/${res.run_id}`)
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Unknown error')
    }
  }

  return (
    <div className="card p-5">
      <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest mb-4">
        Trigger New Run
      </h2>

      <form onSubmit={submit} className="space-y-4">
        {/* Row 1 */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <div>
            <label className="label">Ticket *</label>
            <input
              className="input font-mono"
              placeholder="PG-2157"
              value={form.jira_id}
              onChange={(e) => set('jira_id', e.target.value.toUpperCase())}
              required
            />
          </div>
          <div>
            <label className="label">Service</label>
            <input
              className="input"
              placeholder="merchant-status"
              value={form.service}
              onChange={(e) => set('service', e.target.value)}
            />
          </div>
          <div>
            <label className="label">Environment</label>
            <select
              className="input"
              value={form.environment}
              onChange={(e) => set('environment', e.target.value)}
            >
              <option value="">default (ite)</option>
              {ENV_OPTIONS.map((env) => (
                <option key={env} value={env}>{env}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="label">LLM</label>
            <select
              className="input"
              value={form.llm}
              onChange={(e) => set('llm', e.target.value)}
            >
              {LLM_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
        </div>

        {/* Pipeline mode */}
        <div className="flex items-center gap-1 p-1 bg-[#18181d] border border-[#33333d] rounded-lg w-fit">
          {(['plan', 'full'] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => set('mode', m)}
              className={cn(
                'px-4 py-1.5 rounded-md text-sm font-medium transition-colors',
                form.mode === m
                  ? 'bg-indigo-600 text-white shadow-sm'
                  : 'text-[#9090a0] hover:text-[#f0f0f3]',
              )}
            >
              {m === 'plan' ? 'QA Plan only' : 'Full pipeline'}
            </button>
          ))}
        </div>

        {/* Advanced accordion */}
        <div>
          <button
            type="button"
            onClick={() => setAdvanced((v) => !v)}
            className="flex items-center gap-1.5 text-xs text-[#5a5a6a] hover:text-[#9090a0] transition-colors"
          >
            {advanced ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
            Advanced options
          </button>
          {advanced && (
            <div className="mt-3 grid grid-cols-2 md:grid-cols-3 gap-3 pl-4 border-l border-[#33333d]">
              <div>
                <label className="label">Max repair attempts</label>
                <input
                  type="number"
                  min={0}
                  max={2}
                  className="input w-20"
                  value={form.max_repair_attempts}
                  onChange={(e) =>
                    set('max_repair_attempts', Math.min(2, Math.max(0, parseInt(e.target.value) || 0)))
                  }
                />
                <p className="text-xs text-[#5a5a6a] mt-1">0–2</p>
              </div>
              <div className="flex flex-col gap-3">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    className="w-3.5 h-3.5 accent-indigo-500"
                    checked={!form.compile_gate_enabled}
                    onChange={(e) => set('compile_gate_enabled', !e.target.checked)}
                  />
                  <span className="text-sm text-[#9090a0]">Skip compile gate</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    className="w-3.5 h-3.5 accent-indigo-500"
                    checked={form.skip_memory}
                    onChange={(e) => set('skip_memory', e.target.checked)}
                  />
                  <span className="text-sm text-[#9090a0]">Skip memory update</span>
                </label>
              </div>
            </div>
          )}
        </div>

        {/* Submit */}
        <div className="flex items-center gap-3">
          <button type="submit" disabled={isPending} className="btn-primary">
            <Play size={13} />
            {isPending ? 'Queuing…' : 'Run Pipeline'}
          </button>
          {error && <p className="text-sm text-red-400">{error}</p>}
        </div>
      </form>
    </div>
  )
}
