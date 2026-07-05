import { orchestratorAuthHeaders } from './orchestratorAuth'
import type {
  WorkflowRun,
  WorkflowEvent,
  DlqEvent,
  TokenUsage,
  RunArtifacts,
  WorkflowRequest,
  SystemStatus,
  BatchRun,
  BatchRequest,
  GoldenCandidate,
  KnowledgeSummary,
} from './types'

const BASE = ''  // same origin (proxied in dev, same server in prod)

async function req<T>(path: string, opts?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json', ...opts?.headers },
    ...opts,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }))
    throw new Error(err.detail || `HTTP ${res.status}`)
  }
  return res.json()
}

export const api = {
  // System
  health: () => req<SystemStatus>('/health'),

  // Runs
  listRuns: (limit = 50) => req<WorkflowRun[]>(`/workflow?limit=${limit}`),
  getRun:   (id: string) => req<WorkflowRun>(`/workflow/${id}`),
  createRun: (payload: WorkflowRequest) =>
    req<{ run_id: string; status: string; mode: string }>('/workflow', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  retryRun: (id: string) =>
    req<{ run_id: string; status: string }>(`/workflow/${id}/retry`, { method: 'POST' }),
  cancelRun: (id: string) =>
    req<{
      run_id: string
      status: string
      cancelled: boolean
      already_cancelled?: boolean
      message?: string
      error?: string
    }>(`/workflow/${id}/cancel`, {
      method: 'POST',
      headers: orchestratorAuthHeaders(),
    }),
  deleteRun: (id: string, apiKey: string) =>
    req<{ deleted: boolean }>(`/workflow/${id}`, {
      method: 'DELETE',
      headers: { 'Authorization': `Bearer ${apiKey}` },
    }),

  // Run sub-resources
  getEvents:    (id: string) => req<WorkflowEvent[]>(`/workflow/${id}/events`),
  getArtifacts: (id: string) => req<RunArtifacts>(`/workflow/${id}/artifacts`),
  getTokens:    (id: string) => req<TokenUsage>(`/workflow/${id}/tokens`),

  // DLQ
  listDlq:    (limit = 50) => req<DlqEvent[]>(`/dlq?limit=${limit}`),
  requeueDlq: (dlqId: string) =>
    req<{ dlq_id: string; status: string; topic: string }>(`/dlq/${dlqId}/requeue`, { method: 'POST' }),

  // Batch
  listBatches: (limit = 20) => req<BatchRun[]>(`/batch?limit=${limit}`),
  getBatch: (id: string) => req<BatchRun>(`/batch/${id}`),
  createBatch: (payload: BatchRequest) =>
    req<{ batch_id: string; run_ids: string[]; status: string }>('/batch', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  retryBatch: (id: string) =>
    req<{ batch_id: string; status: string; run_ids: string[] }>(`/batch/${id}/retry`, { method: 'POST' }),

  // Knowledge Review
  listCandidates: () =>
    req<{ candidates: GoldenCandidate[] }>('/knowledge/candidates'),

  reviewCandidate: (rank: number, decision: string, notes: string, reviewer: string) =>
    req<GoldenCandidate>(`/knowledge/candidates/${rank}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision, notes, reviewer }),
    }),

  getKnowledgeSummary: () =>
    req<KnowledgeSummary>('/knowledge/summary'),
}
