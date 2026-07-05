"""
context-test-agent: Activates after Jira issue identified, repo checked out,
branch checked out, diff generated, and changed files identified.

Produces:
  1. What changed (technical + business)
  2. Business impact
  3. Existing likely coverage
  4. Missing automation scenarios
  5. New test cases for pgp_automation
  6. Regression scope
  7. Risk ranking
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import logging

from ..core.config import get_pgp_automation_java_test_root, get_monorepo_root
from ..core.jira_client import JiraClient, JiraIssue
from ..core.prompt_builder import PromptBuilder, GENERATION_CONSTRAINTS  # noqa: F401 — re-exported for compat
from ..core.test_parser import parse as parse_test_cases
from ..llm.phases import CONTEXT_TEST_PLAN
from ..llm.router import get_provider_for_phase
from ..utils.output_writer import write_context_test_report

logger = logging.getLogger(__name__)

# ── output format ──────────────────────────────────────────────────────────────
# Agent-specific REQUIRED OUTPUT instructions — injected between diff and constraints
# by PromptBuilder.build(output_format=...).

_OUTPUT_FORMAT = """\
## REQUIRED OUTPUT

Produce the following 7 sections. Be specific — no generic test cases.

### 1. WHAT CHANGED
Technical and business perspective. Reference specific changed files and methods.

### 2. BUSINESS IMPACT
Which payment flows, merchant integrations, or customer journeys are affected?
What is the blast radius if this change has a bug?

### 3. EXISTING LIKELY COVERAGE
Based on existing test files above, what is already automated?
Be specific about class names and what they cover.

### 4. MISSING AUTOMATION SCENARIOS
What critical scenarios are NOT covered by existing tests?
Reference specific changed files/APIs.

### 5. NEW TEST CASES FOR pgp_automation
CRITICAL FORMAT RULES — the scaffold tool parses this section automatically:
- Every test case MUST start with its own `**Class:**` line — do NOT define class once at the top
- Separate each test case block with `---`
- Use EXACTLY these field names (case-sensitive)

Each test case block must look like this:
- **Class:** `scripts.MerchantSettlementStatusTests`
- **Method:** `testSettlementStatus_SETTLED()`
- **Type:** API
- **Priority:** P0
- **Precondition:** (what setup is needed)
- **Steps:**
  1. step one
  2. step two
- **Assertion:** (exact field and value to assert)
- **API Under Test:** (comma-separated API class names the generated method will call, e.g. `GetPaymentStatus, TxnStatus`)
- **Data Dependency:** (localconfig property keys needed)
- **Allowed Symbols Used:** (comma-separated, e.g. `OrderFactory.PGOnly, CheckoutPage, CashierPageFactory, PaymentDTO, ResponsePage, TxnStatus, GetPaymentStatus, JsonPath, SoftAssertions, Reporter`)
- **Forbidden Symbols Avoided:** (comma-separated, must include any of `executePaymentFlow, validateResponse, User.getCreditCard, ms-pgp-model DTOs` if they appear in the ticket — list them here to confirm they were NOT used)

---

### 6. REGRESSION SCOPE
Which existing test suites must be re-run?
Which test classes are at highest risk of regression?

### 7. RISK RANKING
| Risk | Area | Severity | Reason |
|------|------|----------|--------|
| ... | ... | HIGH/MED/LOW | ... |
"""


# ── existing test scanner ──────────────────────────────────────────────────────

def _context_root_for_relative_paths() -> Path:
    mono = get_monorepo_root()
    if mono:
        return mono
    from ..core.config import get_pgp_automation_root
    return get_pgp_automation_root().parent


def _scan_existing_tests(service: str) -> str:
    """Scan pgp_automation for test classes referencing the service."""
    try:
        test_root = get_pgp_automation_java_test_root()
    except (FileNotFoundError, RuntimeError):
        return "pgp_automation root not configured — existing test scan skipped."
    if not test_root.exists():
        return "pgp_automation test directory not found."

    root = _context_root_for_relative_paths()
    service_key = service.lower().replace("-", "").replace("_", "")
    _SKIP_WORDS = {"service", "api", "proxy", "manager", "handler", "worker", "util"}
    service_parts = [
        p for p in service.lower().replace("_", "-").split("-")
        if len(p) >= 4 and p not in _SKIP_WORDS
    ]

    def _matches(java_file: Path) -> bool:
        name = java_file.stem.lower().replace("_", "")
        if service_key in name:
            return True
        if any(p in name for p in service_parts):
            return True
        content_snippet = java_file.read_text(errors="ignore").lower()[:500]
        return service_key in content_snippet or any(p in content_snippet for p in service_parts)

    matches = []
    for java_file in sorted(test_root.rglob("*.java")):
        if _matches(java_file):
            try:
                matches.append(str(java_file.relative_to(root)))
            except ValueError:
                matches.append(str(java_file))
    return "\n".join(matches[:50]) if matches else "No existing tests found for this service."


# ── Phase 3 coverage helpers ───────────────────────────────────────────────────

def _format_coverage_gaps(gaps) -> str:
    """Format CoverageNode gaps as a preamble block for the QA plan output format."""
    lines = [
        "## KNOWN COVERAGE GAPS (prioritise test cases for these — no automation exists yet)\n",
    ]
    for g in gaps:
        importance = g.business_importance.upper()
        tags = ", ".join(g.coverage_tags[:4]) if g.coverage_tags else ""
        entry = f"- [{importance}] {g.flow_name}: {g.scenario_name}"
        if tags:
            entry += f"  [{tags}]"
        lines.append(entry)
    lines.append("")
    return "\n".join(lines) + "\n"


def _format_duplicate_warning(dupes) -> str:
    """Format a duplicate-detection notice prepended to the output format."""
    lines = [
        "## POTENTIAL DUPLICATE WARNING — the following scenarios may already be covered:\n",
    ]
    for d in dupes:
        lines.append(
            f"- {d.flow_name}: {d.scenario_name} "
            f"(class: {d.test_class}, method: {d.test_method})"
        )
    lines.append(
        "\nVerify these are NOT already implemented before adding them to section 5.\n"
    )
    return "\n".join(lines) + "\n"


# ── agent ──────────────────────────────────────────────────────────────────────

class ContextTestAgent:
    """
    Full QA intelligence agent. Only activates after:
      - Jira issue identified
      - Repo checked out
      - Branch checked out
      - Diff generated
      - Changed files identified
    """

    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    def analyze(
        self,
        issue: JiraIssue,
        service: str,
        diff_stat: str,
        full_diff: str,
        changed_files: List[str],
        commit_log: str,
        base_branch: str = "master",
        # ChangeContext additive fields — ignored by callers that don't supply them
        source: str = "git_diff",
        confidence: float = 0.0,
        pr_url: Optional[str] = None,
        pr_title: str = "",
        pr_description: str = "",
        pr_state: str = "",
        pr_author: str = "",
        pr_merged_at: Optional[str] = None,
        reviewer_comments: Optional[List[str]] = None,
        unresolved_comment_count: int = 0,
        fallback_reason: Optional[str] = None,
    ) -> Tuple[Path, Dict[str, object]]:
        # Sonnet tier via provider chain (Opus reserved for opus_only phases in llm-routing.yaml)
        llm = get_provider_for_phase(CONTEXT_TEST_PLAN, llm_override=self.llm_override)

        builder = PromptBuilder(service=service)
        diff_context = {
            "diff_stat": diff_stat,
            "full_diff": full_diff,
            "changed_files": changed_files,
            "commit_log": commit_log,
            "base_branch": base_branch,
            # PR-first fields passed through to PromptBuilder._change_context_section()
            "source": source,
            "confidence": confidence,
            "pr_url": pr_url,
            "pr_title": pr_title,
            "pr_description": pr_description,
            "pr_state": pr_state,
            "pr_author": pr_author,
            "pr_merged_at": pr_merged_at,
            "reviewer_comments": reviewer_comments or [],
            "unresolved_comment_count": unresolved_comment_count,
            "fallback_reason": fallback_reason,
        }
        existing_coverage = _scan_existing_tests(service)

        # Phase 3: inject known coverage gaps + duplicate warning into output_format.
        effective_output_format = _OUTPUT_FORMAT
        try:
            from ..retrieval.config import RetrievalConfig as _RC3
            from ..retrieval.coverage_graph import get_manager as _cov_mgr
            if _RC3.is_enabled_for("coverage"):
                provider = builder.last_providers_matched[0] if builder.last_providers_matched else ""
                _gaps = _cov_mgr().get_coverage_gaps(service, provider=provider, limit=10, timeout_ms=400)
                if _gaps:
                    effective_output_format = _format_coverage_gaps(_gaps) + _OUTPUT_FORMAT
                # Duplicate detection — warn if issue summary matches covered scenarios
                _dupes = _cov_mgr().detect_duplicates(
                    f"{issue.summary} {(issue.description or '')[:200]}",
                    service=service, timeout_ms=400,
                )
                if _dupes:
                    dup_note = _format_duplicate_warning(_dupes)
                    effective_output_format = dup_note + effective_output_format
        except Exception:
            pass  # coverage features always degrade gracefully

        # Phase 2: use retrieval-grounded prompt when retrieval is enabled.
        # Falls back to file-based build() transparently on any failure.
        try:
            from ..retrieval.config import RetrievalConfig
            if RetrievalConfig.is_enabled():
                prompt = builder.build_retrieval_grounded_prompt(
                    issue=issue,
                    diff_context=diff_context,
                    output_format=effective_output_format,
                    existing_coverage=existing_coverage,
                )
            else:
                raise ValueError("retrieval disabled")
        except Exception:
            prompt = builder.build(
                issue=issue,
                diff_context=diff_context,
                output_format=effective_output_format,
                existing_coverage=existing_coverage,
            )

        resp = llm.complete(prompt, system=self._system_prompt(), max_tokens=16384)

        if not resp.text or len(resp.text.strip()) < 200:
            raise RuntimeError(
                f"LLM returned an empty or near-empty response for {issue.key} "
                f"(provider={resp.provider}, model={resp.model}, "
                f"len={len(resp.text.strip())}). "
                "Possible causes: safety filter block, null response, or API error."
            )

        out_path = write_context_test_report(issue.key, resp.text)
        meta: Dict[str, object] = {
            "skill_context": {
                "service": service,
                "providers_matched": list(builder.last_providers_matched),
            }
        }
        return out_path, meta

    def _system_prompt(self) -> str:
        return (
            "You are the context-test-agent for Paytm Payment Gateway QA automation.\n"
            "You specialize in analyzing code changes and generating highly specific, "
            "context-aware test cases for the pgp_automation TestNG framework.\n"
            "Never generate generic test cases. Every test case must trace directly to "
            "a changed file, API endpoint, business rule, or database table found in the diff.\n"
            "Always honor the PG Test Cookbook constraints provided in the prompt; if a "
            "test would require a symbol not in the cookbook's allowed list, replace it "
            "with the cookbook-prescribed pattern.\n"
            "Format all test cases with: TestNG class name suggestion, method name, "
            "type (API/UI/DB/E2E), priority (P0/P1/P2), and the exact assertion to verify."
        )


def _clean_assertion(raw: str) -> str:
    """Convert raw Java assertion code into a readable one-liner for Jira comments.

    e.g. Assertions.assertThat(logs).contains("QC=Y") → logs contains "QC=Y"
    """
    if not raw:
        return ""
    # Strip **bold** markdown markers
    raw = raw.replace("**", "").strip()

    _VERB_MAP = {
        "contains":       "contains",
        "doesnotcontain": "does not contain",
        "isequalto":      "=",
        "isnotequalto":   "≠",
        "startswith":     "starts with",
        "endswith":       "ends with",
        "istrue":         "is true",
        "isfalse":        "is false",
        "isnotnull":      "is not null",
        "isnull":         "is null",
        "hassize":        "has size",
        "isgreaterthan":  ">",
        "islessthan":     "<",
    }

    parts = []
    for m in re.finditer(
        r"assertThat\(([^)]+)\)\s*\.\s*"
        r"(contains|doesNotContain|isEqualTo|isNotEqualTo|startsWith|endsWith"
        r"|isTrue|isFalse|isNotNull|isNull|hasSize|isGreaterThan|isLessThan)"
        r"\s*\(([^)]*)\)?",
        raw,
        re.IGNORECASE,
    ):
        subj = m.group(1).strip()
        verb = m.group(2).strip()
        val  = m.group(3).strip().strip('"').strip("'")
        readable_verb = _VERB_MAP.get(verb.lower(), verb)
        if val:
            parts.append(f'{subj} {readable_verb} "{val}"')
        else:
            parts.append(f'{subj} {readable_verb}')

    if parts:
        # Group by same subject for compactness: "logs contains X; logs contains Y"
        # (keep as-is — readable enough)
        return "; ".join(parts)

    # Fallback: strip Java boilerplate, limit length
    cleaned = re.sub(r"Assertions\.", "", raw).strip(" ;")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return (cleaned[:200] + "…") if len(cleaned) > 200 else cleaned


_TRIVIAL_STEPS = {"run", "build", "execute", "deploy", "test", "verify", "check"}


def _meaningful_steps(steps: List[str]) -> List[str]:
    """Filter out empty or useless single-word steps like 'Run', 'Build'."""
    result = []
    for s in steps:
        s_clean = re.sub(r"\*\*|`", "", s).strip()
        if s_clean and len(s_clean) > 5 and s_clean.lower() not in _TRIVIAL_STEPS:
            # Strip leading bold/backtick formatting from step text
            result.append(s_clean)
    return result


def _post_test_cases_to_jira(ticket_id: str, report_path: Path) -> None:
    """Parse generated test cases and post them as a plain-English Jira comment.

    Non-fatal — logs a warning if Jira is unreachable or credentials are missing.
    """
    try:
        cases = parse_test_cases(report_path)
        if not cases:
            logger.info("No test cases parsed from report — skipping Jira comment for %s", ticket_id)
            return

        lines = [
            f"[QACopilot] {len(cases)} test case(s) generated for {ticket_id}\n",
        ]

        for i, tc in enumerate(cases, 1):
            priority_label = {"P0": "Critical", "P1": "High", "P2": "Medium"}.get(tc.priority, tc.priority)

            # Compact header: index + method name
            block = [f"{i}. {tc.method_name}"]
            # Meta line: type, priority, short class name (not full FQN)
            block.append(f"   [{tc.test_type} | {priority_label}]  {tc.class_name}")

            # APIs involved (most useful for reviewer)
            if tc.api_under_test:
                block.append(f"   APIs: {tc.api_under_test}")

            # Human-readable assertion (replaces raw Java code)
            assertion_text = _clean_assertion(tc.assertion)
            if assertion_text:
                block.append(f"   Verifies: {assertion_text}")

            # Steps — only if meaningful content exists (skip "Run", "Build" etc.)
            good_steps = _meaningful_steps(tc.steps)
            if good_steps:
                steps_preview = " → ".join(good_steps[:4])
                if len(good_steps) > 4:
                    steps_preview += f" (+ {len(good_steps) - 4} more)"
                block.append(f"   Steps: {steps_preview}")

            lines.append("\n".join(block) + "\n")

        # Report: just the filename — no absolute path
        lines.append(f"\nReport: {report_path.name}")
        lines.append("These cases will be scaffolded automatically when scaffold runs with --write.")

        body = "\n".join(lines)
        client = JiraClient()
        client.post_comment(ticket_id, body)
        logger.info("Posted %d test case(s) to Jira %s", len(cases), ticket_id)

    except Exception as e:
        logger.warning("Failed to post test cases to Jira %s: %s", ticket_id, e)
