"""ChangeContext — unified change-understanding model for the PR-first strategy.

Source hierarchy:
  "pr_analysis"  confidence ≥ 0.65 — PR data only; git diff skipped
  "hybrid"       confidence ≥ 0.40 — PR data + git diff merged
  "git_diff"     confidence < 0.40 or no PR — git diff only (existing path)
  "jira_only"    repo skipped, no diff available at all

Backward compatibility guarantee: to_diff_payload() always returns the same
keys that DiffWorker previously produced (stat, changed_files, commit_log,
summary, full_diff_path, skipped). New keys are additive.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Literal, Optional

from .pr_reader import PRData
from . import pr_sufficiency

ChangeSource = Literal["pr_analysis", "hybrid", "git_diff", "jira_only"]


def _merge_contexts(pr: "PRData", git: dict) -> dict:
    """Merge PR semantic data with git diff code-level detail for hybrid mode.

    Rules:
    - changed_files: PR list first (semantic/reviewed), git extras appended (catches
      files Bitbucket API might have omitted e.g. deleted files in some configs).
    - full_diff: PR diff is primary (reviewed, stable); git diff appended as secondary
      detail block. If only one is present, use that alone.
    - diff_stat: PR stat when available (matches PR UI); git stat as fallback.
      When both present and different, both shown separated by a newline.
    - commit_log: PR commit messages preferred (structured); git log as fallback.
    - base_branch: PR base_branch authoritative; git fallback.
    """
    # ── changed_files: union, PR order first ──────────────────────────────────
    pr_files: List[str] = pr.changed_files or []
    git_files: List[str] = git.get("changed_files", []) or []
    seen = set(pr_files)
    extra = [f for f in git_files if f not in seen]
    changed_files = pr_files + extra

    # ── full_diff: PR primary, git secondary ──────────────────────────────────
    pr_diff = (pr.full_diff or "").strip()
    git_diff = (git.get("full_diff", "") or "").strip()
    if pr_diff and git_diff:
        full_diff = f"[PR DIFF]\n{pr_diff}\n\n[GIT DIFF — additional code-level detail]\n{git_diff}"
    else:
        full_diff = pr_diff or git_diff

    # ── diff_stat: prefer PR; show both when they differ ──────────────────────
    pr_stat = (pr.stat_summary or "").strip()
    git_stat = (git.get("stat", "") or "").strip()
    if pr_stat and git_stat and pr_stat != git_stat:
        diff_stat = f"{pr_stat}\n[git] {git_stat}"
    else:
        diff_stat = pr_stat or git_stat

    # ── commit_log: PR messages preferred ─────────────────────────────────────
    commit_log = (
        "\n".join(pr.commit_messages)
        if pr.commit_messages
        else (git.get("commit_log", "") or "")
    )

    return {
        "changed_files": changed_files,
        "full_diff": full_diff,
        "diff_stat": diff_stat,
        "commit_log": commit_log,
        "base_branch": pr.base_branch or git.get("base_branch", "master"),
    }


@dataclass
class ChangeContext:
    """Unified change-understanding object produced by DiffWorker."""

    # ── identity ───────────────────────────────────────────────────────────────
    source: ChangeSource = "git_diff"
    jira_id: str = ""
    service: str = ""
    confidence: float = 0.0
    fallback_reason: Optional[str] = None

    # ── PR metadata (populated when source is pr_analysis or hybrid) ──────────
    pr_url: Optional[str] = None
    pr_id: Optional[int] = None
    pr_title: str = ""
    pr_description: str = ""
    pr_state: str = ""
    pr_author: str = ""
    pr_merged_at: Optional[str] = None
    reviewer_comments: List[str] = field(default_factory=list)    # plain text
    unresolved_comment_count: int = 0
    reviewer_comments_resolved_unknown: bool = False     # True for Bitbucket Cloud

    # ── canonical change data (always present) ─────────────────────────────────
    changed_files: List[str] = field(default_factory=list)
    diff_stat: str = ""
    full_diff: str = ""
    commit_log: str = ""
    base_branch: str = "master"

    # ── LLM-generated summary (set by DiffWorker after building context) ───────
    summary: str = ""

    # ── factories ──────────────────────────────────────────────────────────────

    @classmethod
    def from_pr(
        cls,
        pr: PRData,
        result: "pr_sufficiency.ConfidenceResult",
        jira_id: str = "",
        service: str = "",
    ) -> "ChangeContext":
        """HIGH confidence: PR data only, git diff skipped."""
        return cls(
            source="pr_analysis",
            jira_id=jira_id,
            service=service,
            confidence=result.score,
            fallback_reason=result.fallback_reason,
            pr_url=pr.pr_url,
            pr_id=pr.pr_id,
            pr_title=pr.title,
            pr_description=pr.description,
            pr_state=pr.state,
            pr_author=pr.author,
            pr_merged_at=pr.merged_at,
            reviewer_comments=pr.comments,
            unresolved_comment_count=pr.unresolved_count,
            reviewer_comments_resolved_unknown=pr.reviewer_comments_resolved_unknown,
            changed_files=pr.changed_files,
            diff_stat=pr.stat_summary,
            full_diff=pr.full_diff,
            commit_log="\n".join(pr.commit_messages),
            base_branch=pr.base_branch or "master",
        )

    @classmethod
    def from_git(
        cls,
        git: dict,
        jira_id: str = "",
        service: str = "",
    ) -> "ChangeContext":
        """Pure git diff path — no PR data."""
        return cls(
            source="git_diff",
            jira_id=jira_id,
            service=service,
            confidence=1.0,  # git diff is always complete by definition
            changed_files=git.get("changed_files", []),
            diff_stat=git.get("stat", ""),
            full_diff=git.get("full_diff", ""),
            commit_log=git.get("commit_log", ""),
            base_branch=git.get("base_branch", "master"),
        )

    @classmethod
    def from_hybrid(
        cls,
        pr: PRData,
        git: dict,
        result: "pr_sufficiency.ConfidenceResult",
        jira_id: str = "",
        service: str = "",
    ) -> "ChangeContext":
        """HYBRID: PR metadata enriched with git diff as code-level detail."""
        merged = _merge_contexts(pr, git)
        return cls(
            source="hybrid",
            jira_id=jira_id,
            service=service,
            confidence=result.score,
            fallback_reason=result.fallback_reason,
            pr_url=pr.pr_url,
            pr_id=pr.pr_id,
            pr_title=pr.title,
            pr_description=pr.description,
            pr_state=pr.state,
            pr_author=pr.author,
            pr_merged_at=pr.merged_at,
            reviewer_comments=pr.comments,
            unresolved_comment_count=pr.unresolved_count,
            reviewer_comments_resolved_unknown=pr.reviewer_comments_resolved_unknown,
            **merged,
        )

    @classmethod
    def jira_only(cls, jira_id: str = "", service: str = "") -> "ChangeContext":
        """Repo was skipped — no code context at all."""
        return cls(
            source="jira_only",
            jira_id=jira_id,
            service=service,
            confidence=0.0,
            fallback_reason="repo skipped — no diff available",
        )

    # ── output ─────────────────────────────────────────────────────────────────

    def to_diff_payload(self) -> dict:
        """Backward-compatible dict matching DiffWorker's output contract.

        Keys stat, changed_files, commit_log, base_branch, summary, skipped are
        unchanged — all existing consumers continue working without modification.
        PR-first keys are additive; old consumers ignore unknown keys.
        full_diff is NOT included here — caller writes to disk and adds
        full_diff_path separately (same as git path).
        """
        return {
            # ── backward-compat keys (unchanged) ──────────────────────────────
            "stat": self.diff_stat,
            "changed_files": self.changed_files,
            "commit_log": self.commit_log[:2000],
            "base_branch": self.base_branch,
            "summary": self.summary,
            "skipped": self.source == "jira_only",
            # ── PR-first additive keys ─────────────────────────────────────────
            "source": self.source,
            "confidence": self.confidence,
            "fallback_reason": self.fallback_reason,
            "pr_url": self.pr_url,
            "pr_id": self.pr_id,
            "pr_title": self.pr_title,
            "pr_description": self.pr_description,
            "pr_state": self.pr_state,
            "pr_author": self.pr_author,
            "pr_merged_at": self.pr_merged_at,
            "reviewer_comments": self.reviewer_comments,
            "unresolved_comment_count": self.unresolved_comment_count,
            "reviewer_comments_resolved_unknown": self.reviewer_comments_resolved_unknown,
        }
