import { fmtTokens, STAGE_LABELS } from '@/lib/utils'
import type { TokenUsage as TTokenUsage } from '@/lib/types'

interface TokenUsageProps {
  data: TTokenUsage
}

const SEGMENT_COLORS = ['#6366f1', '#ec4899', '#ef4444', '#f97316', '#22c55e', '#06b6d4', '#a855f7']

const CIRC = 2 * Math.PI * 40  // r=40

export function TokenUsage({ data }: TokenUsageProps) {
  const stages = data.stages.filter((s) => s.input_tokens + s.output_tokens > 0)
  const total = data.total.total_tokens || 1

  // Build segments: each gets a stroke-dasharray slice
  let offset = 0
  const segments = stages.map((s, i) => {
    const pct = (s.input_tokens + s.output_tokens) / total
    const dash = pct * CIRC
    const seg = { ...s, dash, offset, color: SEGMENT_COLORS[i % SEGMENT_COLORS.length] }
    offset += dash
    return seg
  })

  return (
    <div className="rounded-xl border border-[#33333d] bg-[#111114] overflow-hidden">
      <div className="flex items-center gap-2 px-4 py-3 border-b border-[#33333d] bg-[#18181d]">
        <span className="text-sm font-medium text-[#f0f0f3]">Token Usage</span>
        <span className="text-xs text-[#5a5a6a] font-mono ml-auto">
          {fmtTokens(data.total.total_tokens)} total
        </span>
      </div>

      <div className="p-4 flex gap-4 items-center">
        {/* SVG donut */}
        <div className="relative flex-shrink-0">
          <svg width="100" height="100" viewBox="0 0 100 100" className="-rotate-90">
            {/* Background track */}
            <circle
              cx="50" cy="50" r="40"
              fill="none"
              stroke="#1e1e24"
              strokeWidth="12"
            />
            {/* Segments */}
            {segments.map((seg) => (
              <circle
                key={seg.stage}
                cx="50" cy="50" r="40"
                fill="none"
                stroke={seg.color}
                strokeWidth="12"
                strokeDasharray={`${seg.dash} ${CIRC - seg.dash}`}
                strokeDashoffset={-seg.offset}
                strokeLinecap="butt"
              />
            ))}
          </svg>
          {/* Center label */}
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-sm font-semibold text-[#f0f0f3] font-mono leading-none">
              {fmtTokens(data.total.total_tokens)}
            </span>
            <span className="text-[9px] text-[#5a5a6a] mt-0.5">tokens</span>
          </div>
        </div>

        {/* Legend */}
        <div className="flex-1 space-y-1.5 min-w-0">
          {segments.map((seg) => (
            <div key={seg.stage} className="flex items-center gap-2">
              <div className="w-2 h-2 rounded-full flex-shrink-0" style={{ background: seg.color }} />
              <span className="text-xs text-[#9090a0] flex-1 truncate">
                {STAGE_LABELS[seg.stage] ?? seg.stage}
              </span>
              <div className="flex items-center gap-1 text-[10px] font-mono flex-shrink-0">
                <span className="text-blue-400">{fmtTokens(seg.input_tokens)}</span>
                <span className="text-[#5a5a6a]">/</span>
                <span className="text-emerald-400">{fmtTokens(seg.output_tokens)}</span>
              </div>
            </div>
          ))}

          {data.total.total_tokens > 0 && (
            <div className="pt-2 border-t border-[#33333d] flex items-center justify-between">
              <span className="text-[10px] text-[#5a5a6a]">Total in / out</span>
              <div className="flex items-center gap-1 text-[10px] font-mono">
                <span className="text-blue-300">{fmtTokens(data.total.input_tokens)}</span>
                <span className="text-[#5a5a6a]">/</span>
                <span className="text-emerald-300">{fmtTokens(data.total.output_tokens)}</span>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
