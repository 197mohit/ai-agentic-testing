import { cn, STATUS_CONFIG } from '@/lib/utils'
import type { RunStatus } from '@/lib/types'

interface StatusBadgeProps {
  status: RunStatus | string
  className?: string
}

export function StatusBadge({ status, className }: StatusBadgeProps) {
  const cfg = STATUS_CONFIG[status as RunStatus]
  if (!cfg) return (
    <span className={cn('inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-xs font-medium bg-gray-500/10 text-gray-400 border border-gray-500/20', className)}>
      {status}
    </span>
  )
  return (
    <span className={cn('inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-xs font-medium', cfg.badge, className)}>
      <span className={cn('w-1.5 h-1.5 rounded-full', cfg.dot)} />
      {cfg.label}
    </span>
  )
}

interface StatusDotProps {
  status: RunStatus | string
  className?: string
}

export function StatusDot({ status, className }: StatusDotProps) {
  const cfg = STATUS_CONFIG[status as RunStatus]
  return <span className={cn('w-2 h-2 rounded-full flex-shrink-0', cfg?.dot ?? 'bg-gray-500', className)} />
}
