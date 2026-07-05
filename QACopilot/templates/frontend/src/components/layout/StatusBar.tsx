import { Activity, Layers, AlertTriangle, Zap } from 'lucide-react'
import { useSystemStatus } from '@/hooks/useSystemStatus'
import { cn } from '@/lib/utils'

function Pill({
  icon: Icon,
  label,
  value,
  alert,
}: {
  icon: React.ElementType
  label: string
  value: string | number
  alert?: boolean
}) {
  return (
    <div className={cn(
      'flex items-center gap-2 px-3 py-1.5 rounded-lg border',
      alert
        ? 'bg-red-500/10 border-red-500/20 text-red-400'
        : 'bg-[#18181d] border-[#33333d] text-[#9090a0]',
    )}>
      <Icon size={12} className={alert ? 'text-red-400' : 'text-[#5a5a6a]'} />
      <span className="text-xs">{label}</span>
      <span className={cn('text-xs font-semibold tabular-nums', alert ? 'text-red-300' : 'text-[#f0f0f3]')}>
        {value}
      </span>
    </div>
  )
}

export function StatusBar() {
  const { connected, activeRuns, dlqCount, version } = useSystemStatus()
  return (
    <div className="flex items-center gap-2 px-4 py-2 border-b border-[#33333d] bg-[#0a0a0b] overflow-x-auto">
      {/* Orchestrator health */}
      <div className={cn(
        'flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs',
        connected
          ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-400'
          : 'bg-red-500/10 border-red-500/20 text-red-400',
      )}>
        <span className={cn('w-1.5 h-1.5 rounded-full', connected ? 'bg-emerald-500 animate-pulse' : 'bg-red-500')} />
        <span className="font-medium">{connected ? 'Orchestrator' : 'Offline'}</span>
        {version && <span className="opacity-60 ml-0.5">v{version}</span>}
      </div>

      <div className="w-px h-4 bg-[#33333d]" />

      <Pill icon={Activity} label="Active" value={activeRuns} />
      <Pill icon={Layers}   label="Workers" value="7" />
      <Pill icon={Zap}      label="Kafka" value={connected ? 'on' : '—'} />
      {dlqCount > 0 && (
        <Pill icon={AlertTriangle} label="DLQ" value={dlqCount} alert />
      )}

      <div className="ml-auto text-xs text-[#5a5a6a] font-mono flex-shrink-0">
        QACopilot
      </div>
    </div>
  )
}
