"""Centralized diff/PR summarization prompts (single slice-size policy)."""
from __future__ import annotations

from typing import List, Optional, Protocol

# Unified token-oriented char limits across runner, workers, CLI, PRAgent.
FRAMEWORK_CONTEXT_CHARS = 4000
DIFF_BODY_CHARS = 4000
PR_DESCRIPTION_CHARS = 2000
COMMIT_LOG_CHARS = 1500

_SUMMARY_INSTRUCTION = (
    "Summarize: what changed, which APIs/DB tables affected, regression risks."
)

_PR_SUMMARY_INSTRUCTION = (
    "Provide a concise diff summary covering:\n"
    "1. What changed (business logic perspective)\n"
    "2. Which APIs / endpoints / DB tables affected\n"
    "3. Risk areas and regression concerns\n"
    "4. Recommended QA focus areas\n"
)


class _DiffLike(Protocol):
    source: str
    pr_title: str
    pr_description: str
    pr_state: str
    pr_author: str
    changed_files: List[str]
    diff_stat: str
    full_diff: str
    commit_log: str


def _changed_files_block(changed_files: List[str]) -> str:
    return "\n".join(f"- {f}" for f in changed_files)


def build_diff_summary_prompt(
    ticket_id: str,
    *,
    framework_context: str,
    changed_files: List[str],
    diff_stat: str,
    full_diff: str,
    source: str = "git_diff",
    pr_title: str = "",
    pr_description: str = "",
    pr_state: str = "",
    pr_author: str = "",
    commit_log: str = "",
    extended: bool = False,
) -> str:
    """
    Build the LLM prompt for diff summarization.

    *extended* True → PRAgent-style four-part QA focus (used by ``pr summarize`` CLI).
    """
    ctx_slice = framework_context[:FRAMEWORK_CONTEXT_CHARS]
    files_text = _changed_files_block(changed_files)
    diff_slice = (full_diff or "")[:DIFF_BODY_CHARS]
    instruction = _PR_SUMMARY_INSTRUCTION if extended else _SUMMARY_INSTRUCTION

    if source in ("pr_analysis", "hybrid") and pr_title:
        return (
            f"You are a senior QA engineer reviewing a PR for ticket {ticket_id}.\n\n"
            f"### PR: {pr_title}\n"
            f"**State:** {pr_state} | **Author:** {pr_author}\n\n"
            f"**PR Description:**\n{(pr_description or '')[:PR_DESCRIPTION_CHARS]}\n\n"
            f"### Framework Context\n{ctx_slice}\n\n"
            f"### Changed Files\n{files_text}\n\n"
            f"### Diff Stat\n{diff_stat}\n\n"
            f"### Diff (truncated)\n{diff_slice}\n\n"
            f"{instruction}"
        )

    commit_block = ""
    if commit_log and extended:
        commit_block = f"### Commit Log\n{commit_log[:COMMIT_LOG_CHARS]}\n\n"

    return (
        f"You are a senior QA engineer reviewing a code diff for ticket {ticket_id}.\n\n"
        f"### Context\n{ctx_slice}\n\n"
        f"{commit_block}"
        f"### Changed Files\n{files_text}\n\n"
        f"### Diff Stat\n{diff_stat}\n\n"
        f"### Full Diff (truncated)\n{diff_slice}\n\n"
        f"{instruction}"
    )


def build_diff_summary_prompt_from_context(
    ticket_id: str,
    change_ctx: _DiffLike,
    framework_context: str,
    *,
    extended: bool = False,
) -> str:
    """Adapter for ChangeContext / git diff dict-shaped objects."""
    return build_diff_summary_prompt(
        ticket_id,
        framework_context=framework_context,
        changed_files=list(change_ctx.changed_files or []),
        diff_stat=change_ctx.diff_stat or "",
        full_diff=change_ctx.full_diff or "",
        source=getattr(change_ctx, "source", "git_diff") or "git_diff",
        pr_title=getattr(change_ctx, "pr_title", "") or "",
        pr_description=getattr(change_ctx, "pr_description", "") or "",
        pr_state=getattr(change_ctx, "pr_state", "") or "",
        pr_author=getattr(change_ctx, "pr_author", "") or "",
        commit_log=getattr(change_ctx, "commit_log", "") or "",
        extended=extended,
    )
