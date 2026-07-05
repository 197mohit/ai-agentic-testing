import { useEffect, useState } from 'react'
import { Settings as SettingsIcon } from 'lucide-react'
import {
  clearOrchestratorApiKey,
  getOrchestratorApiKey,
  setOrchestratorApiKey,
} from '@/lib/orchestratorAuth'
import { useUIStore } from '@/store/ui'

export function Settings() {
  const [apiKey, setApiKey] = useState('')
  const addToast = useUIStore((s) => s.addToast)

  useEffect(() => {
    const key = getOrchestratorApiKey() ?? ''
    setApiKey(key)
    // Persist key from QACopilot/.env (via Vite) so cancel works without manual paste.
    if (key.trim()) {
      setOrchestratorApiKey(key)
    }
  }, [])

  function handleSave(e: React.FormEvent) {
    e.preventDefault()
    if (apiKey.trim()) {
      setOrchestratorApiKey(apiKey)
      addToast({ type: 'success', message: 'Orchestrator API key saved' })
    } else {
      clearOrchestratorApiKey()
      addToast({ type: 'info', message: 'Orchestrator API key cleared' })
    }
  }

  return (
    <div className="max-w-lg mx-auto px-4 py-8 space-y-6">
      <div className="flex items-center gap-3">
        <div className="w-10 h-10 rounded-xl bg-[#18181d] border border-[#33333d] flex items-center justify-center">
          <SettingsIcon size={18} className="text-[#5a5a6a]" />
        </div>
        <div>
          <h1 className="text-lg font-semibold text-[#f0f0f3]">Settings</h1>
          <p className="text-xs text-[#5a5a6a]">Local UI preferences (stored in this browser only).</p>
        </div>
      </div>

      <form onSubmit={handleSave} className="card p-5 space-y-4">
        <div>
          <label htmlFor="orch-api-key" className="text-xs font-medium text-[#9090a0] block mb-1.5">
            Orchestrator API key
          </label>
          <input
            id="orch-api-key"
            type="password"
            autoComplete="off"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="Same as QACOPILOT_ORCHESTRATOR_API_KEY on the server"
            className="w-full px-3 py-2 rounded-lg bg-[#0d0d10] border border-[#33333d] text-sm text-[#d0d0d8] font-mono placeholder:text-[#4a4a5a] focus:outline-none focus:border-indigo-500/50"
          />
          <p className="text-[10px] text-[#5a5a6a] mt-2 leading-relaxed">
            Loaded automatically from <code className="text-[#9090a0]">QACopilot/.env</code>{' '}
            (<code className="text-[#9090a0]">QACOPILOT_ORCHESTRATOR_API_KEY</code>) in dev. Save
            here only if you need to override.
          </p>
        </div>
        <button type="submit" className="btn-primary text-sm">
          Save
        </button>
      </form>
    </div>
  )
}
