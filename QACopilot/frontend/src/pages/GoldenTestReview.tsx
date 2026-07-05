import { useState } from 'react'
import { CheckCircle2, XCircle, SkipForward, FlaskConical, Star, ChevronDown, ChevronUp } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useCandidates, useKnowledgeSummary, useReviewCandidate } from '@/hooks/useKnowledge'
import { getReviewerIdentity, setReviewerIdentity } from '@/lib/reviewerIdentity'
import type { GoldenCandidate, ReviewStatus, ScoreBreakdown } from '@/lib/types'

// ── Domain badge colours ──────────────────────────────────────────────────────
const DOMAIN_COLOURS: Record<string, string> = {
  'Refund':        'bg-red-500/15 text-red-400 border-red-500/25',
  'UPI':           'bg-blue-500/15 text-blue-400 border-blue-500/25',
  'UPI/Instaproxy':'bg-blue-500/15 text-blue-400 border-blue-500/25',
  'UPI/Offline':   'bg-blue-400/15 text-blue-300 border-blue-400/25',
  'EMI':           'bg-purple-500/15 text-purple-400 border-purple-500/25',
  'Promo/Deals':   'bg-yellow-500/15 text-yellow-400 border-yellow-500/25',
  'CheckoutJS/UI': 'bg-pink-500/15 text-pink-400 border-pink-500/25',
  'Subscription':  'bg-teal-500/15 text-teal-400 border-teal-500/25',
  'MerchantStatus':'bg-orange-500/15 text-orange-400 border-orange-500/25',
  'SavedCard':     'bg-indigo-500/15 text-indigo-400 border-indigo-500/25',
  'Notification':  'bg-cyan-500/15 text-cyan-400 border-cyan-500/25',
  'Smoke':         'bg-green-500/15 text-green-400 border-green-500/25',
}

function domainClass(domain: string): string {
  return DOMAIN_COLOURS[domain] ?? 'bg-[#2a2a3a] text-[#9090a8] border-[#3a3a4a]'
}

// ── Score bar ─────────────────────────────────────────────────────────────────
function ScoreBar({ label, value, max }: { label: string; value: number; max: number }) {
  const pct = max > 0 ? (value / max) * 100 : 0
  return (
    <div className="flex items-center gap-2">
      <span className="text-[10px] text-[#6a6a7a] w-24 truncate">{label}</span>
      <div className="flex-1 h-1.5 bg-[#2a2a3a] rounded-full overflow-hidden">
        <div
          className="h-full bg-violet-500/70 rounded-full"
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-[10px] text-[#8080a0] w-6 text-right">{value}/{max}</span>
    </div>
  )
}

// ── Progress bar ──────────────────────────────────────────────────────────────
function ProgressBar({ approved, goal }: { approved: number; goal: number }) {
  const pct = Math.min((approved / goal) * 100, 100)
  const done = approved >= goal
  return (
    <div className="flex items-center gap-3">
      <div className="flex-1 h-2 bg-[#1e1e2a] rounded-full overflow-hidden">
        <div
          className={cn('h-full rounded-full transition-all duration-500',
            done ? 'bg-emerald-500' : 'bg-violet-500')}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className={cn('text-xs font-semibold tabular-nums',
        done ? 'text-emerald-400' : 'text-[#c0c0d8]')}>
        {approved}/{goal}
      </span>
    </div>
  )
}

// ── Candidate card ────────────────────────────────────────────────────────────
function CandidateCard({ candidate, reviewerName }: { candidate: GoldenCandidate; reviewerName: string }) {
  const [expanded, setExpanded] = useState(false)
  const [notes, setNotes] = useState(candidate.reviewer_notes || '')
  const { mutate: review, isPending } = useReviewCandidate()

  const status = candidate.review_status
  const isDecided = status === 'approved' || status === 'rejected'
  const reviewerMissing = reviewerName.trim().length === 0

  const bd = candidate.breakdown as ScoreBreakdown

  function submit(decision: 'approved' | 'rejected' | 'skipped') {
    if (reviewerMissing) return
    review({ rank: candidate.rank, decision, notes, reviewer: reviewerName.trim() })
  }

  const shortClass = candidate.class.split('.').slice(-1)[0]
  const shortMethod = candidate.method.length > 55
    ? candidate.method.slice(0, 55) + '…'
    : candidate.method

  return (
    <div className={cn(
      'border rounded-lg overflow-hidden transition-all',
      status === 'approved' ? 'border-emerald-500/30 bg-emerald-500/5' :
      status === 'rejected' ? 'border-red-500/20 bg-red-500/4' :
      status === 'skipped'  ? 'border-[#2a2a3a] opacity-60' :
      'border-[#2a2a3a] bg-[#0f0f18]'
    )}>
      {/* Header row */}
      <div className="flex items-start gap-3 px-4 py-3">
        {/* Rank + score */}
        <div className="flex flex-col items-center gap-0.5 flex-shrink-0 w-10">
          <span className="text-[10px] text-[#5a5a6a]">#{candidate.rank}</span>
          <span className={cn(
            'text-base font-bold tabular-nums',
            candidate.score >= 18 ? 'text-emerald-400' :
            candidate.score >= 14 ? 'text-yellow-400' : 'text-[#8080a0]'
          )}>{candidate.score}</span>
        </div>

        {/* Main info */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap mb-1">
            <span className={cn('text-[10px] px-1.5 py-0.5 rounded border font-medium', domainClass(candidate.domain))}>
              {candidate.domain}
            </span>
            {candidate.smoke && (
              <span className="text-[10px] px-1.5 py-0.5 rounded border bg-green-500/10 text-green-400 border-green-500/25 font-medium flex items-center gap-1">
                <Star size={9} />SMOKE
              </span>
            )}
            {status === 'approved' && (
              <span className="text-[10px] px-1.5 py-0.5 rounded border bg-emerald-500/15 text-emerald-400 border-emerald-500/30 font-semibold">
                APPROVED
              </span>
            )}
            {status === 'rejected' && (
              <span className="text-[10px] px-1.5 py-0.5 rounded border bg-red-500/15 text-red-400 border-red-500/30 font-semibold">
                REJECTED
              </span>
            )}
          </div>
          <p className="text-xs font-semibold text-[#e0e0f0] truncate">{shortClass}</p>
          <p className="text-[11px] text-[#7a7a9a] truncate mt-0.5 font-mono">{shortMethod}</p>
          <p className="text-[10px] text-[#4a4a62] mt-0.5">{candidate.suite}</p>
        </div>

        {/* Expand toggle */}
        <button
          onClick={() => setExpanded(v => !v)}
          className="flex-shrink-0 p-1 text-[#5a5a6a] hover:text-[#c0c0d8] transition-colors"
        >
          {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
      </div>

      {/* Expanded: breakdown + notes + buttons */}
      {expanded && (
        <div className="px-4 pb-4 border-t border-[#1e1e2a] pt-3 space-y-3">
          {/* Score breakdown */}
          <div className="space-y-1.5">
            <p className="text-[10px] font-semibold text-[#5a5a6a] uppercase tracking-wider">Score Breakdown</p>
            <ScoreBar label="Business Depth"    value={bd.business_depth}    max={5} />
            <ScoreBar label="Assertion Quality" value={bd.assertion_quality} max={5} />
            <ScoreBar label="Provider Coverage" value={bd.provider_coverage} max={3} />
            <ScoreBar label="Callback Valid."   value={bd.callback_validation} max={3} />
            <ScoreBar label="Refund Coverage"   value={bd.refund_coverage}   max={2} />
            <ScoreBar label="Maintainability"   value={bd.maintainability}   max={3} />
            <ScoreBar label="Location Bonus"    value={bd.location_bonus}    max={3} />
          </div>

          {/* Notes chips */}
          {candidate.notes.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {candidate.notes.map(n => (
                <span key={n} className="text-[10px] px-1.5 py-0.5 rounded bg-[#1e1e2a] text-[#7a7a9a] border border-[#2a2a3a]">
                  {n}
                </span>
              ))}
            </div>
          )}

          {/* Reviewer notes input */}
          {!isDecided && (
            <div>
              <label className="text-[10px] text-[#5a5a6a] block mb-1">Reason (optional)</label>
              <input
                type="text"
                value={notes}
                onChange={e => setNotes(e.target.value)}
                placeholder="Why approve / reject…"
                className="w-full px-2.5 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] placeholder-[#5a5a6a] focus:outline-none focus:border-violet-500/50"
              />
            </div>
          )}

          {/* Decision result when decided */}
          {isDecided && candidate.reviewer_notes && (
            <p className="text-[11px] text-[#7a7a9a] italic">"{candidate.reviewer_notes}"</p>
          )}
          {isDecided && candidate.reviewed_by && (
            <p className="text-[10px] text-[#5a5a6a]">Reviewed by {candidate.reviewed_by}</p>
          )}

          {/* Action buttons */}
          {!isDecided && (
            <div className="flex flex-col gap-1.5">
              {reviewerMissing && (
                <p className="text-[10px] text-amber-400">Enter your name above to enable review actions.</p>
              )}
              <div className="flex gap-2">
              <button
                onClick={() => submit('approved')}
                disabled={isPending || reviewerMissing}
                title={reviewerMissing ? 'Enter reviewer name above first' : undefined}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/35 text-emerald-400 border border-emerald-500/30 text-xs font-semibold transition-colors disabled:opacity-50"
              >
                <CheckCircle2 size={12} />Approve
              </button>
              <button
                onClick={() => submit('rejected')}
                disabled={isPending || reviewerMissing}
                title={reviewerMissing ? 'Enter reviewer name above first' : undefined}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-red-600/15 hover:bg-red-600/25 text-red-400 border border-red-500/25 text-xs font-semibold transition-colors disabled:opacity-50"
              >
                <XCircle size={12} />Reject
              </button>
              <button
                onClick={() => submit('skipped')}
                disabled={isPending || reviewerMissing}
                title={reviewerMissing ? 'Enter reviewer name above first' : undefined}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1e1e2a] hover:bg-[#2a2a3a] text-[#7a7a9a] border border-[#3a3a4a] text-xs transition-colors disabled:opacity-50"
              >
                <SkipForward size={12} />Skip
              </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────
type FilterTab = 'all' | ReviewStatus

export function GoldenTestReview() {
  const [filter, setFilter] = useState<FilterTab>('all')
  const [domainFilter, setDomainFilter] = useState('')
  const [reviewerName, setReviewerNameState] = useState(getReviewerIdentity)

  function handleReviewerNameChange(value: string) {
    setReviewerNameState(value)
    setReviewerIdentity(value)
  }

  const { data: candidatesData, isLoading, error } = useCandidates()
  const { data: summary } = useKnowledgeSummary()

  const candidates = candidatesData?.candidates ?? []

  const domains = [...new Set(candidates.map(c => c.domain))].sort()

  const filtered = candidates.filter(c => {
    if (filter !== 'all' && c.review_status !== filter) return false
    if (domainFilter && c.domain !== domainFilter) return false
    return true
  })

  const tabs: { key: FilterTab; label: string; count?: number }[] = [
    { key: 'all',      label: 'All',      count: candidates.length },
    { key: 'pending',  label: 'Pending',  count: summary?.pending },
    { key: 'approved', label: 'Approved', count: summary?.approved },
    { key: 'rejected', label: 'Rejected', count: summary?.rejected },
    { key: 'skipped',  label: 'Skipped',  count: summary?.skipped },
  ]

  return (
    <div className="max-w-3xl mx-auto px-4 py-6">

      {/* Page header */}
      <div className="flex items-center gap-3 mb-5">
        <div className="w-8 h-8 rounded-lg bg-violet-600/20 border border-violet-500/30 flex items-center justify-center flex-shrink-0">
          <FlaskConical size={15} className="text-violet-400" />
        </div>
        <div className="flex-1 min-w-0">
          <h1 className="text-sm font-semibold text-[#f0f0f3]">Golden Test Review</h1>
          <p className="text-[11px] text-[#5a5a6a]">Select 20 tests to become knowledge references</p>
        </div>
        {summary?.ready && (
          <span className="text-[11px] px-2.5 py-1 rounded-lg bg-emerald-500/15 text-emerald-400 border border-emerald-500/25 font-semibold">
            Ready for Phase 4 ✓
          </span>
        )}
      </div>

      {/* Reviewer identity — persisted in localStorage, required to approve/reject/skip */}
      <div className="card px-4 py-3 mb-4">
        <label className="text-[10px] text-[#5a5a6a] block mb-1">Your name or email (required to review)</label>
        <input
          type="text"
          value={reviewerName}
          onChange={e => handleReviewerNameChange(e.target.value)}
          placeholder="you@paytmpayments.com"
          className="w-full px-2.5 py-1.5 rounded-lg bg-[#111114] border border-[#33333d] text-xs text-[#d0d0d8] placeholder-[#5a5a6a] focus:outline-none focus:border-violet-500/50"
        />
      </div>

      {/* Progress */}
      {summary && (
        <div className="card px-4 py-3 mb-4">
          <div className="flex items-center justify-between mb-2">
            <span className="text-[11px] text-[#7a7a9a]">Approval Progress</span>
            <span className="text-[11px] text-[#5a5a6a]">Goal: {summary.goal} approvals</span>
          </div>
          <ProgressBar approved={summary.approved} goal={summary.goal} />
          <div className="flex gap-4 mt-2">
            {[
              { label: 'Pending',  val: summary.pending,  cls: 'text-[#7a7a9a]' },
              { label: 'Approved', val: summary.approved, cls: 'text-emerald-400' },
              { label: 'Rejected', val: summary.rejected, cls: 'text-red-400' },
              { label: 'Skipped',  val: summary.skipped,  cls: 'text-[#5a5a6a]' },
            ].map(({ label, val, cls }) => (
              <div key={label} className="flex flex-col">
                <span className={cn('text-xs font-semibold tabular-nums', cls)}>{val}</span>
                <span className="text-[10px] text-[#4a4a62]">{label}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Filter bar */}
      <div className="flex items-center gap-2 mb-4 flex-wrap">
        {/* Status tabs */}
        <div className="flex gap-1 bg-[#0f0f18] border border-[#1e1e2a] rounded-lg p-0.5">
          {tabs.map(tab => (
            <button
              key={tab.key}
              onClick={() => setFilter(tab.key)}
              className={cn(
                'px-2.5 py-1 rounded-md text-[11px] font-medium transition-all',
                filter === tab.key
                  ? 'bg-violet-600/20 text-violet-300 border border-violet-500/30'
                  : 'text-[#6a6a7a] hover:text-[#c0c0d8]'
              )}
            >
              {tab.label}
              {tab.count != null && (
                <span className="ml-1 text-[10px] opacity-70">{tab.count}</span>
              )}
            </button>
          ))}
        </div>

        {/* Domain filter */}
        <select
          value={domainFilter}
          onChange={e => setDomainFilter(e.target.value)}
          className="px-2.5 py-1.5 rounded-lg bg-[#0f0f18] border border-[#1e1e2a] text-[11px] text-[#9090a8] focus:outline-none focus:border-violet-500/50"
        >
          <option value="">All Domains</option>
          {domains.map(d => <option key={d} value={d}>{d}</option>)}
        </select>

        <span className="ml-auto text-[11px] text-[#4a4a62]">{filtered.length} shown</span>
      </div>

      {/* Loading / error */}
      {isLoading && (
        <div className="py-16 text-center text-xs text-[#5a5a6a]">Loading candidates…</div>
      )}
      {error && (
        <div className="py-8 text-center text-xs text-red-400">
          Failed to load candidates. Is the orchestrator running?
        </div>
      )}

      {/* Candidate list */}
      {!isLoading && !error && (
        <div className="space-y-2">
          {filtered.length === 0 && (
            <div className="py-12 text-center text-xs text-[#5a5a6a]">No candidates match the filter.</div>
          )}
          {filtered.map(c => <CandidateCard key={c.rank} candidate={c} reviewerName={reviewerName} />)}
        </div>
      )}
    </div>
  )
}
