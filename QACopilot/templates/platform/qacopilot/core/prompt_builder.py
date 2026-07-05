"""Section-based prompt assembly for QACopilot agents.

Section ordering (domain knowledge before task context):
  Framework → Cookbook → Provider packs → Java API → Examples → Memory → Diff → [Output format] → Constraints

Cookbook and Java API sources are never truncated — truncating them causes
the LLM to hallucinate symbols that don't exist on the classpath.

Phase 2: build_retrieval_grounded_prompt() replaces whole-file dumps with
semantically retrieved chunks when retrieval is enabled.  Falls back to build()
when ES is unavailable or retrieval returns empty results.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Dict, List, Optional

from ..skills.provider_matcher import detect_providers
from ..skills.skill_loader import assemble_provider_context

from .context_loader import (
    load_framework_context,
    load_cookbook,
    load_java_api_sources,
    load_service_memory,
    mine_test_examples,
)
from .service_skill import get_skill, skill_exists
from .token_tracker import ContextCompositionTracker

if TYPE_CHECKING:
    from .jira_client import JiraIssue

logger = logging.getLogger(__name__)

_CHAR_PER_TOKEN = 4  # rough approximation: 1 token ≈ 4 chars

# Per-section token budgets. None = untruncated (must be complete).
_BUDGETS: Dict[str, Optional[int]] = {
    "framework":    2000,   # PROJECT_CONTEXT + CLAUDE.md + mdc + user config
    "cookbook":     None,   # never truncate — hallucinations follow truncation
    "provider":     1200,   # skills/providers/*.yaml assembled packs
    "java_api":     None,   # never truncate
    "examples":     1000,   # mined test method bodies
    "memory":        500,   # service memory
    "diff":         4000,   # ticket + full diff (full_diff gets the bulk)
    "constraints":  None,   # generation constraints + validation checklist
}

# Base generation constraints — shared across all services.
# Service-specific checklist is appended at prompt-build time from cookbook.md.
GENERATION_CONSTRAINTS = """\
## GENERATION CONSTRAINTS (must hold for the output to be valid)

- Use only symbols listed or shown in the PG Test Cookbook above. If the
  ticket text mentions helpers like `executePaymentFlow`, `validateResponse`,
  `User.getCreditCard()`, or service-repo DTOs (e.g. ms-pgp-model classes),
  DO NOT use them — replace with the cookbook-prescribed pattern.
- JSON shapes differ per API — use only the response shape shown in the cookbook
  for THIS service. Never assume one API's shape applies to another.
- `TxnStatus` always returns root-level fields (`STATUS`, `ORDERID`).
  Do NOT mix `TxnStatus` and service-specific API response shapes in the same assertion block.
- TestNG signatures: if a method takes `Constants.MerchantType merchant`,
  its suite XML MUST define a `@DataProvider` (or `<parameter>`); otherwise
  drop the parameter and use `Constants.MerchantType.PGOnly` inside the test.
- After generation, the corresponding Java MUST compile cleanly with
  `cd <pgp_automation> && mvn -q test-compile`.
"""


class PromptBuilder:
    """
    Builds the full LLM prompt from typed, independently-budgeted sections.

    Usage:
        builder = PromptBuilder(service="refund-service")
        prompt = builder.build(
            issue=issue,
            diff_context={"full_diff": ..., "diff_stat": ..., "changed_files": [...], ...},
            output_format=REQUIRED_OUTPUT_SPEC,          # agent-specific output instructions
            existing_coverage=_scan_existing_tests(svc), # optional file-path list
        )
    """

    def __init__(self, service: str) -> None:
        self.service = service
        self._exists = skill_exists(service)
        self._skill = get_skill(service)
        self.last_providers_matched: List[str] = []
        self._mine_diff: str = ""
        self._mine_changed: List[str] = []

    def build(
        self,
        issue: "JiraIssue",
        diff_context: Dict,
        output_format: str = "",
        existing_coverage: str = "",
    ) -> str:
        """
        Assemble the full prompt.

        *output_format* — agent-specific REQUIRED OUTPUT section (placed between
        diff and constraints so the LLM sees domain context before the task).
        *existing_coverage* — file-path list from _scan_existing_tests(); appended
        to the diff section so the LLM knows what is already automated.
        """
        self.last_providers_matched = detect_providers(
            service=self.service,
            issue_summary=issue.summary,
            issue_description=issue.description,
            diff_text=diff_context.get("full_diff", "") or "",
            labels=list(issue.labels),
            components=list(issue.components),
        )
        self._mine_diff = diff_context.get("full_diff", "") or ""
        self._mine_changed = list(diff_context.get("changed_files") or [])

        sections: List[str] = [
            self._framework_section(),
            self._cookbook_section(),
            self._provider_section(),
            self._java_api_section(),
            self._examples_section(),
            self._memory_section(),
            self._diff_section(issue, diff_context, existing_coverage),
            self._change_context_section(diff_context),
        ]
        if output_format.strip():
            sections.append(output_format.strip())
        sections.append(self._constraints_section())

        merged = "\n\n---\n\n".join(s for s in sections if s.strip())
        self._log_prompt_assembly(merged)
        return merged

    def build_retrieval_grounded_prompt(
        self,
        issue: "JiraIssue",
        diff_context: Dict,
        output_format: str = "",
        existing_coverage: str = "",
    ) -> str:
        """Phase 2 entry point: retrieval-first prompt assembly.

        Replaces cookbook, java_api, and examples sections with semantically
        retrieved chunks from Elasticsearch when retrieval is enabled.
        Falls back to the standard ``build()`` path when:
          - no retrieval feature is enabled
          - ES is unavailable or times out
          - retrieval returns empty results for all sections

        Signals a ``RETRIEVAL_GAP`` warning in the prompt when retrieval is
        enabled but returns fewer than 2 cookbook chunks (ES indexed but sparse).
        """
        try:
            from ..retrieval.config import RetrievalConfig
            from ..retrieval.context_assembler import RetrievalContextAssembler

            _any_enabled = (
                RetrievalConfig.is_enabled_for("cookbook")
                or RetrievalConfig.is_enabled_for("java_api")
                or RetrievalConfig.is_enabled_for("examples")
            )
        except Exception:
            return self.build(issue, diff_context, output_format, existing_coverage)

        if not _any_enabled:
            return self.build(issue, diff_context, output_format, existing_coverage)

        # Build query from issue + diff (first 500 chars of diff for semantics)
        query_parts = [issue.summary or "", (issue.description or "")[:300]]
        full_diff = diff_context.get("full_diff") or ""
        if full_diff:
            query_parts.append(full_diff[:300])
        query_text = " ".join(p for p in query_parts if p).strip()

        self.last_providers_matched = detect_providers(
            service=self.service,
            issue_summary=issue.summary,
            issue_description=issue.description,
            diff_text=full_diff,
            labels=list(issue.labels),
            components=list(issue.components),
        )
        self._mine_diff = full_diff
        self._mine_changed = list(diff_context.get("changed_files") or [])

        provider = self.last_providers_matched[0] if self.last_providers_matched else ""
        assembler = RetrievalContextAssembler(
            service=self.service,
            provider=provider,
            timeout_ms=RetrievalConfig.timeout_ms(),
        )
        ctx = assembler.assemble(query_text)

        if ctx.fallback_used or ctx.is_empty():
            logger.info("[prompt_builder] retrieval empty/fallback for %s — using file-based build()", self.service)
            return self.build(issue, diff_context, output_format, existing_coverage)

        # Build sections — retrieved where available, file-based otherwise
        retrieval_gap_note = ""
        if RetrievalConfig.is_enabled_for("cookbook") and len(ctx.cookbook_chunks) < 2:
            retrieval_gap_note = (
                "\n> **RETRIEVAL_GAP**: ES index sparse for this service. "
                "Supplement with general framework patterns.\n"
            )

        cookbook_section = ""
        if RetrievalConfig.is_enabled_for("cookbook") and ctx.cookbook_chunks:
            cookbook_section = assembler.format_cookbook_section(ctx)
            if retrieval_gap_note:
                cookbook_section += retrieval_gap_note
            # Always inject forbidden patterns alongside cookbook
            forbidden = assembler.format_forbidden_section(ctx)
            if forbidden:
                cookbook_section += f"\n\n{forbidden}"
        else:
            cookbook_section = self._cookbook_section()

        java_api_section = ""
        if RetrievalConfig.is_enabled_for("java_api") and ctx.java_api_chunks:
            java_api_section = assembler.format_java_api_section(ctx)
        elif not RetrievalConfig.is_enabled_for("java_api") or ctx.fallback_used:
            java_api_section = self._java_api_section()
        else:
            java_api_section = (
                "### JAVA API (retrieval)\n"
                "(no relevant indexed API chunks for this query — use cookbook + examples below)"
            )

        examples_section = ""
        if RetrievalConfig.is_enabled_for("examples") and ctx.example_chunks:
            examples_section = assembler.format_examples_section(ctx)
        elif not RetrievalConfig.is_enabled_for("examples") or ctx.fallback_used:
            examples_section = self._examples_section()
        else:
            examples_section = (
                "### EXAMPLES (retrieval)\n"
                "(no similar compile-verified examples retrieved for this query)"
            )

        provider_section = ""
        if ctx.provider_chunks:
            provider_section = assembler.format_provider_section(ctx)
        else:
            provider_section = self._provider_section()

        ContextCompositionTracker.record_section("cookbook", cookbook_section)
        ContextCompositionTracker.record_section("java_api", java_api_section)
        ContextCompositionTracker.record_section("examples", examples_section)
        ContextCompositionTracker.record_section("provider", provider_section)

        sections: List[str] = [
            self._framework_section(),
            cookbook_section,
            provider_section,
            java_api_section,
            examples_section,
            self._memory_section(),
            self._diff_section(issue, diff_context, existing_coverage),
            self._change_context_section(diff_context),
        ]
        if output_format.strip():
            sections.append(output_format.strip())
        sections.append(self._constraints_section())

        merged = "\n\n---\n\n".join(s for s in sections if s.strip())
        logger.info(
            "prompt_assembly[retrieval] service=%s providers=%s total_chars=%d "
            "cookbook_chunks=%d java_api_chunks=%d example_chunks=%d elapsed=%.0fms",
            self.service,
            self.last_providers_matched or "(none)",
            len(merged),
            len(ctx.cookbook_chunks),
            len(ctx.java_api_chunks),
            len(ctx.example_chunks),
            ctx.retrieval_ms,
        )
        return merged

    # ── section builders ───────────────────────────────────────────────────────

    def _framework_section(self) -> str:
        content = load_framework_context()
        result = self._apply_budget("framework", f"### FRAMEWORK CONTEXT\n{content}")
        ContextCompositionTracker.record_section("framework", result)
        return result

    def _cookbook_section(self) -> str:
        cookbook = load_cookbook(service=self.service)
        flows = self._skill.flows() if self._exists else ""
        parts: List[str] = []
        if cookbook:
            parts.append(f"### SERVICE COOKBOOK: {self.service}\n{cookbook}")
        else:
            parts.append(
                f"### SERVICE COOKBOOK: {self.service}\n"
                "(cookbook not found — rely on framework patterns only)"
            )
        if flows:
            parts.append(f"### SERVICE BUSINESS FLOWS: {self.service}\n{flows}")
        result = "\n\n".join(parts)
        ContextCompositionTracker.record_section("cookbook", result)
        return result

    def _provider_section(self) -> str:
        """Runtime provider packs from ``skills/providers/**`` (keyword + service gated)."""
        if not self.last_providers_matched:
            return ""
        body = assemble_provider_context(self.last_providers_matched)
        if not body.strip():
            return ""
        wrapped = (
            f"### RUNTIME PROVIDER PACKS ({', '.join(self.last_providers_matched)})\n"
            f"{body}"
        )
        result = self._apply_budget("provider", wrapped)
        ContextCompositionTracker.record_section("provider", result)
        return result

    def _java_api_section(self) -> str:
        sources = load_java_api_sources(service=self.service)
        if not sources or sources.startswith("("):
            return ""
        result = f"### JAVA FRAMEWORK API — ACTUAL SOURCE\nUse EXACT method names and constants shown here.\n{sources}"
        ContextCompositionTracker.record_section("java_api", result)
        return result

    def _examples_section(self) -> str:
        examples = mine_test_examples(
            service=self.service,
            diff_text=self._mine_diff,
            changed_files=self._mine_changed,
        )
        if not examples or examples.startswith("("):
            return ""
        result = self._apply_budget(
            "examples",
            f"### EXISTING TEST EXAMPLES — style and pattern reference ONLY\n"
            f"Match their structure, annotation style, and assertion patterns.\n"
            f"Do NOT copy verbatim — generate new tests for the diff below.\n{examples}",
        )
        ContextCompositionTracker.record_section("examples", result)
        return result

    def _memory_section(self) -> str:
        memory = load_service_memory(self.service)
        if not memory:
            return ""
        result = self._apply_budget("memory", f"### SERVICE MEMORY: {self.service}\n{memory}")
        ContextCompositionTracker.record_section("memory", result)
        return result

    def _diff_section(
        self,
        issue: "JiraIssue",
        diff_context: Dict,
        existing_coverage: str = "",
    ) -> str:
        changed_files_str = "\n".join(f"- {f}" for f in diff_context.get("changed_files", []))
        full_diff = diff_context.get("full_diff", "")

        # Full diff gets the bulk of the diff budget; reserve ~1500 chars for metadata
        diff_budget_chars = (_BUDGETS["diff"] or 4000) * _CHAR_PER_TOKEN
        diff_char_alloc = max(0, diff_budget_chars - 1500)
        if len(full_diff) > diff_char_alloc:
            original_len = len(full_diff)
            full_diff = full_diff[:diff_char_alloc] + "\n... (truncated to token budget)"
            logger.info(
                "[%s] diff truncated: %d → %d chars (budget=%d)",
                self.service, original_len, diff_char_alloc, diff_char_alloc,
            )

        ticket_block = (
            f"### JIRA TICKET\n"
            f"**Key:** {issue.key}\n"
            f"**Summary:** {issue.summary}\n"
            f"**Status:** {issue.status}\n"
            f"**Components:** {', '.join(issue.components)}\n"
            f"**Labels:** {', '.join(issue.labels)}\n"
            f"**Branch:** {issue.branch or 'unknown'}\n"
            f"**PR:** {issue.pr_url or 'not available'}\n"
            f"**Assignee:** {issue.assignee or 'unassigned'}\n\n"
            f"**Description:**\n{issue.description[:2000]}\n\n"
            f"**Comments:**\n{chr(10).join(issue.comments[:3])}"
        )

        commit_log = diff_context.get("commit_log", "") or ""
        commit_cap = 1500
        if len(commit_log) > commit_cap:
            commit_log = commit_log[:commit_cap] + "\n... (commit log truncated)"

        git_block = (
            f"### GIT CONTEXT\n"
            f"**Base Branch:** {diff_context.get('base_branch', 'master')}\n"
            f"**Commit Log:**\n{commit_log}\n\n"
            f"**Changed Files:**\n{changed_files_str}\n\n"
            f"**Diff Stat:**\n{diff_context.get('diff_stat', diff_context.get('stat', ''))}\n\n"
            f"**Full Diff:**\n{full_diff}"
        )

        parts = [ticket_block, git_block]
        if existing_coverage and not existing_coverage.startswith("("):
            parts.append(f"### EXISTING AUTOMATION COVERAGE\n{existing_coverage}")

        result = "\n\n".join(parts)
        ContextCompositionTracker.record_section("diff", result)
        return result

    def _change_context_section(self, diff_context: Dict) -> str:
        """New section: PR analysis context and reviewer insights.

        Only rendered when source is pr_analysis or hybrid (PR data was fetched
        and used).  Lives in the diff budget alongside changed files and stat.
        When present, it displaces raw patch lines — PR description is typically
        more token-efficient and semantically richer than raw diff hunks.
        """
        source = diff_context.get("source", "git_diff")
        if source not in ("pr_analysis", "hybrid"):
            return ""
        pr_url = diff_context.get("pr_url")
        if not pr_url:
            return ""

        confidence = diff_context.get("confidence", 0.0)
        lines = [
            f"### PR ANALYSIS CONTEXT",
            f"**Source:** {source} (confidence: {confidence:.0%})",
            f"**PR:** {pr_url}",
            f"**Title:** {diff_context.get('pr_title', '')}",
            f"**State:** {diff_context.get('pr_state', '')}",
            f"**Author:** {diff_context.get('pr_author', '')}",
        ]
        if diff_context.get("pr_merged_at"):
            lines.append(f"**Merged at:** {diff_context['pr_merged_at']}")

        pr_desc = diff_context.get("pr_description", "")
        if pr_desc:
            lines.append(f"\n**PR Description:**\n{pr_desc[:1200]}")

        reviewer_comments: List[str] = diff_context.get("reviewer_comments", [])
        unresolved: int = diff_context.get("unresolved_comment_count", 0)
        if reviewer_comments:
            lines.append(f"\n### REVIEWER INSIGHTS")
            for c in reviewer_comments[:5]:
                lines.append(f"  - {c[:300]}")
            if diff_context.get("reviewer_comments_resolved_unknown"):
                lines.append(
                    f"  (*) Bitbucket Cloud — resolved status unavailable; "
                    f"all {len(reviewer_comments)} comment(s) shown."
                )
            if unresolved:
                lines.append(
                    f"\n**⚠ {unresolved} unresolved reviewer comment(s)** — "
                    "may reference an earlier version; investigate before testing."
                )

        fallback = diff_context.get("fallback_reason")
        if fallback:
            lines.append(f"\n**Fallback reason:** {fallback}")

        content = "\n".join(lines)
        return self._apply_budget("diff", content)

    def _constraints_section(self) -> str:
        checklist = self._skill.validation_checklist() if self._exists else ""
        block = GENERATION_CONSTRAINTS
        if checklist:
            block += (
                f"\n## SERVICE VALIDATION CHECKLIST "
                f"(from {self.service} cookbook — enforce on every test case)\n"
                f"{checklist}\n"
            )
        return block

    # ── helpers ────────────────────────────────────────────────────────────────

    def _apply_budget(self, section: str, content: str) -> str:
        """Truncate *content* to the token budget for *section* if one is set."""
        budget = _BUDGETS.get(section)
        if budget is None:
            return content
        char_limit = budget * _CHAR_PER_TOKEN
        if len(content) > char_limit:
            return content[:char_limit] + f"\n... (truncated to ~{budget}-token budget)"
        return content

    def _log_prompt_assembly(self, merged: str) -> None:
        logger.info(
            "prompt_assembly service=%s providers=%s total_chars=%d",
            self.service,
            self.last_providers_matched or "(none)",
            len(merged),
        )
