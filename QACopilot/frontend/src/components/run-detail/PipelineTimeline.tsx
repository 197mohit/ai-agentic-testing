import { useState } from 'react'
import { Check, X, Loader2, Circle, ExternalLink, Minus, ChevronDown, MessageSquare } from 'lucide-react'
import { cn, fmtDuration, regressionAllureUrl, regressionBuildUrl } from '@/lib/utils'
import { buildUiStages, type StageInfo } from '@/lib/pipelineStages'
import type { WorkflowEvent, RunArtifacts, DiffArtifact } from '@/lib/types'

function StageDot({ status }: { status: StageInfo['status'] }) {
  if (status === 'completed') return <Check size={12} className="text-emerald-400" />
  if (status === 'skipped')  return <Minus size={12} className="text-amber-400/90" />
  if (status === 'failed')    return <X size={12} className="text-red-400" />
  if (status === 'running')   return <Loader2 size={12} className="text-blue-400 animate-spin" />
  return <Circle size={12} className="text-[#5a5a6a]" />
}

// ── PR-First UI helpers ────────────────────────────────────────────────────────

const SOURCE_CONFIG: Record<string, { label: string; classes: string }> = {
  pr_analysis: { label: 'PR Analysis',  classes: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/20' },
  hybrid:      { label: 'Hybrid',       classes: 'bg-amber-500/15 text-amber-400/90 border-amber-500/20' },
  git_diff:    { label: 'Git Diff',     classes: 'bg-[#33333d]/50 text-[#9090a0] border-[#33333d]' },
  jira_only:   { label: 'Jira Only',   classes: 'bg-orange-500/15 text-orange-400 border-orange-500/20' },
}

function ChangeSourceBadge({ source }: { source: string }) {
  const cfg = SOURCE_CONFIG[source] ?? SOURCE_CONFIG.git_diff
  return (
    <span className={cn('inline-flex items-center px-1.5 py-0.5 rounded border text-[10px] font-medium', cfg.classes)}>
      {cfg.label}
    </span>
  )
}

function DiffStageDetail({ diff }: { diff: DiffArtifact }) {
  const [reviewerOpen, setReviewerOpen] = useState(false)

  const {
    source, confidence, fallback_reason,
    pr_url, pr_title, pr_state, pr_author,
    reviewer_comments = [], unresolved_comment_count = 0,
    stat, changed_files = [],
  } = diff

  const hasPR = !!pr_url && (source === 'pr_analysis' || source === 'hybrid')

  return (
    <div className="mt-1.5 space-y-2">
      {/* Stat summary */}
      {stat && (
        <p className="text-[10px] text-[#5a5a6a] font-mono">{stat}</p>
      )}
      {!stat && changed_files.length > 0 && (
        <p className="text-[10px] text-[#5a5a6a] font-mono">{changed_files.length} file(s) changed</p>
      )}

      {/* Confidence bar */}
      {confidence !== undefined && (
        <div className="flex items-center gap-2">
          <span className="text-[10px] text-[#5a5a6a] w-16 flex-shrink-0">Confidence</span>
          <div className="h-1 w-28 rounded-full bg-[#33333d] flex-shrink-0">
            <div
              className={cn('h-1 rounded-full',
                confidence >= 0.65 ? 'bg-emerald-500'
                  : confidence >= 0.40 ? 'bg-amber-500'
                  : 'bg-[#5a5a6a]',
              )}
              style={{ width: `${Math.round(confidence * 100)}%` }}
            />
          </div>
          <span className="text-[10px] font-mono text-[#9090a0]">{Math.round(confidence * 100)}%</span>
        </div>
      )}

      {/* Fallback reason chip — shown when not pr_analysis */}
      {fallback_reason && source !== 'pr_analysis' && (
        <p className="text-[10px] text-amber-400/80 font-mono bg-amber-500/8 border border-amber-500/15 rounded px-2 py-0.5 w-fit max-w-xs truncate">
          Fallback: {fallback_reason}
        </p>
      )}

      {/* PR metadata card */}
      {hasPR && (
        <div className="p-2 rounded-lg bg-[#18181d] border border-[#33333d] space-y-1">
          <div className="flex items-center gap-2 min-w-0">
            {pr_title && (
              <span className="text-[11px] text-[#c0c0cc] font-medium truncate flex-1">{pr_title}</span>
            )}
            {pr_state && (
              <span className={cn(
                'text-[10px] px-1.5 py-0.5 rounded border font-mono flex-shrink-0',
                pr_state === 'MERGED' ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                  : 'bg-blue-500/10 text-blue-400 border-blue-500/20',
              )}>
                {pr_state}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 text-[10px] text-[#5a5a6a] font-mono flex-wrap">
            {pr_author && <span>{pr_author}</span>}
            {unresolved_comment_count > 0 && (
              <span className="text-amber-400/80">{unresolved_comment_count} unresolved</span>
            )}
            <a
              href={pr_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-0.5 text-indigo-400 hover:text-indigo-300"
            >
              <ExternalLink size={9} /> View PR
            </a>
          </div>
        </div>
      )}

      {/* Reviewer Insights — collapsed by default */}
      {reviewer_comments.length > 0 && (
        <div>
          <button
            onClick={() => setReviewerOpen(o => !o)}
            className="flex items-center gap-1 text-[10px] text-[#5a5a6a] hover:text-[#9090a0] transition-colors"
          >
            <MessageSquare size={10} />
            Reviewer Insights ({reviewer_comments.length})
            <ChevronDown size={10} className={cn('transition-transform', reviewerOpen && 'rotate-180')} />
          </button>
          {reviewerOpen && (
            <div className="mt-1.5 space-y-1 pl-1">
              {reviewer_comments.slice(0, 5).map((c, i) => (
                <p
                  key={i}
                  className={cn(
                    'text-[10px] font-mono px-2 py-1 rounded border truncate',
                    i < unresolved_comment_count
                      ? 'text-amber-400/80 bg-amber-500/8 border-amber-500/15'
                      : 'text-[#9090a0] bg-[#18181d] border-[#33333d]',
                  )}
                  title={c}
                >
                  {c}
                </p>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function stageLink(name: string, artifacts: RunArtifacts | undefined): { label: string; href: string } | null {
  if (name === 'scaffold' && artifacts?.scaffold) {
    const pr = (artifacts.scaffold as { pr_url?: string }).pr_url
    if (pr) return { label: 'View PR', href: pr }
  }
  if (name === 'deployment' && artifacts?.deployment) {
    const d = artifacts.deployment
    const jenkins = d.jenkins_deploy?.jenkins_build_url as string | undefined
    if (jenkins) return { label: 'Deploy build', href: jenkins }
  }
  if (name === 'regression' && artifacts) {
    const allure = regressionAllureUrl(artifacts)
    if (allure) return { label: 'Allure', href: allure }
    const build = regressionBuildUrl(artifacts)
    if (build) return { label: 'Jenkins', href: build }
  }
  return null
}

function stageSummary(name: string, artifacts: RunArtifacts | undefined): string | null {
  if (!artifacts) return null
  if (name === 'jira' && artifacts.jira) {
    const j = artifacts.jira as { issue?: { summary?: string; branch?: string } }
    return j.issue?.summary ?? j.issue?.branch ?? null
  }
  if (name === 'diff' && artifacts.diff) {
    const d = artifacts.diff as { stats?: { added?: number; removed?: number } }
    if (d.stats) return `+${d.stats.added ?? 0} −${d.stats.removed ?? 0} lines`
  }
  if (name === 'qa_plan' && artifacts.qa_plan) {
    const q = artifacts.qa_plan as { test_cases?: unknown[] }
    if (q.test_cases) return `${q.test_cases.length} test cases`
  }
  if (name === 'deployment' && artifacts.deployment) {
    const dep = artifacts.deployment
    const v = artifacts.verification
    const parts = [
      dep.environment,
      dep.expected_tag ? `tag ${dep.expected_tag}` : null,
      dep.deploy_result,
      (() => {
        const passed = v?.verification_passed ?? v?.overall_passed
        return passed === true ? 'Argo OK' : passed === false ? 'Argo fail' : null
      })(),
    ].filter(Boolean)
    return parts.length ? parts.join(' · ') : null
  }
  if (name === 'regression' && artifacts.regression) {
    const r = artifacts.regression
    if (r.suite_result) {
      return r.build_number
        ? `${r.suite_result} · #${r.build_number}`
        : r.suite_result
    }
    return r.suite_xml ?? null
  }
  return null
}

interface PipelineTimelineProps {
  events: WorkflowEvent[]
  artifacts?: RunArtifacts
}

export function PipelineTimeline({ events, artifacts }: PipelineTimelineProps) {
  const stages = buildUiStages(events)

  return (
    <div className="space-y-px">
      {stages.map((stage, i) => {
        const label = stage.label
        const summary = stageSummary(stage.name, artifacts)
        const link = stageLink(stage.name, artifacts)
        const duration = stage.startedAt
          ? fmtDuration(stage.startedAt, stage.completedAt ?? undefined)
          : null

        const isLast = i === stages.length - 1

        return (
          <div key={stage.name} className="flex gap-4">
            {/* Left: icon + connector */}
            <div className="flex flex-col items-center w-6 flex-shrink-0">
              <div className={cn(
                'w-6 h-6 rounded-full flex items-center justify-center flex-shrink-0',
                stage.status === 'completed' ? 'bg-emerald-500/15'
                  : stage.status === 'skipped' ? 'bg-amber-500/15'
                  : stage.status === 'failed' ? 'bg-red-500/15'
                  : stage.status === 'running' ? 'bg-blue-500/15'
                  : 'bg-[#18181d]',
              )}>
                <StageDot status={stage.status} />
              </div>
              {!isLast && (
                <div className={cn(
                  'w-px flex-1 my-1 min-h-[16px]',
                  stage.status === 'completed' ? 'bg-emerald-500/20'
                    : stage.status === 'skipped' ? 'bg-amber-500/20'
                    : 'bg-[#33333d]',
                )} />
              )}
            </div>

            {/* Right: content */}
            <div className={cn('flex-1 pb-4', isLast && 'pb-0')}>
              <div className="flex items-baseline gap-2 min-h-[24px] flex-wrap">
                <span className={cn(
                  'text-sm font-medium',
                  stage.status === 'completed' ? 'text-[#f0f0f3]'
                    : stage.status === 'skipped' ? 'text-amber-400/90'
                    : stage.status === 'failed' ? 'text-red-400'
                    : stage.status === 'running' ? 'text-blue-400'
                    : 'text-[#5a5a6a]',
                )}>
                  {label}
                </span>

                {/* Change Source badge — diff stage only */}
                {stage.name === 'diff' && artifacts?.diff?.source && (
                  <ChangeSourceBadge source={artifacts.diff.source} />
                )}

                {duration && (
                  <span className="text-xs text-[#5a5a6a] font-mono">{duration}</span>
                )}

                {link && (
                  <a
                    href={link.href}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-xs text-indigo-400 hover:text-indigo-300"
                  >
                    <ExternalLink size={10} />
                    {link.label}
                  </a>
                )}
              </div>

              {summary && stage.name !== 'diff' && (
                <p className="text-xs text-[#5a5a6a] mt-0.5 font-mono">{summary}</p>
              )}

              {/* Rich diff stage detail panel */}
              {stage.name === 'diff' && artifacts?.diff && (
                <DiffStageDetail diff={artifacts.diff} />
              )}

              {stage.error && (
                <p className="text-xs text-red-400 mt-1 font-mono">{stage.error}</p>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
