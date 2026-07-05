import { NavLink, Outlet } from 'react-router-dom'
import { LayoutDashboard, List, Layers, AlertOctagon, Bot, Zap, Settings } from 'lucide-react'
import { Sidebar } from './Sidebar'
import { ToastContainer } from '@/components/ui/Toast'
import { useDlqCount } from '@/hooks/useDlq'
import { useSystemStatus } from '@/hooks/useSystemStatus'
import { cn } from '@/lib/utils'

function TopNavItem({ to, icon: Icon, label, badge, end }: {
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
        'flex items-center gap-1.5 px-3 py-1 rounded text-xs font-medium transition-colors',
        isActive
          ? 'text-violet-300 border-b-2 border-violet-500 rounded-none pb-0.5'
          : 'text-[#606078] hover:text-[#c8c8e0]',
      )}
    >
      <Icon size={13} />
      {label}
      {badge != null && badge > 0 && (
        <span className="text-[10px] bg-red-500/20 text-red-400 border border-red-500/30 rounded px-1 py-0.5 font-semibold leading-none">
          {badge}
        </span>
      )}
    </NavLink>
  )
}

export function Layout() {
  const dlqCount = useDlqCount()
  const { connected, activeRuns, version } = useSystemStatus()

  return (
    <div className="flex h-screen overflow-hidden bg-[#07070f]">
      <Sidebar />

      <div className="flex flex-col flex-1 overflow-hidden min-w-0">
        {/* Slim top bar */}
        <header className="flex items-center h-12 px-4 border-b border-[#1a1a2e] flex-shrink-0 bg-[#0b0b16]">
          {/* Center nav */}
          <nav className="flex items-center gap-0.5 flex-1">
            <TopNavItem to="/" icon={LayoutDashboard} label="Dashboard" end />
            <TopNavItem to="/runs" icon={List} label="Runs" />
            <TopNavItem to="/batches" icon={Layers} label="Batches" />
            <TopNavItem to="/dlq" icon={AlertOctagon} label="DLQ" badge={dlqCount} />
            <TopNavItem to="/agents" icon={Bot} label="Agents" />
            <TopNavItem to="/kafka" icon={Zap} label="Kafka" />
            <TopNavItem to="/settings" icon={Settings} label="Settings" />
          </nav>

          {/* Right: status pill + avatar */}
          <div className="flex items-center gap-3 flex-shrink-0">
            {activeRuns > 0 && (
              <span className="text-[10px] text-blue-400 bg-blue-500/10 border border-blue-500/20 rounded px-2 py-0.5 font-mono">
                {activeRuns} running
              </span>
            )}
            <div className={cn(
              'flex items-center gap-1.5 text-[10px] font-mono rounded px-2 py-0.5 border',
              connected
                ? 'text-emerald-400 bg-emerald-500/10 border-emerald-500/20'
                : 'text-red-400 bg-red-500/10 border-red-500/20',
            )}>
              <span className={cn('w-1.5 h-1.5 rounded-full', connected ? 'bg-emerald-400' : 'bg-red-400 animate-pulse')} />
              {connected ? 'Online' : 'Offline'}
              {version && <span className="text-[#5a5a6a] ml-1">{version}</span>}
            </div>
            <div className="w-7 h-7 rounded-full bg-gradient-to-br from-violet-600/40 to-indigo-600/40 border border-violet-500/30 flex items-center justify-center text-[10px] font-semibold text-violet-300 shadow-[0_0_6px_rgba(124,58,237,0.2)]">
              MK
            </div>
          </div>
        </header>

        {/* Page content */}
        <main className="flex-1 overflow-auto">
          <Outlet />
        </main>
      </div>

      <ToastContainer />
    </div>
  )
}
