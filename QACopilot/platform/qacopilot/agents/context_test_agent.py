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
from ..utils.output_writer import write_context_test_report, write_test_cases_reviewed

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
List ONLY scenarios not already covered by existing tests above.
**Each entry MUST include:**
- The specific changed file or API it targets (from the diff — not invented)
- The exact field, condition, or state to assert (e.g. `STATUS = TXN_FAILURE`, not "verify failure")
- Priority: P0 / P1 / P2

**Do NOT list:**
- Scenarios already covered by an existing test class listed above
- Generic "test the happy path" entries with no specific assertion
- Duplicate of an entry in Section 5

### 5. NEW TEST CASES FOR pgp_automation
{TEST_COUNT_HINT}
**REASONING — fill this before writing test cases:**
- Domain:         [detect from diff + Jira — e.g. UPI collect / CC refund / Net Banking]
- P0 invariants:  [from ASSERTION OBLIGATIONS section if present above, else "not injected — infer from diff"]
- Golden pattern: [GT-ID from GOLDEN TEST PATTERNS section if present above, else "none matched"]
- Coverage gap:   [from EXISTING AUTOMATION COVERAGE if present above, else "coverage not scanned"]
- Provider quirk: [from RUNTIME PROVIDER PACKS section if present above, else "none detected"]
- Test count:     [N tests — X P0, Y P1]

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
- **API Under Test:** (comma-separated class names from pgp_automation ONLY.
  VALID for this service: `{VALID_API_LIST}` — or any class mentioned in the COOKBOOK section above.
  NEVER use: `executePaymentFlow`, `validateResponse`, `User.getCreditCard`,
  `ms-pgp-model` DTOs, or any class not shown in the COOKBOOK section.)
- **Data Dependency:** (localconfig property keys needed)
- **Allowed Symbols Used:** (comma-separated, e.g. `OrderFactory.PGOnly, CheckoutPage, CashierPageFactory, PaymentDTO, ResponsePage, TxnStatus, GetPaymentStatus, JsonPath, SoftAssertions, Reporter`)
- **Forbidden Symbols Avoided:** (comma-separated, must include any of `executePaymentFlow, validateResponse, User.getCreditCard, ms-pgp-model DTOs` if they appear in the ticket — list them here to confirm they were NOT used)

---

### 6. REGRESSION SCOPE
Name exact test classes (not suites) at highest regression risk.
For each: one-line reason tied to the diff (e.g. "BankResponseServiceCoverageTest — ORDERID mapping changed").

### 7. RISK RANKING
| Risk | Area | Severity | Reason |
|------|------|----------|--------|
| ... | ... | HIGH/MED/LOW | ... |
"""

# Placeholder filled at runtime by _build_test_count_hint()
_TEST_COUNT_PLACEHOLDER = "{TEST_COUNT_HINT}"

# Placeholder filled at runtime by _build_valid_api_list()
_VALID_API_LIST_PLACEHOLDER = "{VALID_API_LIST}"

# Fallback list when java-api-index.yaml minimal section is absent
_FALLBACK_VALID_API_LIST = (
    "TxnStatus, OrderFactory, PGPHelpers, GetPaymentStatus, SyncRefund, "
    "BankResponseServiceAPI, CashierPage, CashierPageFactory, ResponsePage, "
    "BaseApi, BaseApiV2, DataReaderUtil"
)


def _build_valid_api_list(service: str) -> str:
    """Build a per-service valid API class list from java-api-index.yaml minimal section.

    Reads skills/services/<service>/java-api-index.yaml — minimal: block first.
    Falls back to full api_classes + helper_classes if minimal absent.
    Falls back to static cross-service list if no yaml found.

    Returns a comma-separated class name string (stems only, no paths).
    Non-raising.
    """
    try:
        import yaml as _yaml
        from ..core.config import get_platform_root, get_skill_key_for_service
        from pathlib import Path as _Path

        # Resolve skill_key: 'ui' → 'UI', 'insta' → 'insta', etc.
        skill_key = get_skill_key_for_service(service) or service
        skills_root = get_platform_root() / "skills" / "services" / skill_key
        index_path = skills_root / "java-api-index.yaml"
        if not index_path.exists():
            return _FALLBACK_VALID_API_LIST

        data = _yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}

        stems: List[str] = []
        minimal = data.get("minimal") or {}
        if minimal:
            # Standard schema with minimal block — most accurate, human-curated
            for section_list in minimal.values():
                if isinstance(section_list, list):
                    for rel in section_list:
                        stem = _Path(rel).stem
                        if stem and stem not in stems:
                            stems.append(stem)
        elif data.get("api_classes") or data.get("helper_classes") or data.get("page_classes"):
            # Standard schema without minimal block — use full sections
            for section in ("api_classes", "helper_classes", "page_classes"):
                for rel in (data.get(section) or []):
                    stem = _Path(rel).stem
                    if stem and stem not in stems:
                        stems.append(stem)
        elif data.get("entries"):
            # Alternate schema (dcc/mcc/pcf) — entries[*].java_class
            for entry in (data.get("entries") or []):
                java_class = entry.get("java_class", "")
                if java_class and java_class not in stems:
                    stems.append(java_class)

        if not stems:
            return _FALLBACK_VALID_API_LIST

        return ", ".join(stems)

    except Exception:
        return _FALLBACK_VALID_API_LIST


def _build_test_count_hint(diff_context: dict) -> str:
    """Gap 3: compute a dynamic test count hint from diff complexity.

    Heuristic:
      - Count production Java files changed (not test/*.java, not *.xml/yaml)
      - Map file count → recommended test range
      - Always prefer depth over breadth

    Returns a one-liner injected into Section 5 of the output format.
    """
    changed = diff_context.get("changed_files") or []
    prod_files = [
        f for f in changed
        if f.endswith(".java")
        and "/test/" not in f
        and not f.endswith("Test.java")
        and not f.endswith("Tests.java")
    ]
    n = len(prod_files)

    if n == 0:
        lo, hi = 2, 4
    elif n <= 2:
        lo, hi = 3, 5
    elif n <= 5:
        lo, hi = 4, 7
    else:
        lo, hi = 5, 8

    return (
        f"Generate {lo}–{hi} focused test cases (diff touches {n} production file(s)). "
        "Prefer depth over breadth — 1 precise test with a specific assertion beats 3 generic ones. "
        "P0 scenarios first; add P1 only if budget allows.\n"
    )


# ── existing test scanner ──────────────────────────────────────────────────────

def _context_root_for_relative_paths() -> Path:
    mono = get_monorepo_root()
    if mono:
        return mono
    from ..core.config import get_pgp_automation_root
    return get_pgp_automation_root().parent


def _extract_test_method_names(java_file: Path) -> List[str]:
    """Extract @Test method names from a Java test file (signatures only, no bodies).

    Scans for @Test annotations then grabs the next public void method name.
    Handles @Test on same line or line before the method signature.
    Returns up to 30 method names per file to keep output bounded.
    """
    try:
        lines = java_file.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []

    _SIG_RE = re.compile(r"public\s+void\s+(\w+)\s*\(")
    methods: List[str] = []
    i = 0
    while i < len(lines) and len(methods) < 30:
        if "@Test" in lines[i]:
            # Look ahead up to 4 lines for the method signature
            for j in range(i, min(i + 5, len(lines))):
                m = _SIG_RE.search(lines[j])
                if m:
                    methods.append(m.group(1))
                    i = j + 1
                    break
            else:
                i += 1
        else:
            i += 1
    return methods


# GAP 7: @Test description extraction — description text alongside method names.
# Regex captures description from @Test(description = "...") — single or double quotes.
_TEST_DESC_RE = re.compile(
    r'@Test\s*\([^)]*description\s*=\s*["\']([^"\']{3,120})["\']',
    re.DOTALL,
)
_SIG_RE_NAMED = re.compile(r"public\s+\w[\w<>\[\]]*\s+(\w+)\s*\(")


def _extract_test_descriptions(java_file: Path) -> Dict[str, str]:
    """Extract {method_name: description} from @Test(description = "...") annotations.

    Scans ahead from each @Test annotation to pair description with method name.
    Returns empty dict when file is unreadable or no descriptions found.
    Caps description at 100 chars to avoid token bloat.
    """
    try:
        src = java_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}

    result: Dict[str, str] = {}
    lines = src.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if "@Test" in line:
            # Extract description from this line or the next 3 (multi-line annotation)
            annotation_block = "\n".join(lines[i:min(i + 4, len(lines))])
            desc_match = _TEST_DESC_RE.search(annotation_block)
            desc = desc_match.group(1).strip()[:100] if desc_match else ""

            # Find method name in next 5 lines
            for j in range(i, min(i + 6, len(lines))):
                sig = _SIG_RE_NAMED.search(lines[j])
                if sig:
                    method = sig.group(1)
                    if desc:
                        result[method] = desc
                    i = j + 1
                    break
            else:
                i += 1
        else:
            i += 1
    return result


def _scan_existing_tests(service: str) -> str:
    """Scan pgp_automation for test classes referencing the service.

    Returns file paths WITH their @Test method names so the LLM knows
    exactly which flows are already automated — not just which files exist.

    Format per file:
        path/to/SomeTest.java
          → testHappyPath, testFailureCase, testEdgeCase

    This lets the LLM avoid suggesting tests that already exist and lets
    _detect_simple_duplicates() do keyword-based overlap detection.
    """
    try:
        test_root = get_pgp_automation_java_test_root(service)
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

    lines: List[str] = []
    for java_file in sorted(test_root.rglob("*.java")):
        if not _matches(java_file):
            continue
        if len(lines) >= 50:          # cap at 50 files
            break
        try:
            rel = str(java_file.relative_to(root))
        except ValueError:
            rel = java_file.name

        methods = _extract_test_method_names(java_file)
        if methods:
            lines.append(f"{rel}")
            # GAP 7: keep original → line for _detect_simple_duplicates() backward compat
            lines.append(f"  → {', '.join(methods)}")
            # Also inject descriptions where available — gives LLM scenario context
            descriptions = _extract_test_descriptions(java_file)
            desc_parts = [
                f'{m}: "{descriptions[m]}"'
                for m in methods
                if m in descriptions
            ]
            if desc_parts:
                # Cap at 5 descriptions per file to limit token use
                lines.append(f"  Covers: {' | '.join(desc_parts[:5])}")
        else:
            lines.append(rel)         # no @Test found — still show the file

    return "\n".join(lines) if lines else "No existing tests found for this service."


# ── keyword-based duplicate detection (ES OFF fallback) ────────────────────────

_CAMEL_RE = re.compile(r"[A-Z]?[a-z]{2,}|[A-Z]{2,}(?=[A-Z]|$)")
_DUP_STOP = frozenset({
    "test", "verify", "check", "validate", "assert", "when", "then",
    "should", "with", "that", "given", "return", "status", "request",
    "response", "success", "happy", "path", "case", "flow",
})


def _camel_tokens(name: str) -> List[str]:
    """Split a camelCase identifier into lowercase meaningful tokens.

    testBankResponseNBFailure → ["bank", "response", "failure"]
    (drops: "test", short words, stop words)
    """
    return [
        w.lower() for w in _CAMEL_RE.findall(name)
        if len(w) >= 3 and w.lower() not in _DUP_STOP
    ]


def _detect_simple_duplicates(issue_text: str, coverage_text: str) -> str:
    """Keyword-based duplicate detection — ES OFF fallback.

    Used only when Elasticsearch retrieval is disabled.
    When ES is ON, detect_duplicates() (semantic kNN) is used instead.

    Strategy:
      1. Extract meaningful tokens from issue summary (words ≥ 4 chars, not stop words)
      2. For each existing @Test method (parsed from coverage_text), split camelCase
      3. If token overlap ≥ 2 AND coverage ratio ≥ 50% → likely duplicate
      4. Collect top matches and format as a warning block

    Conservative threshold (≥2 tokens AND ≥50%) avoids false positives on
    short method names while catching clear overlaps like
    "BankResponse NB failure" ↔ testBankResponseNBFailure().

    Returns "" when no meaningful overlap found — no noise injected.
    """
    # Tokens from issue text
    issue_words = {
        w.lower() for w in re.findall(r"[A-Za-z]{3,}", issue_text)
        if w.lower() not in _DUP_STOP
    }
    if not issue_words:
        return ""

    # Parse "  → method1, method2" lines from coverage_text
    # Format written by _scan_existing_tests():  "  → methodA, methodB, ..."
    method_map: List[tuple] = []   # (file_label, method_name)
    current_file = ""
    for line in coverage_text.splitlines():
        if line.startswith("  → "):
            method_names = [m.strip() for m in line[4:].split(",")]
            for m in method_names:
                method_map.append((current_file, m))
        elif line.strip() and not line.startswith(" "):
            current_file = Path(line.strip()).name  # just filename for brevity

    if not method_map:
        return ""

    hits: List[str] = []
    for file_label, method_name in method_map:
        method_tokens = set(_camel_tokens(method_name))
        if not method_tokens:
            continue
        overlap = issue_words & method_tokens
        coverage_ratio = len(overlap) / len(method_tokens)
        if len(overlap) >= 2 and coverage_ratio >= 0.5:
            overlap_str = ", ".join(sorted(overlap))
            hits.append(
                f"- {method_name}() in {file_label} "
                f"[overlap: {overlap_str}]"
            )

    if not hits:
        return ""

    lines_out = [
        "## POTENTIAL DUPLICATE WARNING (keyword match — verify before generating)\n",
        "These existing methods may already cover part of this ticket:\n",
    ]
    lines_out.extend(hits[:8])   # cap at 8 to avoid clutter
    lines_out.append(
        "\nDo NOT re-implement these. If the diff changes their behavior, update them instead.\n"
    )
    return "\n".join(lines_out) + "\n"


# ── Phase 3 coverage helpers ───────────────────────────────────────────────────

def _format_coverage_gaps(gaps) -> str:
    """Format CoverageNode gaps as a preamble block for the QA plan output format."""
    lines = [
        "## KNOWN COVERAGE GAPS (prioritise test cases for these — no automation exists yet)\n",
    ]
    for g in gaps:
        # GAP 10: P0/critical gaps flagged as regression-critical — highest priority for new tests
        if g.business_importance == "critical":
            importance = "REGRESSION_CRITICAL"
        else:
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


# ── YAML-based coverage gap fallback (ES OFF path) ────────────────────────────

def _get_yaml_coverage_gaps(
    service: str,
    diff_text: str,
    jira_text: str,
) -> str:
    """Return a coverage-gap preamble built directly from coverage_ontology.yaml.

    Used ONLY when Elasticsearch retrieval is disabled (ES OFF).
    When ES is ON, get_coverage_gaps() from the coverage graph is used instead —
    this function is never called in that case.

    Logic:
      1. Load skills/services/{service}/coverage_ontology.yaml
      2. Match each coverage_rule's trigger keywords against diff_text + jira_text
      3. For triggered rules: collect minimum_required scenarios (always P0)
      4. Also inject top-level P0 dimensions so LLM knows service's priority surface
      5. Format as a structured preamble block matching _format_coverage_gaps() style

    Trigger matching: rule fires if ANY keyword from its trigger phrase appears
    in the combined diff + jira text (case-insensitive). Conservative — never
    over-fires on irrelevant diffs.

    Returns "" when:
      - coverage_ontology.yaml not found for this service
      - No rules triggered by the current diff/jira
      - Any parse error (always fails gracefully)
    """
    try:
        import yaml as _yaml
    except ImportError:
        return ""

    try:
        from ..core.service_skill import get_skill, skill_exists
        if not skill_exists(service):
            return ""

        skill_dir = get_skill(service)._dir  # type: ignore[attr-defined]
        ontology_path = skill_dir / "coverage_ontology.yaml"
        if not ontology_path.exists():
            return ""

        ontology = _yaml.safe_load(ontology_path.read_text(encoding="utf-8"))
        if not ontology:
            return ""
    except Exception:
        return ""

    # Combined corpus for trigger matching (lowercase)
    corpus = f"{diff_text} {jira_text}".lower()

    lines: List[str] = [
        "## MINIMUM COVERAGE REQUIRED (from service coverage rules — ES offline fallback)\n",
        "Generate test cases for ALL items marked [REQUIRED] below before adding others.\n",
    ]

    triggered_any = False

    # ── 1. Match coverage_rules triggers ──────────────────────────────────────
    for rule in ontology.get("coverage_rules", []):
        trigger_phrase = rule.get("trigger", "")
        name = rule.get("name", "")
        minimum = rule.get("minimum_required", [])
        note = rule.get("note", "")

        if not trigger_phrase or not minimum:
            continue

        # Extract meaningful keywords from trigger phrase.
        # Strategy: tokenise into individual words, drop Hindi connectors and
        # generic filler words, keep anything with signal (len >= 2).
        # e.g. "V2 ya custId mention ho" → ["V2", "custId"]
        _FILLER = frozenset({
            "ya", "or", "aur", "ho", "hai", "ka", "ke", "ki", "se",
            "mention", "include", "contains", "present", "mein", "to",
        })
        trigger_words = [
            w.strip().lower() for w in re.split(r"[\s,]+", trigger_phrase)
            if len(w.strip()) >= 2 and w.strip().lower() not in _FILLER
        ]
        if not trigger_words:
            continue
        if not any(kw in corpus for kw in trigger_words):
            continue

        triggered_any = True
        lines.append(f"\n### Rule: {name}")
        if note:
            lines.append(f"Note: {note}")
        lines.append("Required scenarios:")
        for scenario in minimum:
            lines.append(f"  - [REQUIRED] {scenario}")

    if not triggered_any:
        return ""  # No rules fired — don't inject noise

    # ── 2. P0 dimension surface (always useful when a rule fires) ─────────────
    dimensions = ontology.get("dimensions", {})
    p0_lines: List[str] = []
    for dim_name, dim_body in dimensions.items():
        if not isinstance(dim_body, dict):
            continue
        p0_vals = [
            v for v, cfg in dim_body.get("values", {}).items()
            if isinstance(cfg, dict) and cfg.get("priority") == "P0"
        ]
        if p0_vals:
            note_parts = []
            for v in p0_vals:
                cfg = dim_body["values"][v]
                n = cfg.get("note", "")
                note_parts.append(f"{v}" + (f" ({n})" if n else ""))
            p0_lines.append(f"  {dim_name}: {', '.join(note_parts)}")

    if p0_lines:
        lines.append("\n### P0 Coverage Dimensions (always required)")
        lines.extend(p0_lines)

    lines.append("")  # trailing newline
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
        # Phase 3 LLM summary — structured e2e test planning output from DiffWorker.
        # Injected into _diff_section() as pre-digested context so Phase 5 LLM doesn't
        # re-derive the same insight from the raw diff.
        diff_summary: str = "",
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
        design_test_cases: str = "",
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
            # Phase 3 summary — injected into _diff_section as pre-analysis block
            "diff_summary": diff_summary,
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
            # Design doc test cases from DesignDocWorker — injected into _design_doc_section()
            "design_test_cases": design_test_cases,
        }
        existing_coverage = _scan_existing_tests(service)

        # Phase 3: inject known coverage gaps + duplicate warning into output_format.
        #
        # Two paths — same prompt position, different source:
        #   ES ON  → coverage_graph.get_coverage_gaps() — full graph, tracks test_exists per run
        #   ES OFF → _get_yaml_coverage_gaps()          — YAML trigger matching, no history
        #
        # The else branch is a fallback ONLY — it never runs when ES is enabled.
        effective_output_format = _OUTPUT_FORMAT
        try:
            from ..retrieval.config import RetrievalConfig as _RC3
            from ..retrieval.coverage_graph import get_manager as _cov_mgr
            if _RC3.is_enabled_for("coverage"):
                # ── ES ON: full graph-based gap detection (unchanged) ──────────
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
            else:
                # ── ES OFF: YAML coverage_rules + keyword duplicate detection ──
                _diff_corpus = f"{diff_context.get('full_diff', '')} {diff_context.get('diff_summary', '')}"
                _jira_corpus = f"{issue.summary} {issue.description or ''}"

                # 1. Coverage gaps from ontology YAML
                _yaml_gaps = _get_yaml_coverage_gaps(service, _diff_corpus, _jira_corpus)
                if _yaml_gaps:
                    effective_output_format = _yaml_gaps + _OUTPUT_FORMAT
                    logger.info(
                        "[%s] coverage gaps injected from YAML (ES offline) — service=%s",
                        issue.key, service,
                    )

                # 2. Simple keyword-based duplicate detection using method names
                #    from existing_coverage (populated above by _scan_existing_tests)
                _dup_warning = _detect_simple_duplicates(
                    issue_text=f"{issue.summary} {issue.description or ''}",
                    coverage_text=existing_coverage,
                )
                if _dup_warning:
                    effective_output_format = _dup_warning + effective_output_format
                    logger.info(
                        "[%s] keyword duplicate warning injected (ES offline) — service=%s",
                        issue.key, service,
                    )
        except Exception:
            pass  # coverage features always degrade gracefully

        # Gap 3: inject dynamic test count hint into Section 5 of output format.
        # Replaces {TEST_COUNT_HINT} placeholder with a diff-complexity-based range.
        # Applied AFTER coverage/dup logic so the placeholder survives all prefix additions.
        _count_hint = _build_test_count_hint(diff_context)
        effective_output_format = effective_output_format.replace(
            _TEST_COUNT_PLACEHOLDER, _count_hint
        )

        # Inject per-service valid API list — replaces static cross-service hardcoded list.
        # Reads java-api-index.yaml minimal section for this service.
        # Fallback: static list when yaml absent (no regression for unknown services).
        _valid_apis = _build_valid_api_list(service)
        effective_output_format = effective_output_format.replace(
            _VALID_API_LIST_PLACEHOLDER, _valid_apis
        )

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


def _build_test_cases_body(ticket_id: str, cases: list, report_path: Path) -> str:
    """Build the point-wise test-cases-reviewed body (shared by file + Jira comment)."""
    lines = [
        f"[Codion] Test Cases Reviewed — {ticket_id}",
        f"Total: {len(cases)} test case(s)\n",
    ]

    for i, tc in enumerate(cases, 1):
        priority_label = {"P0": "Critical", "P1": "High", "P2": "Medium"}.get(tc.priority, tc.priority)

        # Point-wise entry
        block = [f"{i}. {tc.method_name}"]
        block.append(f"   Type: {tc.test_type} | Priority: {priority_label} | Class: {tc.class_name}")

        # APIs involved
        if tc.api_under_test:
            block.append(f"   APIs: {tc.api_under_test}")

        # Human-readable assertion
        assertion_text = _clean_assertion(tc.assertion)
        if assertion_text:
            block.append(f"   Verifies: {assertion_text}")

        # Steps — skip trivial ones
        good_steps = _meaningful_steps(tc.steps)
        if good_steps:
            steps_preview = " → ".join(good_steps[:4])
            if len(good_steps) > 4:
                steps_preview += f" (+ {len(good_steps) - 4} more)"
            block.append(f"   Steps: {steps_preview}")

        lines.append("\n".join(block) + "\n")

    lines.append(f"---\nReport: {report_path.name}")
    return "\n".join(lines)


def _post_test_cases_to_jira(ticket_id: str, report_path: Path) -> None:
    """Parse generated test cases, save a point-wise review file, then post to Jira.

    Flow:
      1. Parse TestCase objects from the Knowledge_Building report.
      2. Format as a clean point-wise summary.
      3. Write to outputs/context_test/test_cases_reviewed_{ticket_id}_{ts}.md  ← file artifact.
      4. Post that same content as a Jira comment.

    Non-fatal — logs a warning if Jira is unreachable or credentials are missing.
    """
    try:
        cases = parse_test_cases(report_path)
        if not cases:
            logger.info("No test cases parsed from report — skipping Jira comment for %s", ticket_id)
            return

        body = _build_test_cases_body(ticket_id, cases, report_path)

        # ── 1. Save as a clean artifact file ─────────────────────────────────
        try:
            reviewed_path = write_test_cases_reviewed(ticket_id, body)
            logger.info("Test cases reviewed file → %s", reviewed_path)
        except Exception as write_err:
            logger.warning("Could not write test_cases_reviewed file: %s", write_err)

        # ── 2. Post to Jira ───────────────────────────────────────────────────
        client = JiraClient()
        client.post_comment(ticket_id, body)
        logger.info("Posted %d test case(s) to Jira %s", len(cases), ticket_id)

    except Exception as e:
        logger.warning("Failed to post test cases to Jira %s: %s", ticket_id, e)
