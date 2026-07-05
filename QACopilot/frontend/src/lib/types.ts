export type RunStatus = 'queued' | 'running' | 'completed' | 'failed'

export interface WorkflowRun {
  run_id: string
  jira_id: string
  service: string | null
  status: RunStatus
  current_stage: string | null
  started_at: string
  updated_at: string
  error: string | null
  config: string | null
  pr_url: string | null
}

export interface WorkflowEvent {
  event_id: string
  run_id: string
  event_type: string
  stage: string
  status: 'started' | 'completed' | 'failed' | 'skipped'
  timestamp: string
  payload: string | null
  error: string | null
}

export interface DlqEvent {
  dlq_id: string
  event_id: string
  run_id: string
  jira_id: string
  stage: string
  error: string
  status: 'dead' | 'requeued'
  received_at: string
  event_json: string | null
}

export interface TokenStage {
  stage: string
  input_tokens: number
  output_tokens: number
}

export interface TokenUsage {
  run_id: string
  stages: TokenStage[]
  total: {
    input_tokens: number
    output_tokens: number
    total_tokens: number
  }
}

export type ChangeSource = 'pr_analysis' | 'hybrid' | 'git_diff' | 'jira_only'

export interface DiffArtifact {
  // backward-compat keys
  stat?: string
  changed_files?: string[]
  commit_log?: string
  base_branch?: string
  summary?: string
  skipped?: boolean
  // PR-First additive keys
  source?: ChangeSource
  confidence?: number
  fallback_reason?: string | null
  pr_url?: string | null
  pr_id?: number | null
  pr_title?: string
  pr_description?: string
  pr_state?: string
  pr_author?: string
  pr_merged_at?: string | null
  reviewer_comments?: string[]
  unresolved_comment_count?: number
}

export interface VerificationArtifact {
  // Backend writes verification_passed (canonical). overall_passed kept as
  // optional alias for backwards compatibility with older artifacts.
  verification_passed?: boolean
  overall_passed?: boolean
  elapsed_seconds?: number
  // Backend writes services_verified[] with passed: 0|1 (int). services[]
  // kept as optional alias for older artifacts that used a different shape.
  services_verified?: Array<{
    run_id?: string
    service?: string
    argocd_app?: string
    expected_tag?: string
    check_healthy?: number
    check_synced?: number
    check_tag?: number
    check_pods?: number
    passed?: number
    failure_reasons?: string[]
    verified_at?: string
  }>
  services?: Array<{
    service?: string
    passed?: boolean
    expected_tag?: string
    failure_reason?: string
  }>
}

export interface RegressionArtifact {
  suite_result?: string
  build_number?: number
  allure_url?: string
  suite_build_url?: string
  test_job?: string
  elapsed_minutes?: number
  success?: boolean
  suite_xml?: string
  automation_branch?: string
  error?: string
}

export interface RunArtifacts {
  jira?: Record<string, unknown>
  diff?: DiffArtifact
  qa_plan?: Record<string, unknown>
  scaffold?: Record<string, unknown>
  memory?: Record<string, unknown>
  deployment?: DeploymentArtifact
  verification?: VerificationArtifact
  regression?: RegressionArtifact
}

export interface DeploymentArtifact {
  pipeline_run_id?: string
  service?: string
  environment?: string
  service_branch?: string
  automation_branch?: string
  suite_xml?: string
  java_version?: number
  tomcat_version?: number
  /** true = tomcat_version came from services.json override; false = derived from java_to_tomcat map */
  tomcat_explicit?: boolean
  status?: string
  current_phase?: string
  test_result?: string
  test_build_number?: number
  test_url?: string
  allure_url?: string
  pr_url?: string
  duration_seconds?: number
  suite_results?: {
    passed: number
    failed: number
    skipped: number
  }
  error?: string
  expected_tag?: string
  deploy_result?: string
  jenkins_deploy?: {
    jenkins_build_url?: string
    jenkins_build_number?: number
  }
  /** Present when Jenkins deploy was not started (e.g. no PR). */
  skipped?: boolean
  reason?: string
}

export interface WorkflowRequest {
  jira_id: string
  service?: string | null
  llm?: string | null
  full?: boolean
  skip_memory?: boolean
  max_repair_attempts?: number
  compile_gate_enabled?: boolean
  environment?: string | null
}

export type BatchStatus = 'context_building' | 'generating' | 'completed' | 'failed'

export interface BatchMember {
  batch_id: string
  run_id: string
  jira_id: string
  service: string | null
  context_status: 'pending' | 'ready' | 'failed'
  generation_status: 'pending' | 'completed' | 'failed'
  run_status: string | null
  current_stage: string | null
  error: string | null
  pr_url: string | null
}

export interface BatchRun {
  batch_id: string
  name: string | null
  status: BatchStatus
  total_count: number
  context_ready_count: number
  on_context_failure: 'require_all' | 'best_effort'
  started_at: string
  updated_at: string
  error: string | null
  members?: BatchMember[]
}

export interface BatchRequest {
  name?: string | null
  jira_ids: string[]
  service?: string | null
  on_context_failure?: 'require_all' | 'best_effort'
  llm?: string | null
  skip_memory?: boolean
  max_repair_attempts?: number
  compile_gate_enabled?: boolean
  environment?: string | null
}

export interface SystemStatus {
  status: string
  version: string
}

// ── Knowledge Intelligence Layer — Golden Test Review ─────────────────────────

export type ReviewStatus = 'pending' | 'approved' | 'rejected' | 'skipped'

export interface ScoreBreakdown {
  business_depth: number
  assertion_quality: number
  provider_coverage: number
  callback_validation: number
  refund_coverage: number
  maintainability: number
  location_bonus: number
}

export interface GoldenCandidate {
  rank: number
  class: string
  method: string
  suite: string
  domain: string
  smoke: boolean
  score: number
  breakdown: ScoreBreakdown
  notes: string[]
  review_status: ReviewStatus
  reviewer_notes: string
  approved: boolean
  reviewed_by?: string
  reviewed_at?: string
}

export interface KnowledgeSummary {
  total: number
  pending: number
  approved: number
  rejected: number
  skipped: number
  goal: number
  ready: boolean
}
