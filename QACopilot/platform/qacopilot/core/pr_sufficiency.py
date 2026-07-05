"""PR sufficiency scorer — rule-based, fast (< 1 ms), deterministic.

Produces a ConfidenceResult that drives DiffWorker's source decision:
  HIGH   score ≥ 0.65 → "pr_analysis"  — skip git diff entirely
  HYBRID score ≥ 0.40 → "hybrid"       — PR data + git diff merged
  LOW    score < 0.40 → "git_diff"     — ignore PR data, use git diff only

Signal weights (total possible = 1.00):
  +0.15  PR fetch succeeded (baseline — API reachable)
  +0.25  changed_files non-empty (most important: we know what changed)
  +0.25  full_diff non-empty (actual code changes available)
  +0.10  PR state is MERGED (stable, no more force-pushes)
  +0.05  PR state is OPEN (some drift risk, lower than MERGED)
  +0.08  PR description ≥ 100 chars (author described intent)
  +0.05  reviewer comments present (discussion captured)
  +0.04  commit messages non-trivial (avg length > 20 chars)
  +0.03  changed file count ≥ 1 and ≤ 30 (scoped change)

Forced-zero conditions (any trigger → score = 0, fallback forced):
  - PR state == DECLINED (abandoned)
  - changed_files is empty after fetch
  - HTTP 403 / 404 (inaccessible or deleted)
  - Fetch raised network timeout / connection error

Penalties (reduce score, do not force zero):
  - full_diff empty AND state != MERGED        → −0.20
  - changed file count > 50 (mega-PR)          → −0.10
  - all changed files are config/XML/YAML only → −0.15
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional

if TYPE_CHECKING:
    from .pr_reader import PRData

# ── Thresholds ─────────────────────────────────────────────────────────────────
# Defaults — overridden at runtime by load_thresholds() reading integrations.yaml.
HIGH = 0.65
HYBRID = 0.40


def load_thresholds() -> tuple[float, float]:
    """Return (pr_analysis_threshold, hybrid_threshold) from integrations.yaml.

    Falls back to module-level defaults if the config is missing or malformed.
    Called once per DiffWorker.process() — cheap (cached by config loader).
    """
    try:
        from .config import load_integrations_config
        cfg = load_integrations_config()
        pr_first = cfg.get("pr_first") or {}
        high = float(pr_first.get("pr_analysis_threshold", HIGH))
        hybrid = float(pr_first.get("hybrid_threshold", HYBRID))
        # Sanity: hybrid must be < high, both in (0, 1)
        if 0 < hybrid < high < 1.0:
            return high, hybrid
    except Exception:
        pass
    return HIGH, HYBRID

# File extensions considered "config-only" (no Java logic changed)
_CONFIG_EXTENSIONS = {
    ".xml", ".yaml", ".yml", ".properties", ".json", ".toml",
    ".ini", ".cfg", ".conf", ".env",
}


@dataclass
class ConfidenceResult:
    score: float
    decision: str                  # "pr_analysis" | "hybrid" | "git_diff"
    signals: Dict[str, float]      # signal name → contribution applied
    fallback_reason: Optional[str] = None


def score(pr: "PRData") -> ConfidenceResult:
    """Score *pr* and return a ConfidenceResult.

    *pr* must be a PRData instance that was successfully fetched (not None).
    For forced-zero cases (fetch failures, DECLINED state) callers should pass
    a sentinel or never call this — see score_or_fallback().
    """
    signals: Dict[str, float] = {}
    total = 0.0
    fallback_reason: Optional[str] = None
    state = pr.state.upper()  # normalise once; _fetch_* methods should already uppercase

    # ── forced-zero checks ─────────────────────────────────────────────────────
    if state == "DECLINED":
        return ConfidenceResult(
            score=0.0,
            decision="git_diff",
            signals={"state_declined": 0.0},
            fallback_reason="PR is DECLINED (abandoned)",
        )

    if not pr.changed_files:
        return ConfidenceResult(
            score=0.0,
            decision="git_diff",
            signals={"empty_changed_files": 0.0},
            fallback_reason="PR changed_files list is empty",
        )

    # ── positive signals ───────────────────────────────────────────────────────
    # Baseline: fetch succeeded
    total += 0.15
    signals["fetch_succeeded"] = 0.15

    if pr.changed_files:
        total += 0.25
        signals["changed_files_present"] = 0.25

    if pr.diff and pr.diff.strip():
        total += 0.25
        signals["full_diff_present"] = 0.25

    if state == "MERGED":
        total += 0.10
        signals["state_merged"] = 0.10
    elif state == "OPEN":
        total += 0.05
        signals["state_open"] = 0.05

    if pr.description and len(pr.description) >= 100:
        total += 0.08
        signals["description_present"] = 0.08

    if pr.comments:
        total += 0.05
        signals["reviewer_comments"] = 0.05

    if pr.commits:
        avg_len = sum(len(m) for m in pr.commits) / len(pr.commits)
        if avg_len > 20:
            total += 0.04
            signals["commit_messages_nontrivial"] = 0.04

    n_files = len(pr.changed_files)
    if 1 <= n_files <= 30:
        total += 0.03
        signals["scoped_change"] = 0.03

    # ── penalties ──────────────────────────────────────────────────────────────
    if (not pr.diff or not pr.diff.strip()) and state != "MERGED":
        total -= 0.20
        signals["no_diff_not_merged"] = -0.20

    if n_files > 50:
        total -= 0.10
        signals["mega_pr"] = -0.10

    if _all_config_files(pr.changed_files):
        total -= 0.15
        signals["config_only"] = -0.15
        fallback_reason = "All changed files are config/XML/YAML — no Java logic changed"

    total = round(max(0.0, min(total, 1.0)), 2)

    high_t, hybrid_t = load_thresholds()
    if total >= high_t:
        decision = "pr_analysis"
    elif total >= hybrid_t:
        decision = "hybrid"
    else:
        decision = "git_diff"

    return ConfidenceResult(
        score=total,
        decision=decision,
        signals=signals,
        fallback_reason=fallback_reason,
    )


def score_or_fallback(pr: Optional["PRData"], fetch_error: Optional[str] = None) -> ConfidenceResult:
    """Entry point for callers that may have a None pr (fetch failed).

    Returns a forced-zero ConfidenceResult when pr is None or fetch_error is set.
    """
    if fetch_error:
        return ConfidenceResult(
            score=0.0,
            decision="git_diff",
            signals={},
            fallback_reason=f"PR fetch error: {fetch_error}",
        )
    if pr is None:
        return ConfidenceResult(
            score=0.0,
            decision="git_diff",
            signals={},
            fallback_reason="PR fetch returned no data",
        )
    return score(pr)


# ── helpers ────────────────────────────────────────────────────────────────────

def _all_config_files(changed_files: List[str]) -> bool:
    """True when every changed file has a config-only extension."""
    if not changed_files:
        return False
    return all(
        any(f.lower().endswith(ext) for ext in _CONFIG_EXTENSIONS)
        for f in changed_files
    )
