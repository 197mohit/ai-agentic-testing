import { ExternalLink, Server, GitBranch, Coffee, Container, TestTube2, Loader2, Check, X, Circle } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { DeploymentArtifact, VerificationArtifact, RegressionArtifact, RunStatus } from '@/lib/types'

// ── Row helper ────────────────────────────────────────────────────────────────

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-4 py-2 border-b border-[#33333d]/60 last:border-0">
      <span className="text-xs text-[#5a5a6a] w-28 flex-shrink-0 pt-0.5">{label}</span>
      <span className="text-xs text-[#f0f0f3] font-mono flex-1">{children}</span>
    </div>
  )
}

// ── Phase row ─────────────────────────────────────────────────────────────────

type PhaseStatus = 'pending' | 'running' | 'completed' | 'failed'

interface PhaseInfo {
  label: string
  status: PhaseStatus
  statusText?: string | null
}

function PhaseIcon({ status }: { status: PhaseStatus }) {
  if (status === 'running')
    return <Loader2 size={14} className="text-blue-400 animate-spin flex-shrink-0" />
  if (status === 'completed')
    return <Check size={14} className="text-emerald-400 flex-shrink-0" />
  if (status === 'failed')
    return <X size={14} className="text-red-400 flex-shrink-0" />
  return <Circle size={14} className="text-[#5a5a6a] flex-shrink-0" />
}

function PhaseRow({ phase }: { phase: PhaseInfo }) {
  return (
    <div className="flex items-center gap-2.5 py-1.5">
      <PhaseIcon status={phase.status} />
      <span className={cn(
        'text-sm flex-1',
        phase.status === 'running'   ? 'text-blue-400'
          : phase.status === 'completed' ? 'text-[#f0f0f3]'
          : phase.status === 'failed'    ? 'text-red-400'
          : 'text-[#5a5a6a]',
      )}>
        {phase.label}
      </span>
      {phase.statusText && (
        <span className="text-xs text-[#5a5a6a] font-mono shrink-0">{phase.statusText}</span>
      )}
    </div>
  )
}

// ── Phase derivation helpers ───────────────────────────────────────────────────

function deployArgoPhase(
  currentStage: string | null | undefined,
  data: DeploymentArtifact,
  verification: VerificationArtifact | undefined,
): PhaseInfo {
  // Running: Jenkins deploy in progress
  if (currentStage === 'deployment') {
    return { label: 'Deploy & ArgoCD', status: 'running', statusText: 'Deploying…' }
  }
  // Running: ArgoCD verification in progress
  if (currentStage === 'verification') {
    return { label: 'Deploy & ArgoCD', status: 'running', statusText: 'ArgoCD verifying…' }
  }
  // ArgoCD result known — canonical field is verification_passed
  // (overall_passed kept as fallback for older artifacts)
  if (verification) {
    const passed = verification.verification_passed ?? verification.overall_passed
    if (passed) {
      return { label: 'Deploy & ArgoCD', status: 'completed', statusText: 'ArgoCD OK' }
    }
    if (passed === false) {
      return { label: 'Deploy & ArgoCD', status: 'failed', statusText: 'ArgoCD failed' }
    }
    // passed is undefined — treat as not-yet-known, fall through to deploy_result
  }
  // Deployment done (no verification yet / skipped)
  if (data.deploy_result === 'SUCCESS') {
    return { label: 'Deploy & ArgoCD', status: 'completed', statusText: data.deploy_result }
  }
  if (data.deploy_result && data.deploy_result !== 'SUCCESS') {
    return { label: 'Deploy & ArgoCD', status: 'failed', statusText: data.deploy_result }
  }
  // Pending
  return { label: 'Deploy & ArgoCD', status: 'pending' }
}

function testingPhase(
  currentStage: string | null | undefined,
  data: DeploymentArtifact,
  regression: RegressionArtifact | undefined,
): PhaseInfo {
  if (regression) {
    const status: PhaseStatus = regression.success ? 'completed' : regression.suite_result ? 'failed' : 'running'
    const statusText = regression.suite_result ?? regression.suite_xml ?? null
    return { label: 'On-demand testing', status, statusText }
  }
  // Jenkins pipeline is in TESTING phase
  if (
    currentStage === 'regression'
    || data.current_phase === 'TESTING'
    || data.status === 'TESTING'
  ) {
    return {
      label: 'On-demand testing',
      status: 'running',
      statusText: data.suite_xml ?? 'Running tests…',
    }
  }
  // Pending — show suite XML as a preview if known
  return {
    label: 'On-demand testing',
    status: 'pending',
    statusText: data.suite_xml ?? null,
  }
}

// ── Result / phase colour maps ─────────────────────────────────────────────────

const RESULT_COLOR: Record<string, string> = {
  SUCCESS:   'text-emerald-400',
  FAILURE:   'text-red-400',
  UNKNOWN:   'text-[#9090a0]',
  ABORTED:   'text-amber-400',
  COMPLETED: 'text-emerald-400',
  ERROR:     'text-red-400',
  TESTING:   'text-blue-400',
  SKIPPED:   'text-[#5a5a6a]',
}

// ── Props ──────────────────────────────────────────────────────────────────────

interface DeploymentPanelProps {
  data: DeploymentArtifact
  verification?: VerificationArtifact
  regression?: RegressionArtifact
  runStatus?: RunStatus
  currentStage?: string | null
}

// ── Component ─────────────────────────────────────────────────────────────────

export function DeploymentPanel({ data, verification, regression, currentStage }: DeploymentPanelProps) {
  if (data.skipped) {
    return (
      <div className="rounded-xl border border-[#33333d] bg-[#111114] overflow-hidden">
        <div className="flex items-center gap-2 px-4 py-3 border-b border-[#33333d] bg-[#18181d]">
          <Server size={13} className="text-[#5a5a6a]" />
          <span className="text-sm font-medium text-[#f0f0f3]">Deploy &amp; test</span>
          <span className="text-xs font-mono text-amber-400/90">skipped</span>
        </div>
        <div className="px-4 py-3 text-xs text-[#9090a0] font-mono">
          {data.reason ?? 'No deployment was triggered.'}
        </div>
      </div>
    )
  }

  const pipelineStatus = data.status ?? 'UNKNOWN'
  const isRunning = !['COMPLETED', 'ERROR', 'ABORTED'].includes(pipelineStatus)

  const phase1 = deployArgoPhase(currentStage, data, verification)
  const phase2 = testingPhase(currentStage, data, regression)

  return (
    <div className="rounded-xl border border-[#33333d] bg-[#111114] overflow-hidden">

      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-[#33333d] bg-[#18181d]">
        <div className="flex items-center gap-2">
          <Server size={13} className="text-[#5a5a6a]" />
          <span className="text-sm font-medium text-[#f0f0f3]">Deploy &amp; test</span>
        </div>
        <span className={cn(
          'text-xs font-semibold font-mono',
          isRunning ? 'text-blue-400 animate-pulse' : (RESULT_COLOR[pipelineStatus] ?? 'text-[#9090a0]'),
        )}>
          {pipelineStatus}
        </span>
      </div>

      {/* Pipeline Phases */}
      <div className="px-4 pt-3 pb-1 border-b border-[#33333d]">
        <p className="text-[10px] text-[#5a5a6a] font-semibold tracking-widest uppercase mb-1">
          Pipeline Phases
        </p>
        <PhaseRow phase={phase1} />
        <PhaseRow phase={phase2} />
      </div>

      {/* Fields */}
      <div className="px-4 py-2">
        {data.environment && <Row label="Environment">{data.environment}</Row>}
        {data.service && <Row label="Service">{data.service}</Row>}
        {data.service_branch && (
          <Row label="Branch">
            <span className="flex items-center gap-1.5">
              <GitBranch size={10} className="text-[#5a5a6a]" />
              {data.service_branch}
            </span>
          </Row>
        )}
        {data.automation_branch && (
          <Row label="Auto branch">{data.automation_branch}</Row>
        )}
        {data.suite_xml && (
          <Row label="Suite">{data.suite_xml}</Row>
        )}
        {data.java_version != null && (
          <Row label="Java version">
            <span className="flex items-center gap-1.5">
              <Coffee size={10} className="text-amber-500" />
              Java {data.java_version}
              <span className="text-[#5a5a6a]">(java{data.java_version})</span>
            </span>
          </Row>
        )}
        {data.tomcat_version != null && (
          <Row label="Tomcat version">
            <span className="flex items-center gap-1.5">
              <Container size={10} className="text-orange-400" />
              Tomcat {data.tomcat_version}
              <span className="text-[#5a5a6a]">(tomcat-{data.tomcat_version})</span>
              {data.tomcat_explicit === true ? (
                <span className="ml-1 px-1 py-0.5 rounded text-[10px] font-semibold bg-violet-500/15 text-violet-400 border border-violet-500/25">
                  override
                </span>
              ) : (
                <span className="ml-1 px-1 py-0.5 rounded text-[10px] font-semibold bg-[#33333d] text-[#9090a0] border border-[#33333d]">
                  derived
                </span>
              )}
            </span>
          </Row>
        )}

        {/* Suite test counts */}
        {data.suite_results && (
          <Row label="Suite counts">
            <span className="flex items-center gap-3">
              <span className="flex items-center gap-1">
                <TestTube2 size={10} className="text-emerald-400" />
                <span className="text-emerald-400">{data.suite_results.passed} pass</span>
              </span>
              <span className="text-red-400">{data.suite_results.failed} fail</span>
              <span className="text-[#5a5a6a]">{data.suite_results.skipped} skip</span>
            </span>
          </Row>
        )}

        {/* Error */}
        {data.error && (
          <div className="mt-2 p-2 rounded bg-red-500/10 border border-red-500/20">
            <p className="text-xs text-red-400 font-mono">{data.error}</p>
          </div>
        )}

        {/* Links */}
        <div className="flex items-center gap-3 mt-3 pt-2 border-t border-[#33333d]/60">
          {data.jenkins_deploy?.jenkins_build_url && (
            <a href={data.jenkins_deploy.jenkins_build_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-xs text-indigo-400 hover:text-indigo-300">
              <ExternalLink size={10} /> Deploy build
            </a>
          )}
          {(regression?.allure_url ?? data.allure_url) && (
            <a href={regression?.allure_url ?? data.allure_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-xs text-indigo-400 hover:text-indigo-300">
              <ExternalLink size={10} /> Allure Report
            </a>
          )}
          {(regression?.suite_build_url ?? data.test_url) && (
            <a href={regression?.suite_build_url ?? data.test_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-xs text-indigo-400 hover:text-indigo-300">
              <ExternalLink size={10} /> Jenkins Test
            </a>
          )}
          {!data.jenkins_deploy?.jenkins_build_url && !data.allure_url && !regression?.allure_url
            && !data.test_url && !regression?.suite_build_url && (
            <span className="text-xs text-[#5a5a6a]">Links available after completion</span>
          )}
        </div>
      </div>
    </div>
  )
}
