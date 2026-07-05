/**
 * Pipeline stage ordering, status derivation, and StageInfo builder.
 * Canonical source for UI stage definitions — replaces the deprecated
 * STAGE_ORDER in utils.ts.
 */
import { fmtDuration, STAGE_LABELS } from './utils'
import type { WorkflowEvent } from './types'

export type StageStatus = 'pending' | 'running' | 'completed' | 'failed' | 'skipped'

export interface StageInfo {
  name: string
  label: string
  status: StageStatus
  startedAt: string | null
  completedAt: string | null
  error: string | null
  /** Pre-computed human-readable duration (e.g. "2m 14s"), null if not yet started. */
  duration: string | null
}

/**
 * Ordered list of stage keys shown in the pipeline UI.
 * Internal-only stages (context_barrier, jira_completion, retrieval_enrichment)
 * are intentionally omitted.
 */
export const UI_STAGE_ORDER: string[] = [
  'jira',
  'repo',
  'diff',
  'qa_plan',
  'scaffold',
  'deployment',
  'regression',
  'memory',
]

/**
 * Derive StageInfo[] from raw WorkflowEvent[] for the pipeline progress views.
 *
 * Logic per stage:
 *   - No events          → pending
 *   - started only       → running
 *   - completed event    → completed
 *   - failed event       → failed
 *   - skipped event      → skipped
 *
 * Multiple events for the same stage are supported — the latest terminal
 * event wins (handles retry / repair flows).
 */
export function buildUiStages(events: WorkflowEvent[]): StageInfo[] {
  // Group events by stage name
  const byStage = new Map<string, WorkflowEvent[]>()
  for (const ev of events) {
    const list = byStage.get(ev.stage) ?? []
    list.push(ev)
    byStage.set(ev.stage, list)
  }

  return UI_STAGE_ORDER.map((name) => {
    const stageEvents = byStage.get(name) ?? []
    const label = STAGE_LABELS[name] ?? name

    if (stageEvents.length === 0) {
      return { name, label, status: 'pending', startedAt: null, completedAt: null, error: null, duration: null }
    }

    // Sort chronologically
    const sorted = [...stageEvents].sort(
      (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime(),
    )

    let startedAt: string | null = null
    let completedAt: string | null = null
    let error: string | null = null
    let status: StageStatus = 'pending'

    for (const ev of sorted) {
      if (ev.status === 'started') {
        startedAt = ev.timestamp
        status = 'running'
      } else if (ev.status === 'completed') {
        completedAt = ev.timestamp
        status = 'completed'
      } else if (ev.status === 'failed') {
        completedAt = ev.timestamp
        error = ev.error ?? null
        status = 'failed'
      } else if (ev.status === 'skipped') {
        completedAt = ev.timestamp
        status = 'skipped'
      }
    }

    const duration =
      startedAt
        ? fmtDuration(startedAt, completedAt ?? undefined)
        : null

    return { name, label, status, startedAt, completedAt, error, duration }
  })
}
