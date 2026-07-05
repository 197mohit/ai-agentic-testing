import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { formatDistanceToNowStrict, format, differenceInSeconds } from 'date-fns'
import type { RunStatus } from './types'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function fmtRelative(iso: string | null | undefined): string {
  if (!iso) return '—'
  try { return formatDistanceToNowStrict(new Date(iso), { addSuffix: true }) }
  catch { return iso }
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  try { return format(new Date(iso), 'HH:mm:ss') }
  catch { return iso }
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  try { return format(new Date(iso), 'MMM d, HH:mm:ss') }
  catch { return iso }
}

export function fmtDuration(startIso: string | null | undefined, endIso?: string | null): string {
  if (!startIso) return '—'
  try {
    const start = new Date(startIso)
    const end = endIso ? new Date(endIso) : new Date()
    const secs = differenceInSeconds(end, start)
    if (secs < 60) return `${secs}s`
    const m = Math.floor(secs / 60)
    const s = secs % 60
    return s > 0 ? `${m}m ${s}s` : `${m}m`
  } catch { return '—' }
}

export function fmtTokens(n: number | null | undefined): string {
  if (n == null) return '—'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`
  return String(n)
}

export function truncate(s: string | null | undefined, len = 120): string {
  if (!s) return ''
  const clean = s.replace(/\s+/g, ' ').trim()
  return clean.length <= len ? clean : clean.slice(0, len) + '…'
}

// ── Status helpers ─────────────────────────────────────────────────────────

export const STATUS_CONFIG: Record<
  RunStatus,
  { label: string; dot: string; badge: string; row: string }
> = {
  queued:    {
    label: 'Queued',
    dot:   'bg-gray-500',
    badge: 'bg-gray-500/10 text-gray-400 border border-gray-500/20',
    row:   '',
  },
  running:   {
    label: 'Running',
    dot:   'bg-blue-500 animate-pulse',
    badge: 'bg-blue-500/10 text-blue-400 border border-blue-500/20',
    row:   'border-l-2 border-l-blue-500/40',
  },
  completed: {
    label: 'Done',
    dot:   'bg-emerald-500',
    badge: 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20',
    row:   '',
  },
  failed:    {
    label: 'Failed',
    dot:   'bg-red-500',
    badge: 'bg-red-500/10 text-red-400 border border-red-500/20',
    row:   'border-l-2 border-l-red-500/40',
  },
}

/** @deprecated Use UI_STAGE_ORDER from pipelineStages — kept for Kafka event labels */
export const STAGE_ORDER = [
  'jira', 'repo', 'diff', 'qa_plan', 'scaffold',
  'deployment', 'regression', 'memory',
]

export const STAGE_LABELS: Record<string, string> = {
  jira:           'Jira_Validation',
  repo:           'PR/Config_Validation',
  diff:           'TA_Plan/Creation',
  qa_plan:        'Knowledge_Building',
  scaffold:       'TC_Creation',
  pr_merge_wait:  'PR_Review',
  deployment:     'Deployment',
  verification:   'ArgoCD',
  regression:     'Test_Execution',
  memory:         'Context_Saving',
}

/** Allure / Jenkins test links — regression artifact preferred over legacy deployment fields. */
export function regressionAllureUrl(artifacts?: {
  deployment?: { allure_url?: string; test_url?: string }
  regression?: { allure_url?: string; suite_build_url?: string }
}): string | undefined {
  return artifacts?.regression?.allure_url ?? artifacts?.deployment?.allure_url
}

export function regressionBuildUrl(artifacts?: {
  regression?: { suite_build_url?: string }
  deployment?: { test_url?: string }
}): string | undefined {
  return artifacts?.regression?.suite_build_url ?? artifacts?.deployment?.test_url
}

export const LLM_OPTIONS = [
  { value: '', label: 'Default' },
  { value: 'claude', label: 'Claude' },
  { value: 'openai', label: 'OpenAI' },
  { value: 'gemini', label: 'Gemini' },
  { value: 'ollama', label: 'Ollama' },
]

export const ENV_OPTIONS = [
  'qa1','qa2','qa3','qa4','qa5','qa6','qa7','qa8','qa9','qa10','qa11','qa12',
  'ite','preprod','uat',
]
