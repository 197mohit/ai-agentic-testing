"""Centralized diff/PR summarization prompts (single slice-size policy)."""
from __future__ import annotations

import re
from typing import List, Optional, Protocol

# Unified token-oriented char limits across runner, workers, CLI, PRAgent.
# Note: FRAMEWORK_CONTEXT_CHARS removed — mdc is Java test-writing conventions,
# not useful for diff summarization. Budget re-allocated to full_diff.
DIFF_BODY_CHARS = 6000          # applied to COMPACTED diff (context lines stripped)
PR_DESCRIPTION_CHARS = 1500
COMMIT_LOG_CHARS = 1500         # extended/CLI path
COMMIT_LOG_SHORT_CHARS = 600    # worker path (git_diff only — developer intent)
REVIEWER_COMMENTS_CHARS = 800   # PR reviewer notes — high signal for test planning

_SUMMARY_INSTRUCTION = (
    "Provide a structured summary for E2E test planning:\n"
    "1. What changed — business logic, API contracts, request/response fields, DB schemas\n"
    "2. Affected payment flows and test entry points (API names, payment modes affected)\n"
    "3. New E2E test scenarios needed (happy path, edge cases, failure/error conditions)\n"
    "4. Existing tests at risk of regression — which flows or classes may break\n"
    "5. QA priority — list highest-risk scenarios first"
)

_PR_SUMMARY_INSTRUCTION = (
    "Provide a structured E2E test planning summary:\n"
    "1. What changed — business logic, API contracts, request/response fields, DB schemas\n"
    "2. Affected payment flows and test entry points (API names, payment modes, cashier interactions)\n"
    "3. New E2E scenarios required (happy path, edge cases, failure/refund conditions)\n"
    "4. Existing tests at risk — which test classes or payment flows may break\n"
    "5. QA priority — highest-risk scenarios first\n"
    "6. Recommended test data (merchants, payment modes, amounts to cover)"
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
    reviewer_comments: List[str]


def _categorize_files_block(changed_files: List[str]) -> str:
    """Categorize changed files into production / test / config tiers.

    Separating production Java from test scaffolding and build files signals to the
    LLM what actually changed in the business logic vs what is test infrastructure.
    Falls back to a flat list if no Java files are present (e.g. pure config change).
    """
    if not changed_files:
        return "(no changed files)"

    production: List[str] = []
    tests: List[str] = []
    config: List[str] = []

    for f in changed_files:
        path_lower = f.lower()
        if f.endswith(".java"):
            if "src/test" in path_lower or "/scripts/" in path_lower or "test/" in path_lower:
                tests.append(f)
            else:
                production.append(f)
        else:
            config.append(f)

    if not production and not tests:
        # pure config/build change — flat list is fine
        return "\n".join(f"- {f}" for f in changed_files)

    parts: List[str] = []
    if production:
        lines = "\n".join(f"  - {f}" for f in production)
        parts.append(f"Production Java ({len(production)} {'file' if len(production) == 1 else 'files'}):\n{lines}")
    if tests:
        lines = "\n".join(f"  - {f}" for f in tests)
        parts.append(f"Test Java ({len(tests)} {'file' if len(tests) == 1 else 'files'}):\n{lines}")
    if config:
        lines = "\n".join(f"  - {f}" for f in config)
        parts.append(f"Config/Build ({len(config)} {'file' if len(config) == 1 else 'files'}):\n{lines}")

    return "\n".join(parts)


def _compact_diff(diff: str) -> str:
    """Strip context lines from a unified diff, keeping only signal lines.

    Keeps: file headers (diff/---/+++/index), hunk headers (@@),
           addition lines (+), deletion lines (-), blank separators.
    Drops: context lines (lines starting with a single space ' ').

    Context lines are ~50-70% of a typical Java diff by character count but carry
    zero incremental signal — the LLM can infer surrounding code from signatures.
    Stripping them lets 2.5-5x more changed files fit inside DIFF_BODY_CHARS.

    Example: 20-file diff at 6000 chars
      Raw    → 5 files visible (5/20)
      Compact → all 20 files visible (72% size reduction)
    """
    return "\n".join(
        line for line in diff.splitlines()
        if not line or line[0] != " "
    )


# Priority score for a diff file path — lower = higher priority = gets budget first.
# API and DTO classes carry the most signal for e2e test planning.
def _file_priority(path: str) -> int:
    p = path.lower()
    if "/api/" in p or "api.java" in p:
        return 0   # API classes — entry points for e2e tests
    if "/dto/" in p or "dto.java" in p or "request" in p or "response" in p:
        return 1   # DTOs — request/response fields
    if "/service/" in p or "/handler/" in p or "/processor/" in p:
        return 2   # Business logic
    if "/util/" in p or "/helper/" in p or "/config/" in p:
        return 3   # Supporting code
    if "/test/" in p or "/scripts/" in p or p.endswith("test.java"):
        return 5   # Test scaffolding — lower priority
    if p.endswith(".xml") or p.endswith(".yaml") or p.endswith(".properties") or p.endswith("pom.xml"):
        return 6   # Build/config — lowest priority
    return 4       # Everything else


def _smart_diff_slice(diff: str, budget: int) -> str:
    """Budget-aware, priority-ordered diff slicing.

    Two problems with compact_diff[:budget]:
      1. First-file bias: file 1 with 200 changed lines eats the whole budget;
         files 2-15 are invisible even if they have critical API changes.
      2. Arbitrary ordering: git diff output order is alphabetical / inode order,
         not relevance order. Config files can appear before API files.

    This function:
      1. Splits the diff into per-file sections on 'diff --git' boundaries.
      2. Compacts each section (strips context lines).
      3. Sorts sections by relevance: API > DTO > Service > Util > Test > Config.
      4. Allocates budget equally across sections; small sections donate their
         leftover to a pool that's redistributed to larger sections.
      5. Applies a minimum of 200 chars per file — enough to see key signatures.

    Result: every changed file appears, high-priority files get proportionally
    more budget if leftover exists, and the final output fits within budget.
    """
    if not diff:
        return ""

    # 1. Split on 'diff --git' file boundaries and compact each section
    raw_sections = re.split(r"(?=^diff --git )", diff, flags=re.MULTILINE)
    sections: List[str] = [_compact_diff(s) for s in raw_sections if s.strip()]

    if not sections:
        return ""
    if len(sections) == 1:
        return sections[0][:budget]

    # 2. Extract path from each section header for priority sorting
    def _path(sec: str) -> str:
        m = re.match(r"diff --git a/(.+?) b/", sec)
        return m.group(1) if m else ""

    # 3. Sort by priority (stable: ties keep original order)
    sections.sort(key=lambda s: _file_priority(_path(s)))

    n = len(sections)
    per_file = max(200, budget // n)

    # 4. First pass: small sections take their full content, bank leftover
    allocated: List[str] = []
    leftover = 0
    pending: List[str] = []

    for sec in sections:
        if len(sec) <= per_file:
            allocated.append(sec)
            leftover += per_file - len(sec)
        else:
            pending.append(sec)

    # 5. Redistribute leftover to pending sections equally
    if pending:
        extra = leftover // len(pending)
        cap = per_file + extra
        for sec in pending:
            allocated.append(sec[:cap])

    result = "\n".join(allocated)
    return result[:budget]  # final safety cap


def build_diff_summary_prompt(
    ticket_id: str,
    *,
    changed_files: List[str],
    diff_stat: str,
    full_diff: str,
    source: str = "git_diff",
    pr_title: str = "",
    pr_description: str = "",
    commit_log: str = "",
    reviewer_comments: Optional[List[str]] = None,
    extended: bool = False,
) -> str:
    """
    Build the LLM prompt for diff summarization focused on E2E test planning.

    Context lines are stripped from full_diff before applying DIFF_BODY_CHARS cap —
    this lets 2.5-5x more changed files fit within the same budget.

    *extended* True → six-part QA focus including test data recommendations (used by ``pr summarize`` CLI).

    Note: framework_context (mdc) intentionally excluded — it contains Java test-writing
    conventions irrelevant to diff analysis. The saved budget goes to a larger diff slice.

    Note: pr_author and pr_state intentionally excluded — author name and OPEN/MERGED
    state carry no QA signal for test planning.
    """
    files_text = _categorize_files_block(changed_files)
    diff_slice = _smart_diff_slice(full_diff or "", DIFF_BODY_CHARS)
    instruction = _PR_SUMMARY_INSTRUCTION if extended else _SUMMARY_INSTRUCTION

    if source in ("pr_analysis", "hybrid") and pr_title:
        # PR path: has pr_description (developer intent) + optional reviewer comments
        reviewer_block = ""
        if reviewer_comments:
            comments_text = "\n".join(
                f"- {c}" for c in reviewer_comments[:6]
            )[:REVIEWER_COMMENTS_CHARS]
            reviewer_block = f"### Reviewer Comments\n{comments_text}\n\n"

        commit_block = ""
        if commit_log and extended:
            commit_block = f"### Commit Log\n{commit_log[:COMMIT_LOG_CHARS]}\n\n"

        return (
            f"You are a senior QA engineer planning E2E test cases for ticket {ticket_id}.\n\n"
            f"### PR: {pr_title}\n\n"
            f"**PR Description:**\n{(pr_description or '')[:PR_DESCRIPTION_CHARS]}\n\n"
            f"{reviewer_block}"
            f"{commit_block}"
            f"### Changed Files\n{files_text}\n\n"
            f"### Diff Stat\n{diff_stat}\n\n"
            f"### Diff\n{diff_slice}\n\n"
            f"{instruction}"
        )

    # git_diff path: no PR description; use commit_log for developer intent
    commit_block = ""
    if commit_log:
        cap = COMMIT_LOG_CHARS if extended else COMMIT_LOG_SHORT_CHARS
        commit_block = f"### Recent Commits\n{commit_log[:cap]}\n\n"

    return (
        f"You are a senior QA engineer planning E2E test cases for ticket {ticket_id}.\n\n"
        f"{commit_block}"
        f"### Changed Files\n{files_text}\n\n"
        f"### Diff Stat\n{diff_stat}\n\n"
        f"### Full Diff\n{diff_slice}\n\n"
        f"{instruction}"
    )


def build_diff_summary_prompt_from_context(
    ticket_id: str,
    change_ctx: _DiffLike,
    *,
    extended: bool = False,
) -> str:
    """Adapter for ChangeContext / git diff dict-shaped objects."""
    return build_diff_summary_prompt(
        ticket_id,
        changed_files=list(change_ctx.changed_files or []),
        diff_stat=change_ctx.diff_stat or "",
        full_diff=change_ctx.full_diff or "",
        source=getattr(change_ctx, "source", "git_diff") or "git_diff",
        pr_title=getattr(change_ctx, "pr_title", "") or "",
        pr_description=getattr(change_ctx, "pr_description", "") or "",
        commit_log=getattr(change_ctx, "commit_log", "") or "",
        reviewer_comments=getattr(change_ctx, "reviewer_comments", None) or [],
        extended=extended,
    )
