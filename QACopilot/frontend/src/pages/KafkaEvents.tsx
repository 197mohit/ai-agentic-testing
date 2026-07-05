import { Zap } from 'lucide-react'

export function KafkaEvents() {
  return (
    <div className="max-w-4xl mx-auto px-4 py-16 flex flex-col items-center justify-center gap-4">
      <div className="w-12 h-12 rounded-xl bg-[#18181d] border border-[#33333d] flex items-center justify-center">
        <Zap size={20} className="text-[#5a5a6a]" />
      </div>
      <h1 className="text-lg font-semibold text-[#f0f0f3]">Kafka Events</h1>
      <p className="text-sm text-[#5a5a6a] text-center max-w-sm">
        Real-time Kafka event stream and topic browser coming soon.
      </p>
    </div>
  )
}
