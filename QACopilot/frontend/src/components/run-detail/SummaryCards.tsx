import { Clock, ListChecks, CheckCircle2, GitPullRequest, Rocket } from 'lucide-react'
import { fmtDuration } from '@/lib/utils'
import { UI_STAGE_ORDER } from '@/lib/pipelineStages'
import type { WorkflowRun, WorkflowEvent, RunArtifacts } from '@/lib/types'

interface SummaryCardsProps {
  run: WorkflowRun
  events: WorkflowEvent[]
  artifacts?: RunArtifacts
}

interface CardProps {
  icon: React.ElementType
  iconColor: string
  value: string
  label: string
  sub: string
}

function Card({ icon: Icon, iconColor, value, label, sub }: CardProps) {
  return (
    <div className="flex-1 min-w-0 rounded-xl border border-[#33333d] bg-[#111114] p-4 flex flex-col gap-2">
      <div className={`w-7 h-7 rounded-lg flex items-center justify-center ${iconColor}`}>
        <Icon size={14} />
      </div>
      <div>
        <div className="text-lg font-semibold text-[#f0f0f3] font-mono leading-tight">{value}</div>
        <div className="text-xs text-[#9090a0] mt-0.5">{label}</div>
      </div>
      <div className="text-[10px] text-[#5a5a6a]">{sub}</div>
    </div>
  )
}

function prNumber(prUrl: string | null | undefined): string {
  if (!prUrl) return '—'
  const m = prUrl.match(/\/(\d+)\/?$/)
  return m ? `#${m[1]}` : '—'
}

export function SummaryCards({ run, events, artifacts }: SummaryCardsProps) {
  const isTerminal = run.status === 'completed' || run.status === 'failed'
  const duration = fmtDuration(run.started_at, isTerminal ? run.updated_at : undefined)

  const deployDone =
    events.some((e) => e.stage === 'deployment' && e.status === 'completed') &&
    events.some((e) => e.stage === 'verification' && e.status === 'completed')
  const completedStages = UI_STAGE_ORDER.filter((s) => {
    if (s === 'deployment') return deployDone
    return events.some(
      (e) => e.stage === s && (e.status === 'completed' || e.status === 'skipped'),
    )
  }).length
  const totalStages = UI_STAGE_ORDER.length
  const stagePct = Math.round((completedStages / totalStages) * 100)

  const env = artifacts?.deployment?.environment ?? '—'
  const prUrl = run.pr_url

  return (
    <div className="flex gap-3 overflow-x-auto pb-1">
      <Card
        icon={Clock}
        iconColor="bg-indigo-500/15 text-indigo-400"
        value={duration}
        label="Duration"
        sub="Total time"
      />
      <Card
        icon={ListChecks}
        iconColor="bg-blue-500/15 text-blue-400"
        value={`${completedStages} / ${totalStages}`}
        label="Stages"
        sub="Completed"
      />
      <Card
        icon={CheckCircle2}
        iconColor="bg-emerald-500/15 text-emerald-400"
        value={`${stagePct}%`}
        label="Status"
        sub="Success rate"
      />
      <Card
        icon={GitPullRequest}
        iconColor="bg-pink-500/15 text-pink-400"
        value={prNumber(prUrl)}
        label="PR"
        sub="Automation branch"
      />
      <Card
        icon={Rocket}
        iconColor="bg-orange-500/15 text-orange-400"
        value={env}
        label="Deploy"
        sub="Environment"
      />
    </div>
  )
}
