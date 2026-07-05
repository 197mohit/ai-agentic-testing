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

import functools
import logging
from typing import TYPE_CHECKING, Dict, List, Optional

from ..skills.provider_matcher import detect_providers
from ..skills.skill_loader import assemble_provider_context

import re

from .context_loader import (
    load_framework_context,
    load_cookbook,
    load_cookbook_filtered,
    load_java_api_sources,
    load_service_memory,
    load_changed_service_files,
    load_business_invariants,
    reorder_memory_sections,
    mine_test_examples,
)
from .diff_summary_prompt import _smart_diff_slice, _categorize_files_block
from .service_skill import get_skill, skill_exists
from .token_tracker import ContextCompositionTracker

if TYPE_CHECKING:
    from .jira_client import JiraIssue

logger = logging.getLogger(__name__)

_CHAR_PER_TOKEN = 4  # rough approximation: 1 token ≈ 4 chars

# Per-section token budgets. None = untruncated (must be complete).
_BUDGETS: Dict[str, Optional[int]] = {
    "framework":    4000,   # F2: raised 2000→4000 — mdc was 6712 tok, 70% was dropped at 2000
    "cookbook":     None,   # never truncate — hallucinations follow truncation
    "provider":     1200,   # skills/providers/*.yaml assembled packs
    "java_api":     None,   # never truncate when retrieval-grounded (chunks are already sized)
    "service_context": 1500, # changed actual-service files (signatures only — new fields/endpoints)
    "examples":     1500,   # mined test method bodies (compressed — blank/logger/comments stripped)
    "memory":       1500,   # service memory (Known Good + Known Bad Patterns must both fit)
    "invariants":   None,   # F3: never truncate — P0/P1 rules must be complete; YAML is compact
    "diff":              10000,  # ticket + full diff — raised 4000→10000 (framework/java_api/examples removed from QA plan)
    "constraints":       None,   # generation constraints + validation checklist
    "golden_patterns":   800,    # GAP 1: top 2 behavioral YAMLs matched by domain
    "merchant_type_guide": 900,  # Phase A/D: 25-row fallback needs ~847 tok; 900 gives headroom
    "payment_mode":      600,    # GAP 2: P0 assertion obligations per payment mode
    "provider_kil":      400,    # KIL Phase 6: knowledge/providers/ quirks + mandatory assertions
    "cookbook_merchant_types": 300,  # Phase B: distinct MerchantType enums extracted from service cookbook
}

# OPT-JA-1: cap for java_api when retrieval FALLS BACK to file-based loading (ES OFF path).
# F1: this cap was defined but never applied in _java_api_section() — now it is.
# Retrieval-grounded chunks are already sized; cap only fires on the fallback path.
# 8000 tok = 32000 chars — enough for ~6-8 minimal-tier API files with signatures only.
# insta minimal tier without cap = 38170 tok (all 22 files) — 30K wasted tokens.
_JAVA_API_FALLBACK_TOKEN_CAP = 8000

# ── Gap 3: Jira comment QA-signal scoring ─────────────────────────────────────
# Comments are scored by presence of QA-signal keywords.
# Top N by score are included instead of always taking [:2] by position.
# If no comment scores > 0, falls back to the single first comment.
_QA_COMMENT_KEYWORDS = frozenset({
    "test", "assert", "edge", "case", "acceptance", "scenario",
    "failure", "fail", "verify", "must", "should", "regression",
    "validation", "error", "timeout", "negative", "expected",
    "steps", "reproduce", "behavior", "behaviour", "criteria",
    "ac:", "acceptance criteria", "definition of done", "dod",
})
_QA_COMMENT_MAX = 3      # top N comments to include
_QA_COMMENT_CAP = 400    # chars per comment (up from 300 — scored comments are worth more)

# ── GAP 1: domain keyword map for behavioral YAML matching ────────────────────
_DOMAIN_KEYWORD_MAP: Dict[str, List[str]] = {
    "UPI":              ["upi", "intent", "collect", "vpa", "npci", "psp", "instaproxy", "upi push"],
    "EMI":              ["emi", "bajaj", "subvention", "cardless", "fnnondb", "installment"],
    "Refund":           ["refund", "reversal", "syncrefund", "partial refund"],
    "Promo/Deals":      ["promo", "cashback", "coupon", "deals", "offer", "discount", "promocode"],
    "Subscription":     ["subscription", "mandate", "sip", "recurring", "auto-debit"],
    "CheckoutJS/UI":    ["checkoutjs", "checkout js", "native", "webview", "theia", "ui"],
    "MerchantStatus":   ["merchant status", "merchantstatus", "risk", "onboard"],
    "SavedCard":        ["saved card", "savedcard", "coft", "tokeniz", "stored card", "issuer token"],
    "Smoke":            ["smoke", "sanity", "p0", "critical"],
    "General/PG2":      ["pg2", "pgonly", "pgp", "payment gateway"],
    "Notification":     ["notification", "sms", "alert", "webhook"],
    "General/Misc":     ["updatetransaction", "update txn", "txn amount", "updatetxn", "amount adjustment", "update transaction"],
    "callback_semantics": ["callback", "bank response", "instaproxy", "ppsl", "bankresponse", "bank callback", "webhook response"],
}

# ── GAP 2: payment mode auto-discovery ───────────────────────────────────────
# Keywords are now in each business YAML's _meta.match_keywords field.
# No hardcoded map — _payment_mode_section() reads match_keywords from each YAML directly.
# To add a new payment mode: create the YAML with _meta.match_keywords — zero code change.

# ── GAP 5: filter diff to production Java files only ─────────────────────────
_TEST_FILE_PATTERNS = ("/test/", "Test.java", "Tests.java", "IT.java")


def _strip_test_java_hunks(diff_text: str) -> str:
    """GAP 9: Remove diff hunks for test Java files from the full diff.

    The categorized file list already shows LLM which test files changed.
    Their diff content adds no QA planning value and wastes diff budget.
    Production Java, config, and XML hunks are kept intact.
    """
    if not diff_text:
        return diff_text
    parts = re.split(r"(?=^diff --git )", diff_text, flags=re.MULTILINE)
    kept: List[str] = []
    for part in parts:
        if any(p in part for p in _TEST_FILE_PATTERNS):
            continue
        kept.append(part)
    return "\n".join(kept)


def _prod_java_diff_corpus(diff_text: str, changed_files: List[str]) -> str:
    """Return diff content scoped to production Java files only.

    Strips test Java files, config, and XML from the provider-detection corpus.
    Reduces false-positive provider matches caused by test file names or
    config that mentions unrelated banks.
    """
    if not diff_text or not changed_files:
        return diff_text or ""

    prod_files = {
        f for f in changed_files
        if f.endswith(".java") and not any(p in f for p in _TEST_FILE_PATTERNS)
    }
    if not prod_files:
        return ""

    # Split diff by file boundary ("diff --git"), keep only prod Java hunks
    parts = re.split(r"(?=^diff --git )", diff_text, flags=re.MULTILINE)
    kept: List[str] = []
    for part in parts:
        if any(f in part for f in prod_files):
            kept.append(part)
    return "\n".join(kept)


def _score_comment(text: str) -> int:
    """Return QA-signal score for a Jira comment. Higher = more relevant."""
    lower = text.lower()
    return sum(1 for kw in _QA_COMMENT_KEYWORDS if kw in lower)


# S4: Memory section ordering is now in context_loader.reorder_memory_sections()
# (shared by both QA plan phase and scaffold phase).

# Phase B: extract MerchantType enum names from cookbook text.
# Matches both `Constants.MerchantType.X` and bare `MerchantType.X` forms.
_MERCHANT_TYPE_ENUM_RE = re.compile(r'(?:Constants\.)?MerchantType\.([A-Za-z_][A-Za-z_0-9]+)')
# Method names that appear after MerchantType. — not actual enum values.
_MERCHANT_TYPE_NON_ENUM = frozenset({
    "valueOf", "getByMid", "values", "ordinal", "name",
    "getId", "getMid", "getProperty", "getPreferences", "getExtendInfo", "getVpa",
})


@functools.lru_cache(maxsize=1)
def _valid_merchant_type_enum_names() -> frozenset:
    """Parse MerchantType enum member names from pgp_automation Constants.java."""
    from .config import get_pgp_automation_root

    path = get_pgp_automation_root() / "src/main/java/com/paytm/appconstants/Constants.java"
    if not path.is_file():
        return frozenset()
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return frozenset()
    match = re.search(r"enum\s+MerchantType\s*\{([^}]+)\}", text, re.DOTALL)
    if not match:
        return frozenset()
    return frozenset(re.findall(r"\b([A-Za-z_][A-Za-z_0-9]*)\s*,", match.group(1)))

# Phase A: provider-family → allowed payment_family set for guide scenario filtering.
# When detect_providers() returns a known provider, scenarios whose payment_family is
# NOT in the allowed set are excluded — e.g. cc provider excludes upi/wallet/subscription rows.
# Only 3 provider IDs exist (cc, icici_nb, hdfc_nb). Unmapped providers → no family filter.
# Scenarios with no payment_family field are always included (generic fallback rows).
_PROVIDER_ID_TO_PAYMENT_FAMILIES: Dict[str, frozenset] = {
    "cc":       frozenset({"card", "native"}),        # card/EMI/PCF/COFT flows
    "icici_nb": frozenset({"card", "native"}),        # NB maps to card-side flows
    "hdfc_nb":  frozenset({"card", "native"}),        # same
}

# P1: Known Good compaction — pin enum/order-factory bullets before the 1200-char cap.
_KNOWN_GOOD_PIN_MARKERS = ("MerchantType", "OrderFactory.")
_KNOWN_GOOD_BULLET_MAX_CHARS = 200
_KNOWN_GOOD_BLOCK_MAX_CHARS = 1200


def _order_known_good_lines(lines: List[str]) -> List[str]:
    """Pin MerchantType / OrderFactory bullets first so compaction never drops them."""
    pinned: List[str] = []
    bullets: List[str] = []
    other: List[str] = []
    for line in lines:
        if line.startswith("- ") and any(m in line for m in _KNOWN_GOOD_PIN_MARKERS):
            pinned.append(line)
        elif line.startswith("- "):
            bullets.append(line)
        else:
            other.append(line)
    return pinned + bullets + other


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
  `cd <pgp_automation> && mvn -q clean install -DskipTests`.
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
        # Gap 4: keyword corpus for cookbook section filtering.
        # Set from issue + diff early in build() so _cookbook_section() can use it.
        self._keyword_corpus: str = ""
        # Fix 3: MerchantType enums already printed by _merchant_type_section(), so
        # _cookbook_merchant_types_section() (always called right after it) can dedupe.
        self._merchant_types_shown: frozenset = frozenset()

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
        self._mine_diff = diff_context.get("full_diff", "") or ""
        self._mine_changed = list(diff_context.get("changed_files") or [])
        # GAP 5: scope provider detection to production Java diff only.
        # issue_description excluded — historical context causes false-positive bank matches.
        # Full diff replaced with prod-Java-only corpus to prevent test file / config noise.
        self.last_providers_matched = detect_providers(
            service=self.service,
            issue_summary=issue.summary,
            issue_description="",
            diff_text=_prod_java_diff_corpus(
                self._mine_diff,
                self._mine_changed,
            ),
            labels=list(issue.labels),
            components=list(issue.components),
        )
        # Gap 4: build keyword corpus for cookbook section filtering.
        # Combines issue text + first 2000 chars of diff — enough to catch NB/QC/EMI keywords.
        self._keyword_corpus = (
            f"{issue.summary} {issue.description or ''} "
            f"{self._mine_diff[:2000]}"
        )

        # QA plan prompt — planning phase only, not code generation.
        # framework, java_api, examples are scaffold-only (impl_prompt_prefix.py).
        # Keeping: cookbook+flows (business flows), memory (gotchas),
        #          invariants (P0/P1 rules), diff (what changed).
        sections: List[str] = [
            self._cookbook_section(),
            self._provider_section(),
            self._provider_kil_section(),                     # KIL Phase 6: provider quirks + assertion obligations
            self._memory_section(),
            self._invariants_section(),                       # Gap 1: P0/P1 business invariants (must-hold rules)
            self._payment_mode_section(issue.summary),        # GAP 2: payment mode assertion obligations
            self._merchant_type_section(),                    # GAP 3: MerchantType scenario guide
            self._cookbook_merchant_types_section(),           # Phase B: service-specific enums from cookbook
            self._golden_patterns_section(issue.summary),     # GAP 1 (KIL): behavioral patterns from approved golden tests
            self._design_doc_section(diff_context),            # business requirements from PRD/HLD/LLD/SA (DesignDocWorker)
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

        self._mine_diff = full_diff
        self._mine_changed = list(diff_context.get("changed_files") or [])
        # Gap 4: keyword corpus for cookbook section filtering (same as build() path).
        self._keyword_corpus = (
            f"{issue.summary} {issue.description or ''} "
            f"{self._mine_diff[:2000]}"
        )
        # GAP 5: same fix as build() — exclude issue_description, scope diff to prod Java only.
        self.last_providers_matched = detect_providers(
            service=self.service,
            issue_summary=issue.summary,
            issue_description="",
            diff_text=_prod_java_diff_corpus(full_diff, self._mine_changed),
            labels=list(issue.labels),
            components=list(issue.components),
        )

        provider = self.last_providers_matched[0] if self.last_providers_matched else ""
        assembler = RetrievalContextAssembler(
            service=self.service,
            provider=provider,
            timeout_ms=RetrievalConfig.timeout_ms(),
        )
        # Phase 8: use phase-specific retrieval — QA plan skips java_api + examples queries.
        ctx = assembler.assemble_for_phase("qa_plan", query_text)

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

        # QA plan prompt — planning phase only, not code generation.
        # framework, java_api, examples dropped (scaffold-only via impl_prompt_prefix.py).
        # Phase 8: same section set as build() — retrieval path must not drop any section.
        sections: List[str] = [
            cookbook_section,
            provider_section,
            self._provider_kil_section(),                     # KIL Phase 6: provider quirks + assertion obligations
            self._memory_section(),
            self._invariants_section(),                       # per-service P0/P1 rules
            self._payment_mode_section(issue.summary),        # GAP 2: payment mode assertion obligations
            self._merchant_type_section(),                    # GAP 3: MerchantType scenario guide
            self._cookbook_merchant_types_section(),           # Phase B: service-specific enums from cookbook
            self._golden_patterns_section(issue.summary),     # GAP 1 (KIL): behavioral patterns
            self._design_doc_section(diff_context),            # business requirements from PRD/HLD/LLD/SA (DesignDocWorker)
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
        # Gap 4: use filtered cookbook — skips large conditional sections (e.g. NB, QC)
        # when their trigger keywords are absent from the issue+diff corpus.
        # Falls back to full cookbook if filtering produces no savings or corpus is empty.
        cookbook = load_cookbook_filtered(
            service=self.service,
            keyword_corpus=self._keyword_corpus,
        )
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

    def _provider_kil_section(self) -> str:
        """KIL Phase 6: Inject P0 quirks + mandatory assertions from knowledge/providers/*.yaml.

        Uses independent keyword detection — covers AXIS, PTYBLI, BAJAJ, PNB, AMEX
        which have no skills/providers/ entry and are never returned by detect_providers().
        For ICICI and HDFC, this is complementary to _provider_section() (which injects
        code templates). This section injects QA-plan-level rules and quirks only.

        Matches against _keyword_corpus (issue summary + description + prod diff[:2000]).
        Budget: 400 tokens.
        """
        import yaml as _yaml
        from .config import get_platform_root

        providers_dir = get_platform_root() / "knowledge" / "providers"
        if not providers_dir.is_dir():
            return ""

        corpus = self._keyword_corpus.lower()
        if not corpus.strip():
            return ""

        lines = [
            "### PROVIDER QUIRKS (KIL — QA plan rules from knowledge/providers/)",
            "Note: Code templates and constants are in PROVIDER PACKS above.\n",
        ]
        matched_any = False

        for provider_path in sorted(providers_dir.glob("*.yaml")):
            try:
                data = _yaml.safe_load(provider_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not data:
                continue

            keywords = (data.get("_meta") or {}).get("match_keywords") or []
            if not keywords:
                continue
            if not any(kw in corpus for kw in keywords):
                continue

            provider_name = (data.get("_meta") or {}).get("provider", provider_path.stem)

            # P0 quirks only
            p0_quirks = [q for q in (data.get("quirks") or []) if q.get("priority") == "P0"]
            mandatory = data.get("mandatory_assertions") or []

            if not p0_quirks and not mandatory:
                continue

            matched_any = True
            lines.append(f"**{provider_name}:**")

            for q in p0_quirks:
                rule = (q.get("rule") or "").replace("\n", " ").strip()
                lines.append(f"  [P0] {q.get('id', '?')}: {rule[:150]}")

            for ma in mandatory[:2]:  # cap at 2 assertion blocks per provider
                flow = ma.get("flow", "")
                # PyYAML parses 'on:' key as boolean True — handle both cases
                on = ma.get(True) or ma.get("on") or ""
                assertions = ma.get("assertions") or []
                if assertions:
                    assert_str = " + ".join(str(a) for a in assertions[:4])
                    lines.append(f"  Mandatory ({flow}/{on}): {assert_str}")

            lines.append("")

        if not matched_any:
            return ""

        content = "\n".join(lines)
        result = self._apply_budget("provider_kil", content)
        ContextCompositionTracker.record_section("provider_kil", result)
        return result

    def _java_api_section(self) -> str:
        # Phase 5 (QA plan): LLM needs to know what APIs exist, not their implementations.
        # signatures_only=True strips method bodies → ~75% token reduction per file.
        # tier="minimal" uses the compact file list from java-api-index.yaml.
        #
        # F1: apply _JAVA_API_FALLBACK_TOKEN_CAP on the file-based (ES OFF) path.
        # Without the cap, insta minimal tier = 38,170 tokens (22 files × signatures).
        # The cap was defined but was never wired here — now it is.
        # Retrieval-grounded path sends only matched chunks (~1.5K tok); cap does not apply there.
        sources = load_java_api_sources(
            service=self.service,
            tier="minimal",
            signatures_only=True,
        )
        if not sources or sources.startswith("("):
            return ""

        # Apply fallback cap: file-boundary-aware truncation so we never cut mid-class.
        cap_chars = _JAVA_API_FALLBACK_TOKEN_CAP * _CHAR_PER_TOKEN  # 8000 tok × 4 = 32000 chars
        if len(sources) > cap_chars:
            original_len = len(sources)
            # Cut at last file boundary within budget — never mid-class
            cutoff = sources.rfind("\n=== ", 0, cap_chars)
            sources = sources[:cutoff] if cutoff > 0 else sources[:cap_chars]
            logger.info(
                "[java_api] fallback cap applied: %d → %d chars (kept %d%% of minimal tier)",
                original_len, len(sources), 100 * len(sources) // original_len,
            )

        result = f"### JAVA FRAMEWORK API — PUBLIC SIGNATURES\nUse EXACT method names and constants shown here.\n{sources}"
        ContextCompositionTracker.record_section("java_api", result)
        return result

    def _service_context_section(self) -> str:
        """Actual microservice source files (signatures only) for changed files.

        Fills the gap between java_api (automation wrappers) and the diff:
        java_api shows HOW to call the API; this section shows WHAT changed
        in the real service — new fields, new endpoints, changed response shapes.

        Only loaded when:
          - changed_files is non-empty (diff has actual Java changes)
          - service repo exists at ~/pgRepos/<service>
          - at least one changed file is a production Java file

        Gracefully returns "" when repo is missing or no Java files changed.
        """
        svc_ctx = load_changed_service_files(
            service=self.service,
            changed_files=self._mine_changed,
        )
        if not svc_ctx:
            return ""
        result = self._apply_budget("service_context", svc_ctx)
        ContextCompositionTracker.record_section("service_context", result)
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
            f"Do NOT copy verbatim — generate new tests for the diff below.\n"
            f"(blank lines, logger calls, and comments stripped for brevity — logic is complete)\n"
            f"{examples}",
        )
        ContextCompositionTracker.record_section("examples", result)
        return result

    def _memory_section(self) -> str:
        memory = load_service_memory(self.service)
        if not memory:
            return ""
        # Strip Ticket History — append-only audit log, pure noise for QA plan generation.
        # Same strip applied in impl_prompt_prefix.py for Phase 6 (TestImplAgent).
        memory = re.sub(
            r"## Ticket History\s*\n.*?(?=\n## |\Z)",
            "",
            memory,
            flags=re.DOTALL,
        ).strip()

        # GAP 3 + P1: Compact Known Good Patterns for QA plan context.
        # Full Known Good bullets contain verbose Java call signatures (scaffold-level detail).
        # QA plan needs class names, method names, pattern hints — not full arg lists.
        # P1: MerchantType / OrderFactory bullets are pinned to the top before the cap.
        # Each bullet is capped at 200 chars; total section capped at 1200 chars.
        # scaffold (impl_prompt_prefix.py) loads memory independently and gets full Known Good.
        known_good_match = re.search(
            r"## Known Good Patterns\s*\n(.*?)(?=\n## |\Z)",
            memory,
            flags=re.DOTALL,
        )
        if known_good_match:
            raw_block = known_good_match.group(1).strip()
            compact_lines: list[str] = []
            char_count = 0
            for line in _order_known_good_lines(raw_block.split("\n")):
                if line.startswith("- ") and len(line) > _KNOWN_GOOD_BULLET_MAX_CHARS:
                    line = line[:_KNOWN_GOOD_BULLET_MAX_CHARS].rstrip() + "…"
                if char_count + len(line) + 1 > _KNOWN_GOOD_BLOCK_MAX_CHARS:
                    break
                compact_lines.append(line)
                char_count += len(line) + 1
            compact_block = "\n".join(compact_lines)
            memory = re.sub(
                r"## Known Good Patterns\s*\n.*?(?=\n## |\Z)",
                lambda _m: f"## Known Good Patterns\n{compact_block}\n",
                memory,
                flags=re.DOTALL,
            )

        # S4/Gap 2: Budget-safe section ordering via shared reorder_memory_sections()
        # (also applied in scaffold/impl_prompt_prefix.py — single source of truth in context_loader).
        memory = reorder_memory_sections(memory)

        result = self._apply_budget("memory", f"### SERVICE MEMORY: {self.service}\n{memory}")
        ContextCompositionTracker.record_section("memory", result)
        return result

    def _invariants_section(self) -> str:
        """Gap 1: Inject P0/P1 business invariants from business_invariants.yaml.

        ES OFF path: reads YAML directly — always fresh, no index dependency.
        ES ON path: retrieval already surfaces these as business_invariant chunks;
        this section is still injected as a hard-rule anchor (retrieval may miss some).

        Placed between memory and diff so the LLM sees mandatory rules
        before reading the ticket and before generating test cases.
        """
        if not self._exists:
            return ""
        inv = load_business_invariants(self.service)
        if not inv:
            return ""
        result = self._apply_budget("invariants", inv)
        ContextCompositionTracker.record_section("invariants", result)
        return result

    def _merchant_type_section(self) -> str:
        """GAP 3: Inject MerchantType scenario guide from knowledge/framework/merchant_type_guide.yaml.

        Filters scenarios by match_keywords against _keyword_corpus so only payment-mode-relevant
        rows are shown. Falls back to all rows when corpus is empty or no scenario matches.
        Budget: 900 tokens — full 25-row fallback needs ~847 tok.
        """
        import yaml as _yaml
        from .config import get_platform_root

        guide_path = get_platform_root() / "knowledge" / "framework" / "merchant_type_guide.yaml"
        if not guide_path.exists():
            return ""

        try:
            data = _yaml.safe_load(guide_path.read_text(encoding="utf-8"))
        except Exception:
            return ""

        scenarios = data.get("scenarios", [])
        if not scenarios:
            return ""

        corpus_lower = (self._keyword_corpus or "").lower()
        if corpus_lower:
            filtered = [
                s for s in scenarios
                if not s.get("match_keywords")
                or any(kw in corpus_lower for kw in s.get("match_keywords", []))
            ]
            if not filtered:
                filtered = scenarios  # no keyword hit → show all (safe fallback)
        else:
            filtered = scenarios

        # Phase A: provider-family filter — applied on top of keyword filter.
        # When detect_providers() identified a provider, exclude guide rows whose
        # payment_family is incompatible with the detected provider (e.g. exclude UPI/wallet
        # rows for a cc-provider ticket). Rows with no payment_family are always kept.
        if self.last_providers_matched:
            allowed_families: frozenset = frozenset()
            for p in self.last_providers_matched:
                allowed_families = allowed_families | _PROVIDER_ID_TO_PAYMENT_FAMILIES.get(p, frozenset())
            if allowed_families:
                family_filtered = [
                    s for s in filtered
                    if not s.get("payment_family")               # no tag = generic, always show
                    or s.get("payment_family") in allowed_families
                ]
                if len(family_filtered) >= 2:                   # need ≥2 rows to be worth narrowing
                    filtered = family_filtered

        # Fix 3: record what's shown here so _cookbook_merchant_types_section()
        # (called right after this in both build() and build_retrieval_grounded_prompt())
        # can skip re-listing the same enums.
        self._merchant_types_shown = frozenset(
            s["merchant_type"] for s in filtered if s.get("merchant_type")
        )

        lines = [
            "### MERCHANT TYPE GUIDE",
            "Use `Constants.MerchantType.<value>` — never hardcode MID strings.",
            "Import: `com.paytm.appconstants.Constants`",
            "",
        ]
        for s in filtered:
            note = f"  # {s['note']}" if s.get("note") else ""
            lines.append(f"  {s['scenario']:<45} → MerchantType.{s['merchant_type']}{note}")

        content = "\n".join(lines)
        result = self._apply_budget("merchant_type_guide", content)
        ContextCompositionTracker.record_section("merchant_type_guide", result)
        return result

    def _cookbook_merchant_types_section(self) -> str:
        """Phase B: Extract distinct MerchantType enum names from the service cookbook.

        The generic merchant_type_guide has 25 common scenarios.
        Service cookbooks contain service-specific tested enums (e.g. upi-psp-processor
        has AXIS_BANK_SQR, YES_BANK_SQR, UPILITE — none of which are in the guide).

        Uses full (unfiltered) cookbook text so all service MIDs are visible regardless
        of keyword filtering applied to the cookbook prompt section.
        Invalid enum names not present in Constants.java MerchantType are dropped.

        Returns "" when no valid MerchantType references exist in the cookbook.
        """
        source = load_cookbook(self.service)
        if not source:
            return ""

        raw_enums = [
            e for e in dict.fromkeys(_MERCHANT_TYPE_ENUM_RE.findall(source))
            if e not in _MERCHANT_TYPE_NON_ENUM
        ]
        valid_names = _valid_merchant_type_enum_names()
        if valid_names:
            enums = sorted(e for e in raw_enums if e in valid_names)
            dropped = [e for e in raw_enums if e not in valid_names]
            if dropped:
                logger.debug(
                    "cookbook_merchant_types dropped invalid enums service=%s: %s",
                    self.service,
                    dropped,
                )
        else:
            enums = sorted(raw_enums)

        # Fix 3: drop enums already listed by _merchant_type_section() (called just
        # before this) to avoid printing the same MerchantType.<X> twice in one prompt.
        enums = [e for e in enums if e not in self._merchant_types_shown]
        if not enums:
            return ""

        lines = [
            "### MERCHANT TYPES USED IN THIS SERVICE'S COOKBOOK",
            "These enums are pre-configured for this service's test MIDs — use exact values:",
        ]
        for e in enums:
            lines.append(f"  Constants.MerchantType.{e}")

        content = "\n".join(lines)
        result = self._apply_budget("cookbook_merchant_types", content)
        ContextCompositionTracker.record_section("cookbook_merchant_types", result)
        return result

    def _golden_patterns_section(self, issue_summary: str) -> str:
        """GAP 1 (KIL): Inject top 2 behavioral YAML patterns matched by domain.

        Reads knowledge/golden_tests/behavioral/GT-*.yaml, matches by domain keywords
        against _keyword_corpus (summary + description + diff keywords) — broader than
        issue_summary alone so tickets with domain keywords in description are covered.
        Budget: 800 tokens.
        """
        import yaml as _yaml
        from .config import get_platform_root

        behavioral_dir = get_platform_root() / "knowledge" / "golden_tests" / "behavioral"
        if not behavioral_dir.is_dir():
            return ""

        # Use _keyword_corpus (summary + description[:500] + diff[:500]) for richer matching.
        # Fall back to issue_summary if corpus not yet set (e.g. called before build()).
        corpus = (self._keyword_corpus or issue_summary).lower()

        # Score each YAML by domain keyword hits
        scored: List[tuple] = []
        for yaml_path in sorted(behavioral_dir.glob("GT-*.yaml")):
            try:
                gt = _yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not gt:
                continue

            domain = gt.get("domain", "")
            keywords = _DOMAIN_KEYWORD_MAP.get(domain, [])
            hits = sum(1 for kw in keywords if kw in corpus)
            if hits > 0:
                scored.append((hits, gt))

        if not scored:
            return ""

        # Top 2 by keyword hits
        scored.sort(key=lambda x: -x[0])
        top2 = [gt for _, gt in scored[:2]]

        lines = ["### GOLDEN TEST PATTERNS (approved reference examples)"]
        lines.append("Use these as behavioral reference — DO NOT copy verbatim.")
        lines.append("Match the method naming style shown below for new test methods in Section 5.\n")

        for gt in top2:
            lines.append(f"**{gt.get('golden_id', '?')} — {gt.get('domain', '')} / {gt.get('scenario_type', '')}**")
            lines.append(f"Class: `{gt.get('class', '')}.{gt.get('method', '')}`")

            steps = gt.get("lifecycle_steps") or []
            if steps:
                lines.append("Lifecycle:")
                for step in steps:
                    lines.append(f"  {step}")

            assertions = gt.get("mandatory_assertions") or []
            if assertions:
                lines.append("Must assert:")
                for a in assertions[:6]:  # cap at 6 to stay within budget
                    lines.append(f"  - {a}")

            insight = gt.get("key_insight", "")
            if insight:
                lines.append(f"Key insight: {insight}")

            mt = gt.get("merchant_type")
            if mt and mt != "null" and mt is not None:
                lines.append(f"Merchant type: MerchantType.{mt}")

            lines.append("")

        content = "\n".join(lines)
        result = self._apply_budget("golden_patterns", content)
        ContextCompositionTracker.record_section("golden_patterns", result)
        return result

    def _design_doc_section(self, diff_context: Dict) -> str:
        """Inject simple English test cases extracted from PRD/HLD/LLD/SA Confluence pages.

        Content is produced by DesignDocWorker and stored in design_doc.json artifact.
        Returns empty string (section skipped) when no design doc content is available.
        Budget: 3000 chars (~750 tokens).
        """
        test_cases = (diff_context.get("design_test_cases") or "").strip()
        if not test_cases:
            return ""
        result = f"### DESIGN DOC TEST SCENARIOS (from PRD/HLD/LLD/SA)\n\n{test_cases[:3000]}"
        ContextCompositionTracker.record_section("design_doc", result)
        return result

    def _payment_mode_section(self, issue_summary: str) -> str:
        """GAP 2: Inject P0 assertion obligations from knowledge/business/*.yaml.

        Detects payment mode from issue summary + diff keywords and injects
        the relevant P0 mandatory assertions. Different from _invariants_section()
        which is per-service. This is cross-service payment-mode rules.
        Budget: 600 tokens.
        """
        import yaml as _yaml
        from .config import get_platform_root

        business_dir = get_platform_root() / "knowledge" / "business"
        if not business_dir.is_dir():
            return ""

        corpus = (issue_summary + " " + self._keyword_corpus[:500]).lower()

        lines = ["### ASSERTION OBLIGATIONS (P0 mandatory for detected payment mode)"]
        lines.append("These rules apply to every test case in Section 5.\n")

        # Auto-discover business YAMLs — keywords from _meta.match_keywords in each file.
        # No hardcoded map — adding new business YAML with match_keywords = zero code change.
        for yaml_path in sorted(business_dir.rglob("*.yaml")):
            try:
                data = _yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not data:
                continue

            keywords = (data.get("_meta") or {}).get("match_keywords") or []
            if not keywords:
                continue
            if not any(kw in corpus for kw in keywords):
                continue

            domain = (data.get("_meta") or {}).get("domain", yaml_path.stem)
            p0_invariants = [
                inv for inv in data.get("invariants", [])
                if inv.get("priority") == "P0"
            ]
            if not p0_invariants:
                continue

            lines.append(f"**{domain.upper().replace('_', ' ')}:**")
            for inv in p0_invariants:
                rule = inv.get("rule", "").strip().replace("\n", " ")
                lines.append(f"  [{inv.get('id', '?')}] {rule}")
                if inv.get("assert_method"):
                    lines.append(f"    → `{inv['assert_method']}`")
            lines.append("")

        if len(lines) <= 3:
            return ""

        content = "\n".join(lines)
        result = self._apply_budget("payment_mode", content)
        ContextCompositionTracker.record_section("payment_mode", result)
        return result

    def _diff_section(
        self,
        issue: "JiraIssue",
        diff_context: Dict,
        existing_coverage: str = "",
    ) -> str:
        # Fix #5: categorized file list (Production Java / Test Java / Config)
        changed_files_str = _categorize_files_block(diff_context.get("changed_files", []))

        full_diff = diff_context.get("full_diff", "")

        # Full diff gets the bulk of the diff budget; reserve ~1500 chars for metadata
        diff_budget_chars = (_BUDGETS["diff"] or 4000) * _CHAR_PER_TOKEN
        diff_char_alloc = max(0, diff_budget_chars - 1500)

        # GAP 9: strip test Java hunks before slicing — file list still shows them.
        full_diff = _strip_test_java_hunks(full_diff)

        # Fix #1: smart diff slicing — compact context lines + per-file equal budget
        # + priority ordering (API > DTO > Service > Config). Replaces raw [:N] truncation.
        if len(full_diff) > diff_char_alloc:
            original_len = len(full_diff)
            full_diff = _smart_diff_slice(full_diff, diff_char_alloc)
            logger.info(
                "[%s] diff smart-sliced: %d → %d chars (budget=%d)",
                self.service, original_len, len(full_diff), diff_char_alloc,
            )

        # Fix #4: remove issue.status (OPEN/IN_REVIEW) and issue.assignee — zero QA signal.
        # Keep: key, summary, components, labels, branch, pr_url, description, comments.
        # Gap 3: score comments by QA-signal keywords; take top _QA_COMMENT_MAX by score.
        # Falls back to first comment only when no comment scores > 0 (e.g. all "LGTM!").
        if issue.comments:
            scored = sorted(issue.comments, key=_score_comment, reverse=True)
            top = scored[:_QA_COMMENT_MAX]
            if _score_comment(top[0]) == 0:
                # No comment has any QA signal — just take first one to avoid noise flood
                top = issue.comments[:1]
            comments_text = "\n---\n".join(
                (c[:_QA_COMMENT_CAP] + "..." if len(c) > _QA_COMMENT_CAP else c)
                for c in top
            )
        else:
            comments_text = "(no comments)"
        ticket_block = (
            f"### JIRA TICKET\n"
            f"**Key:** {issue.key}\n"
            f"**Summary:** {issue.summary}\n"
            f"**Components:** {', '.join(issue.components)}\n"
            f"**Labels:** {', '.join(issue.labels)}\n"
            f"**Branch:** {issue.branch or 'unknown'}\n"
            f"**PR:** {issue.pr_url or 'not available'}\n\n"
            f"**Description:**\n{issue.description[:5000]}\n\n"
            f"**Comments:**\n{comments_text}"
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

        parts = []

        # Fix #2: inject Phase 3 LLM summary when available.
        # The DiffWorker (Phase 3) already ran a structured e2e test planning analysis —
        # including what changed, affected flows, new scenarios, regression risks.
        # Re-using it here avoids re-deriving the same insight from raw diff.
        diff_summary = diff_context.get("diff_summary", "") or ""
        if diff_summary and not diff_summary.startswith("[No code diff"):
            parts.append(
                f"### DIFF ANALYSIS (Phase 3 — E2E Test Planning)\n"
                f"{diff_summary[:3000]}"
            )

        parts += [ticket_block, git_block]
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
            # pr_state (OPEN/MERGED) and pr_author removed — zero QA signal for test planning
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
