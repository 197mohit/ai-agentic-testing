import { useEffect, useRef, useState, useCallback } from 'react'
import { Terminal } from 'lucide-react'

interface WorkerLogsProps {
  runId: string
  isActive: boolean   // true when run is still running — keeps polling
}

interface LogResponse {
  lines: string[]
  total: number
  offset: number
  has_more: boolean
}

const LEVEL_COLOR: Record<string, string> = {
  'INFO':    'text-[#9090a0]',
  'WARNING': 'text-yellow-400',
  'ERROR':   'text-red-400',
  'DEBUG':   'text-[#5a5a6a]',
}

function colorLine(line: string): { color: string; text: string } {
  for (const [lvl, cls] of Object.entries(LEVEL_COLOR)) {
    if (line.includes(`[${lvl}]`)) return { color: cls, text: line }
  }
  return { color: 'text-[#9090a0]', text: line }
}

export function WorkerLogs({ runId, isActive }: WorkerLogsProps) {
  const [lines, setLines]         = useState<string[]>([])
  const [total, setTotal]         = useState(0)
  const [loading, setLoading]     = useState(true)
  const [error, setError]         = useState<string | null>(null)
  const [autoScroll, setAutoScroll] = useState(true)

  const offsetRef   = useRef(0)
  const bottomRef   = useRef<HTMLDivElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const timerRef    = useRef<ReturnType<typeof setTimeout> | null>(null)

  const fetchLogs = useCallback(async () => {
    try {
      const res = await fetch(
        `/workflow/${runId}/logs?offset=${offsetRef.current}&limit=200`
      )
      if (!res.ok) {
        if (res.status === 404) { setLoading(false); return }
        throw new Error(`HTTP ${res.status}`)
      }
      const data: LogResponse = await res.json()
      if (data.lines.length > 0) {
        setLines(prev => [...prev, ...data.lines])
        offsetRef.current = data.offset
        setTotal(data.total)
      }
      setLoading(false)
      setError(null)
    } catch (e: any) {
      setError(e.message)
      setLoading(false)
    }
  }, [runId])

  // Polling loop
  useEffect(() => {
    fetchLogs()

    const poll = () => {
      fetchLogs().then(() => {
        if (isActive) {
          timerRef.current = setTimeout(poll, 2000)
        }
      })
    }

    if (isActive) {
      timerRef.current = setTimeout(poll, 2000)
    }

    return () => {
      if (timerRef.current) clearTimeout(timerRef.current)
    }
  }, [runId, isActive, fetchLogs])

  // Auto-scroll to bottom when new lines arrive
  useEffect(() => {
    if (autoScroll && bottomRef.current) {
      bottomRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [lines, autoScroll])

  // Detect manual scroll up → disable auto-scroll
  const handleScroll = () => {
    const el = containerRef.current
    if (!el) return
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40
    setAutoScroll(atBottom)
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 text-xs text-[#5a5a6a] py-8 justify-center">
        <span className="animate-pulse">Loading logs…</span>
      </div>
    )
  }

  if (error) {
    return (
      <div className="text-xs text-red-400 py-4 px-4">Error loading logs: {error}</div>
    )
  }

  if (lines.length === 0) {
    return (
      <div className="text-center text-xs text-[#5a5a6a] py-16">
        No worker logs yet.{isActive ? ' Waiting for stage to start…' : ''}
      </div>
    )
  }

  return (
    <div className="rounded-xl border border-[#33333d] bg-[#0c0c0f] overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-[#33333d] bg-[#111114]">
        <div className="flex items-center gap-2">
          <Terminal size={12} className="text-[#5a5a6a]" />
          <span className="text-xs font-medium text-[#9090a0]">Worker Logs</span>
          <span className="text-xs text-[#3a3a4a]">{total} lines</span>
        </div>
        <div className="flex items-center gap-3">
          {isActive && (
            <span className="text-xs text-blue-400 animate-pulse">● live</span>
          )}
          <button
            onClick={() => {
              setAutoScroll(true)
              bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
            }}
            className="text-xs text-[#5a5a6a] hover:text-[#9090a0] transition-colors"
          >
            ↓ bottom
          </button>
        </div>
      </div>

      {/* Log lines */}
      <div
        ref={containerRef}
        onScroll={handleScroll}
        className="overflow-y-auto font-mono text-xs leading-5"
        style={{ maxHeight: '520px' }}
      >
        <div className="p-3 space-y-0.5">
          {lines.map((line, i) => {
            const { color, text } = colorLine(line)
            return (
              <div key={i} className={`whitespace-pre-wrap break-all ${color}`}>
                {text}
              </div>
            )
          })}
          <div ref={bottomRef} />
        </div>
      </div>
    </div>
  )
}
