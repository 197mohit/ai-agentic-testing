import { useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import {
  ArrowLeft, ExternalLink, RotateCcw, Download,
  ChevronRight, Clock, User, Square,
} from 'lucide-react'
import { StatusBadge } from '@/components/ui/StatusBadge'
import { PipelineTimeline } from '@/components/run-detail/PipelineTimeline'
import { PipelineProgress } from '@/components/run-detail/PipelineProgress'
import { SummaryCards } from '@/components/run-detail/SummaryCards'
import { DeploymentPanel } from '@/components/run-detail/DeploymentPanel'
import { TokenUsage } from '@/components/run-detail/TokenUsage'
import { EventLog } from '@/components/run-detail/EventLog'
import { WorkerLogs } from '@/components/run-detail/WorkerLogs'
import { useRun, useRunEvents, useRunArtifacts, useRunTokens } from '@/hooks/useRun'
import { useRetryRun, useCancelRun } from '@/hooks/useRuns'
import { useUIStore } from '@/store/ui'
import { fmtDateTime, fmtDuration, fmtRelative, truncate, STAGE_LABELS, regressionAllureUrl } from '@/lib/utils'
import { cn } from '@/lib/utils'
import type { RunArtifacts } from '@/lib/types'

type TabId = 'overview' | 'pipeline' | 'logs' | 'artifacts' | 'kafka' | 'deployment' | 'allure' | 'tokens'

const TABS: { id: TabId; label: string }[] = [
  { id: 'overview',    label: 'Overview' },
  { id: 'pipeline',    label: 'Pipeline' },
  { id: 'logs',        label: 'Logs' },
  { id: 'artifacts',   label: 'Artifacts' },
  { id: 'kafka',       label: 'Kafka Events' },
  { id: 'deployment',  label: 'Deployment' },
  { id: 'allure',      label: 'Allure Report' },
  { id: 'tokens',      label: 'Token Usage' },
]

function ArtifactTree({ data }: { data: RunArtifacts }) {
  return (
    <div className="space-y-3">
      {(Object.entries(data) as [string, unknown][]).map(([key, val]) => (
        <details key={key} className="group">
          <summary className="flex items-center gap-2 cursor-pointer px-4 py-3 bg-[#18181d] rounded-lg hover:bg-[#1e1e24] transition-colors list-none">
            <ChevronRight size={12} className="text-[#5a5a6a] group-open:rotate-90 transition-transform" />
            <span className="text-xs font-medium text-[#c0c0cc]">{STAGE_LABELS[key] ?? key}</span>
          </summary>
          <pre className="mt-2 p-4 rounded-lg bg-[#0d0d10] border border-[#33333d] text-[10px] text-[#9090a0] font-mono overflow-auto max-h-64">
            {JSON.stringify(val, null, 2)}
          </pre>
        </details>
      ))}
    </div>
  )
}

function KafkaEventsTab({ events }: { events: ReturnType<typeof useRunEvents>['data'] }) {
  if (!events?.length) return (
    <div className="text-center text-xs text-[#5a5a6a] py-16">No events recorded.</div>
  )
  return (
    <div className="rounded-xl border border-[#33333d] bg-[#111114] overflow-hidden">
      <table className="w-full text-xs">
        <thead>
          <tr className="border-b border-[#33333d] text-[#5a5a6a]">
            <th className="text-left px-4 py-2.5 font-medium w-20">Time</th>
            <th className="text-left px-4 py-2.5 font-medium w-40">Event</th>
            <th className="text-left px-4 py-2.5 font-medium w-24">Stage</th>
            <th className="text-left px-4 py-2.5 font-medium w-20">Status</th>
            <th className="text-left px-4 py-2.5 font-medium">Error</th>
          </tr>
        </thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.event_id} className="border-b border-[#33333d]/40 hover:bg-[#18181d]">
              <td className="px-4 py-2 font-mono text-[#5a5a6a]">{fmtDateTime(e.timestamp)}</td>
              <td className="px-4 py-2 font-mono text-[#9090a0] truncate max-w-[160px]">{e.event_type}</td>
              <td className="px-4 py-2 text-[#9090a0]">{STAGE_LABELS[e.stage] ?? e.stage}</td>
              <td className={cn('px-4 py-2 font-mono font-medium',
                e.status === 'completed' ? 'text-emerald-400'
                  : e.status === 'skipped' ? 'text-amber-400/90'
                  : e.status === 'failed' ? 'text-red-400'
                  : 'text-blue-400'
              )}>
                {e.status}
              </td>
              <td className="px-4 py-2 text-red-400 font-mono truncate max-w-xs">{e.error ?? ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function RunDetail() {
  const { runId } = useParams<{ runId: string }>()
  const [activeTab, setActiveTab] = useState<TabId>('overview')

  const { data: run, isLoading }   = useRun(runId!)
  const { data: events = [] }      = useRunEvents(runId!)
  const { data: artifacts }        = useRunArtifacts(runId!, !!run, run?.status)
  const { data: tokens }           = useRunTokens(runId!, !!run)
  const { mutate: retry, isPending: retrying } = useRetryRun()
  const { mutate: cancel, isPending: cancelling } = useCancelRun()
  const { addToast } = useUIStore()
  const canCancel = run?.status === 'running' || run?.status === 'queued'

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64 text-[#5a5a6a] text-sm">
        Loading…
      </div>
    )
  }

  if (!run) {
    return (
      <div className="max-w-4xl mx-auto px-4 py-10">
        <p className="text-red-400 text-sm">Run not found.</p>
        <Link to="/runs" className="btn-ghost mt-4 inline-flex">← Back to runs</Link>
      </div>
    )
  }

  const config = (() => { try { return JSON.parse(run.config || '{}') } catch { return {} } })()
  const isTerminal = run.status === 'completed' || run.status === 'failed'

  const kafkaCount = events.length
  const tabLabel = (t: { id: TabId; label: string }) => {
    if (t.id === 'kafka') return `${t.label} (${kafkaCount})`
    return t.label
  }

  function handleDownload() {
    const blob = new Blob([JSON.stringify(events, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${run?.run_id ?? runId}-events.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  const recentEvents = events.slice(-4)

  return (
    <div className="max-w-7xl mx-auto px-4 py-5 space-y-4">
      {/* Header */}
      <div className="flex items-start gap-3">
        <Link to="/runs" className="btn-ghost mt-0.5 p-1.5 flex-shrink-0">
          <ArrowLeft size={14} />
        </Link>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-3 flex-wrap">
            <span className="text-xl font-semibold text-[#f0f0f3] font-mono">{run.jira_id}</span>
            <StatusBadge status={run.status} />
            {run.status === 'running' && (
              <span className="text-xs text-blue-400 animate-pulse">polling…</span>
            )}
            {run.pr_url && (
              <a href={run.pr_url} target="_blank" rel="noreferrer"
                className="inline-flex items-center gap-1 text-xs text-indigo-400 hover:text-indigo-300 bg-indigo-500/10 border border-indigo-500/20 rounded px-2 py-1">
                <ExternalLink size={11} /> View PR
              </a>
            )}
          </div>
          <div className="flex items-center gap-4 mt-1.5 text-xs text-[#5a5a6a] font-mono flex-wrap">
            <span className="truncate max-w-[180px]">{run.run_id}</span>
            {run.service && <span className="text-[#9090a0]">{run.service}</span>}
            <span className="flex items-center gap-1">
              <Clock size={10} />
              {fmtDuration(run.started_at, isTerminal ? run.updated_at : undefined)}
            </span>
            <span>{fmtDateTime(run.started_at)}</span>
            <span className="flex items-center gap-1">
              <User size={10} />
              system
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-shrink-0">
          {canCancel && (
            <button
              disabled={cancelling}
              onClick={() => {
                if (!window.confirm('Cancel this run? Workers stop at the next checkpoint.')) return
                cancel(run.run_id)
              }}
              className="btn-ghost text-sm text-amber-400/90 hover:text-amber-300"
            >
              <Square size={13} />
              {cancelling ? 'Cancelling…' : 'Cancel'}
            </button>
          )}
          {run.status === 'failed' && (
            <button
              disabled={retrying}
              onClick={() => retry(run.run_id)}
              className="btn-ghost text-sm"
            >
              <RotateCcw size={13} />
              {retrying ? 'Retrying…' : 'Retry'}
            </button>
          )}
        </div>
      </div>

      {/* Error banner */}
      {run.error && (
        <div className="p-3 rounded-xl bg-red-500/10 border border-red-500/20">
          <p className="text-xs text-red-400 font-mono">{truncate(run.error, 300)}</p>
        </div>
      )}

      {/* Tab bar */}
      <div className="border-b border-[#33333d] flex gap-0 overflow-x-auto">
        {TABS.map((t) => (
          <button
            key={t.id}
            onClick={() => setActiveTab(t.id)}
            className={cn(
              'px-4 py-2 text-xs font-medium whitespace-nowrap transition-colors',
              activeTab === t.id
                ? 'text-indigo-400 border-b-2 border-indigo-500 -mb-px'
                : 'text-[#6a6a7a] hover:text-[#c0c0cc]',
            )}
          >
            {tabLabel(t)}
          </button>
        ))}
      </div>

      {/* Tab content */}
      {activeTab === 'overview' && (
        <div className="grid grid-cols-1 xl:grid-cols-[1fr_280px] gap-5">
          {/* Left column */}
          <div className="space-y-5">
            {/* Pipeline Progress */}
            <div className="card p-5">
              <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest mb-4">
                Pipeline Progress
              </h2>
              <PipelineProgress events={events} artifacts={artifacts} />
            </div>

            {/* Summary cards */}
            <SummaryCards run={run} events={events} artifacts={artifacts} />

            {/* Recent Kafka events */}
            {recentEvents.length > 0 && (
              <div className="card p-5">
                <div className="flex items-center justify-between mb-3">
                  <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest">
                    Recent Events
                  </h2>
                  <button
                    onClick={() => setActiveTab('kafka')}
                    className="text-[10px] text-indigo-400 hover:text-indigo-300 flex items-center gap-1"
                  >
                    View All Events <ChevronRight size={10} />
                  </button>
                </div>
                <div className="space-y-2">
                  {recentEvents.map((e) => (
                    <div key={e.event_id} className="flex items-center gap-3">
                      <div className={cn('w-1.5 h-1.5 rounded-full flex-shrink-0',
                        e.status === 'completed' ? 'bg-emerald-400'
                          : e.status === 'skipped' ? 'bg-amber-400'
                          : e.status === 'failed' ? 'bg-red-400'
                          : 'bg-blue-400',
                      )} />
                      <span className="text-xs text-[#9090a0] font-mono flex-1 truncate">{e.event_type}</span>
                      <span className="text-[10px] text-[#5a5a6a] flex-shrink-0">{fmtRelative(e.timestamp)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Right sidebar */}
          <div className="space-y-4">
            {/* Details */}
            <div className="card p-4 space-y-2">
              <h3 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest mb-3">Details</h3>
              {[
                ['Status', run.status],
                ['Stage', run.current_stage ?? '—'],
                ['LLM', config.llm ?? '—'],
                ['Environment', config.environment ?? '—'],
                ['Full pipeline', config.full ? 'yes' : 'no'],
                ['Repair attempts', String(config.max_repair_attempts ?? 1)],
                ['Started', fmtDateTime(run.started_at)],
                ...(isTerminal ? [['Completed', fmtDateTime(run.updated_at)]] : []),
              ].map(([k, v]) => (
                <div key={k} className="flex justify-between text-xs">
                  <span className="text-[#5a5a6a]">{k}</span>
                  <span className="text-[#9090a0] font-mono">{v}</span>
                </div>
              ))}
            </div>

            {/* Token usage donut */}
            {tokens && tokens.stages.length > 0 && <TokenUsage data={tokens} />}

            {/* Quick Actions */}
            <div className="card p-4">
              <h3 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest mb-3">Quick Actions</h3>
              <div className="space-y-1">
                {run.pr_url && (
                  <a
                    href={run.pr_url}
                    target="_blank"
                    rel="noreferrer"
                    className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-xs text-[#9090a0] hover:text-[#d0d0d8] hover:bg-[#18181d] transition-colors"
                  >
                    <ExternalLink size={12} /> View PR
                  </a>
                )}
                {canCancel && (
                  <button
                    disabled={cancelling}
                    onClick={() => {
                      if (!window.confirm('Cancel this run?')) return
                      cancel(run.run_id)
                    }}
                    className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-xs text-amber-400/90 hover:text-amber-300 hover:bg-[#18181d] transition-colors disabled:opacity-40"
                  >
                    <Square size={12} /> {cancelling ? 'Cancelling…' : 'Cancel Run'}
                  </button>
                )}
                <button
                  disabled={run.status !== 'failed' || retrying}
                  onClick={() => retry(run.run_id)}
                  className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-xs text-[#9090a0] hover:text-[#d0d0d8] hover:bg-[#18181d] transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <RotateCcw size={12} /> {retrying ? 'Retrying…' : 'Retry Run'}
                </button>
                <button
                  onClick={handleDownload}
                  className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-xs text-[#9090a0] hover:text-[#d0d0d8] hover:bg-[#18181d] transition-colors"
                >
                  <Download size={12} /> Download Logs
                </button>
                <button
                  onClick={() => addToast({ type: 'info', message: 'Rerun failed stage coming soon' })}
                  className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-xs text-[#9090a0] hover:text-[#d0d0d8] hover:bg-[#18181d] transition-colors"
                >
                  <RotateCcw size={12} /> Rerun Failed Stage
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {activeTab === 'pipeline' && (
        <div className="card p-5">
          <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest mb-5">Pipeline</h2>
          <PipelineTimeline events={events} artifacts={artifacts} />
        </div>
      )}

      {activeTab === 'logs' && (
        <div className="space-y-4">
          <WorkerLogs
            runId={runId!}
            isActive={run?.status === 'running'}
          />
          <EventLog events={events} />
        </div>
      )}

      {activeTab === 'artifacts' && (
        <div className="space-y-4">
          <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest">Artifacts</h2>
          {artifacts && Object.keys(artifacts).length > 0
            ? <ArtifactTree data={artifacts} />
            : <div className="text-center text-xs text-[#5a5a6a] py-16">No artifacts yet.</div>
          }
        </div>
      )}

      {activeTab === 'kafka' && (
        <div className="space-y-4">
          <h2 className="text-xs font-semibold text-[#5a5a6a] uppercase tracking-widest">
            Kafka Events <span className="text-[#3a3a4a]">({kafkaCount})</span>
          </h2>
          <KafkaEventsTab events={events} />
        </div>
      )}

      {activeTab === 'deployment' && (
        artifacts?.deployment
          ? (
            <DeploymentPanel
              data={artifacts.deployment}
              verification={artifacts.verification}
              regression={artifacts.regression}
              runStatus={run.status}
              currentStage={run.current_stage}
            />
          )
          : <div className="text-center text-xs text-[#5a5a6a] py-16">No deployment artifact.</div>
      )}

      {activeTab === 'allure' && (() => {
        const allure = regressionAllureUrl(artifacts)
        return allure
          ? (
            <div className="space-y-3">
              <a
                href={allure}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600/15 border border-indigo-500/20 text-sm text-indigo-400 hover:text-indigo-300 transition-colors"
              >
                <ExternalLink size={13} /> Open Allure Report
              </a>
              <iframe
                src={allure}
                className="w-full h-[600px] rounded-xl border border-[#33333d]"
                title="Allure Report"
              />
            </div>
          )
          : (
            <div className="text-center text-xs text-[#5a5a6a] py-16">
              {run.status === 'running' && (run.current_stage === 'regression' || run.current_stage === 'verification')
                ? 'Allure report will appear after on-demand testing starts.'
                : 'No Allure report URL available.'}
            </div>
          )
      })()}

      {activeTab === 'tokens' && (
        tokens && tokens.stages.length > 0
          ? <TokenUsage data={tokens} />
          : <div className="text-center text-xs text-[#5a5a6a] py-16">No token data available.</div>
      )}
    </div>
  )
}
