import { NavLink, useNavigate } from 'react-router-dom'
import {
  LayoutDashboard, List, Layers, Server, Bot, AlertOctagon,
  Zap, BarChart3, Plus, RotateCcw, Search, X,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { useDlqCount } from '@/hooks/useDlq'
import { useUIStore } from '@/store/ui'
import type { RunStatus } from '@/lib/types'

const STATUS_OPTIONS: { label: string; value: RunStatus | 'all' }[] = [
  { label: 'All', value: 'all' },
  { label: 'Running', value: 'running' },
  { label: 'Completed', value: 'completed' },
  { label: 'Failed', value: 'failed' },
  { label: 'Queued', value: 'queued' },
]

function SideNavItem({ to, icon: Icon, label, badge, end }: {
  to: string
  icon: React.ElementType
  label: string
  badge?: number
  end?: boolean
}) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) => cn(
        'flex items-center gap-2.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors',
        isActive
          ? 'bg-indigo-600/15 text-indigo-400 border border-indigo-500/20'
          : 'text-[#6a6a7a] hover:text-[#d0d0d8] hover:bg-[#18181d]',
      )}
    >
      <Icon size={13} className="flex-shrink-0" />
      <span className="flex-1 truncate">{label}</span>
      {badge != null && badge > 0 && (
        <span className="text-[10px] bg-red-500/20 text-red-400 border border-red-500/30 rounded px-1.5 py-0.5 font-semibold leading-none">
          {badge}
        </span>
      )}
    </NavLink>
  )
}

function SectionLabel({ children }: { children: React.ReactNode }) {
  return (
    <div className="px-3 pt-4 pb-1.5 text-[10px] font-semibold uppercase tracking-widest text-[#3a3a4a]">
      {children}
    </div>
  )
}

export function Sidebar() {
  const dlqCount = useDlqCount()
  const navigate = useNavigate()
  const { statusFilter, serviceFilter, searchQuery, setStatusFilter, setServiceFilter, setSearchQuery } = useUIStore()

  const hasActiveFilters = statusFilter !== 'all' || serviceFilter !== '' || searchQuery !== ''

  return (
    <aside className="w-[216px] flex-shrink-0 flex flex-col h-screen bg-[#0d0d10] border-r border-[#1e1e24] overflow-y-auto">
      {/* Logo */}
      <div className="flex items-center gap-2 px-4 h-12 border-b border-[#1e1e24] flex-shrink-0">
        <span className="w-6 h-6 rounded-md bg-indigo-600 flex items-center justify-center text-xs font-bold text-white flex-shrink-0">Q</span>
        <div className="min-w-0">
          <span className="text-sm font-semibold text-[#f0f0f3] block leading-none">QACopilot</span>
          <span className="text-[10px] text-[#5a5a6a] font-mono leading-none mt-0.5 block">orchestrator</span>
        </div>
      </div>

      <div className="flex-1 px-2 py-2">
        {/* Overview */}
        <SectionLabel>Overview</SectionLabel>
        <nav className="space-y-0.5">
          <SideNavItem to="/" icon={LayoutDashboard} label="Dashboard" end />
          <SideNavItem to="/runs" icon={List} label="Runs" />
          <SideNavItem to="/batches" icon={Layers} label="Batches" />
          <SideNavItem to="/deployments" icon={Server} label="Deployments" />
          <SideNavItem to="/agents" icon={Bot} label="Agents" />
          <SideNavItem to="/dlq" icon={AlertOctagon} label="DLQ" badge={dlqCount} />
          <SideNavItem to="/kafka" icon={Zap} label="Kafka Events" />
          <SideNavItem to="/reports" icon={BarChart3} label="Reports" />
        </nav>

        {/* Divider */}
        <div className="mx-1 my-3 border-t border-[#1e1e24]" />

        {/* Quick Actions */}
        <SectionLabel>Quick Actions</SectionLabel>
        <div className="space-y-1 px-1">
          <button
            onClick={() => navigate('/')}
            className="w-full flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs font-medium text-[#6a6a7a] hover:text-[#d0d0d8] hover:bg-[#18181d] transition-colors"
          >
            <Plus size={13} />
            New Run
          </button>
          <button
            onClick={() => navigate('/runs')}
            className="w-full flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs font-medium text-[#6a6a7a] hover:text-[#d0d0d8] hover:bg-[#18181d] transition-colors"
          >
            <RotateCcw size={13} />
            Retry Run
          </button>
        </div>

        {/* Divider */}
        <div className="mx-1 my-3 border-t border-[#1e1e24]" />

        {/* Filters */}
        <SectionLabel>Filters</SectionLabel>
        <div className="space-y-2 px-1">
          {/* Search */}
          <div className="relative">
            <Search size={11} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[#5a5a6a]" />
            <input
              type="text"
              placeholder="Search runs…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-7 pr-2 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] placeholder-[#5a5a6a] focus:outline-none focus:border-indigo-500/50 transition-colors"
            />
          </div>

          {/* Status */}
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as RunStatus | 'all')}
            className="w-full px-2 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] focus:outline-none focus:border-indigo-500/50 transition-colors"
          >
            {STATUS_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>Status: {o.label}</option>
            ))}
          </select>

          {/* Service */}
          <input
            type="text"
            placeholder="Service: all"
            value={serviceFilter}
            onChange={(e) => setServiceFilter(e.target.value)}
            className="w-full px-2 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] placeholder-[#5a5a6a] focus:outline-none focus:border-indigo-500/50 transition-colors"
          />

          {/* Date range (cosmetic) */}
          <div className="flex items-center gap-2 px-2 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#5a5a6a] cursor-default">
            <span className="flex-1">Date: Last 7 days</span>
            {/* TODO: wire up date range filter */}
          </div>

          {hasActiveFilters && (
            <button
              onClick={() => { setStatusFilter('all'); setServiceFilter(''); setSearchQuery('') }}
              className="w-full flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium text-[#6a6a7a] hover:text-red-400 hover:bg-red-500/10 transition-colors"
            >
              <X size={11} />
              Clear Filters
            </button>
          )}
        </div>
      </div>

      {/* Footer */}
      <div className="px-4 py-3 border-t border-[#1e1e24] flex-shrink-0">
        <span className="text-[10px] text-[#3a3a4a] font-mono">v2.0.0</span>
      </div>
    </aside>
  )
}
