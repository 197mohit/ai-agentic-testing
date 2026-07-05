import { Check, X, Loader2, Minus } from 'lucide-react'
import { cn } from '@/lib/utils'
import { buildUiStages, type StageStatus } from '@/lib/pipelineStages'
import type { WorkflowEvent, RunArtifacts } from '@/lib/types'

function StageCircle({ status }: { status: StageStatus }) {
  const base = 'w-8 h-8 rounded-full flex items-center justify-center flex-shrink-0 border-2'
  if (status === 'completed') return (
    <div className={cn(base, 'bg-emerald-500/15 border-emerald-500/50')}>
      <Check size={14} className="text-emerald-400" />
    </div>
  )
  if (status === 'failed') return (
    <div className={cn(base, 'bg-red-500/15 border-red-500/50')}>
      <X size={14} className="text-red-400" />
    </div>
  )
  if (status === 'skipped') return (
    <div className={cn(base, 'bg-amber-500/15 border-amber-500/45')}>
      <Minus size={14} className="text-amber-400/90" />
    </div>
  )
  if (status === 'running') return (
    <div className={cn(base, 'bg-blue-500/15 border-blue-500/50 animate-pulse')}>
      <Loader2 size={14} className="text-blue-400 animate-spin" />
    </div>
  )
  return (
    <div className={cn(base, 'bg-[#18181d] border-[#33333d]')}>
      <div className="w-2 h-2 rounded-full bg-[#5a5a6a]" />
    </div>
  )
}

interface PipelineProgressProps {
  events: WorkflowEvent[]
  artifacts?: RunArtifacts
}

export function PipelineProgress({ events, artifacts: _artifacts }: PipelineProgressProps) {
  const stages = buildUiStages(events)

  return (
    <div className="flex items-start gap-0 overflow-x-auto pb-2">
      {stages.map((stage, i) => {
        const isLast = i === stages.length - 1
        const nextStage = stages[i + 1]
        const connectorDone = stage.status === 'completed' || stage.status === 'skipped'

        return (
          <div key={stage.name} className="flex items-start flex-shrink-0">
            {/* Stage column */}
            <div className="flex flex-col items-center gap-1.5" style={{ minWidth: 72 }}>
              <StageCircle status={stage.status} />
              <span className={cn(
                'text-[10px] font-medium text-center leading-tight',
                stage.status === 'completed' ? 'text-[#c0c0cc]'
                  : stage.status === 'skipped' ? 'text-amber-400/90'
                  : stage.status === 'failed' ? 'text-red-400'
                  : stage.status === 'running' ? 'text-blue-400'
                  : 'text-[#5a5a6a]',
              )}>
                {stage.label}
              </span>
              {stage.duration && (
                <span className="text-[9px] text-[#5a5a6a] font-mono">{stage.duration}</span>
              )}
            </div>

            {/* Connector line */}
            {!isLast && (
              <div className="flex-shrink-0 self-start mt-4 mx-0.5">
                <div className={cn(
                  'h-0.5 w-6',
                  connectorDone && nextStage.status !== 'pending'
                    ? 'bg-emerald-500/60'
                    : '[background:repeating-linear-gradient(90deg,#33333d_0,#33333d_4px,transparent_4px,transparent_8px)]',
                )} />
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
