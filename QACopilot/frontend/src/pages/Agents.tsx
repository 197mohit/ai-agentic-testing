import { Bot } from 'lucide-react'

export function Agents() {
  return (
    <div className="max-w-4xl mx-auto px-4 py-16 flex flex-col items-center justify-center gap-4">
      <div className="w-12 h-12 rounded-xl bg-[#18181d] border border-[#33333d] flex items-center justify-center">
        <Bot size={20} className="text-[#5a5a6a]" />
      </div>
      <h1 className="text-lg font-semibold text-[#f0f0f3]">Agents</h1>
      <p className="text-sm text-[#5a5a6a] text-center max-w-sm">
        Active agent monitoring and worker health coming soon.
      </p>
    </div>
  )
}
