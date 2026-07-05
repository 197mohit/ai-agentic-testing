const STORAGE_KEY = 'qacopilot.orchestratorApiKey'

/** API key for orchestrator mutations (cancel, delete). Env wins over localStorage. */
export function getOrchestratorApiKey(): string | null {
  const fromEnv = import.meta.env.VITE_ORCHESTRATOR_API_KEY as string | undefined
  if (fromEnv?.trim()) return fromEnv.trim()
  try {
    const stored = localStorage.getItem(STORAGE_KEY)
    return stored?.trim() || null
  } catch {
    return null
  }
}

export function setOrchestratorApiKey(key: string): void {
  localStorage.setItem(STORAGE_KEY, key.trim())
}

export function clearOrchestratorApiKey(): void {
  localStorage.removeItem(STORAGE_KEY)
}

export function orchestratorAuthHeaders(): Record<string, string> {
  const key = getOrchestratorApiKey()
  return key ? { Authorization: `Bearer ${key}` } : {}
}
