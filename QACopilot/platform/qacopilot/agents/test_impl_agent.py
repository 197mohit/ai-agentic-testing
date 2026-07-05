"""
test-impl-agent: Takes parsed TestCase objects and generates complete Java method bodies
via LLM, using full project context + .mdc patterns + existing test file examples.

Replaces the TODO stub with real, runnable test logic.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

from ..core.compile_repair import (
    REPAIR_COMPILE_ERROR_TAIL_CHARS,
    REPAIR_PRIOR_METHOD_MAX_CHARS,
)
from ..core.code_validator import validate_code
from ..core.impl_prompt_prefix import ImplPromptPrefix, build_impl_prompt_prefix
from ..llm.base import approximate_token_count
from ..core.java_generator import rewrite_llm_body
from ..core.service_skill import get_skill, skill_exists
from ..skills.provider_matcher import detect_providers, detection_corpus_from_testcase
from ..skills.skill_loader import assemble_provider_context
from ..core.test_parser import TestCase
from ..llm.phases import COMPILE_REPAIR, TESTCASE_GENERATION
from ..llm.router import get_provider_for_phase

FORBIDDEN_TOKENS: List[str] = [
    "executePaymentFlow",
    "validateResponse(",
    ".getCreditCard(",
    "ms.pgp.model",
    "ms-pgp-model",
    "PaymentFactory",                       # does not exist; use cashierPage.payBy(Constants.PayMode.CC)
    "new SoftAssertion()",                  # wrong class; correct is new SoftAssertions()
    "import com.paytm.apphelpers.Reporter", # wrong package; correct is com.paytm.framework.reporting.Reporter
    "OrderFactory.getOrderDTO(",            # fake static method; use new OrderFactory.PGOnly(merchant, theme).build()
    ".getAggrMid()",                        # null for PGOnly; use 2-param GetPaymentStatusDTO.Builder instead
    "Constants.TestCard",
    "Constants.CardType",
    "PaymentDTO.Builder",
    "txnStatus.getStatus(",
    "txnStatus.getRespCode(",
    "softAssert.get(",                      # use SoftAssertions variable (e.g. softly), not .get()
    ".getTheme()",                          # OrderDTO uses getTHEME()
    # Wrong PaymentDTO setters — use setCreditCardNumber / setDebitCardNumber / setExpMonth / setExpYear / setCvvNumber
    ".setCardNumber(",
    ".setCardNo(",
    ".setExpiryMonth(",
    ".setExpiryYear(",
    ".setCardCVV(",
    ".setCardCvv(",
    ".setCvv(",
    # Wrong OrderFactory / OrderDTO patterns
    ".setExtendInfo(new ",                  # setExtendInfo takes String, not Map; use setMERC_UNQ_REF for unique keys
    ".setInvoiceNo(",                       # no such method; use setMERC_UNQ_REF(invoiceNo)
    "new HashMap<",                         # conditional — see HASHMAP_ALLOW_IF_PRESENT (BankResponse callbacks)
    # ResponsePage: waitUntilLoads() returns void — cannot be chained
    ".waitUntilLoads().",                   # void method — call on separate line then call validate methods separately
]

# ``new HashMap<`` is banned for order/payment DTO construction but required for
# BankResponseService form-param maps (cookbook + BankResponseServiceCoverageTest).
HASHMAP_ALLOW_IF_PRESENT: tuple = (
    "BankResponseServiceAPI",
    "postBankResponseGenericBankCode",
    "postBankResponsePPSLDirect",
    "postBankResponse(",
    "postSBINBResp",
    "getSBINBResp",
    "getBankResponse",
    "postWebhook",
)


class ForbiddenSymbolError(ValueError):
    """Raised when generated Java contains a token banned by the cookbook."""


class CodeValidationError(ValueError):
    """Raised when generated Java fails structural validation (no assertion, trivial body, etc.)."""


_JAVA_CHAR_FIXES: List[tuple] = [
    ("—", "-"),   # em-dash → hyphen
    ("–", "-"),   # en-dash → hyphen
    ("‘", "'"),   # left single quote → straight
    ("’", "'"),   # right single quote → straight
    ("“", '"'),   # left double quote → straight
    ("”", '"'),   # right double quote → straight
    ("`", ""),    # backtick (grave accent) — LLM markdown artifact, illegal in Java
    ("´", ""),    # acute accent — LLM markdown artifact
    ("…", "..."), # ellipsis → three dots
]


def _subset_error_for_method(compile_error: str, method_name: str) -> str:
    """Return compile error lines relevant to *method_name* + 2-line context.

    Falls back to the last REPAIR_COMPILE_ERROR_TAIL_CHARS chars when no
    method-specific lines are found (e.g. package-level import failures).
    Caps result at REPAIR_COMPILE_ERROR_TAIL_CHARS so repair prompt stays bounded.
    """
    from ..core.compile_repair import REPAIR_COMPILE_ERROR_TAIL_CHARS

    if not compile_error or not method_name:
        return compile_error[-REPAIR_COMPILE_ERROR_TAIL_CHARS:]

    lines = compile_error.splitlines()
    relevant_indices: set = set()
    for i, line in enumerate(lines):
        if method_name in line:
            for j in range(max(0, i - 2), min(len(lines), i + 3)):
                relevant_indices.add(j)

    if not relevant_indices:
        return compile_error[-REPAIR_COMPILE_ERROR_TAIL_CHARS:]

    subset = "\n".join(lines[i] for i in sorted(relevant_indices))
    if len(subset) > REPAIR_COMPILE_ERROR_TAIL_CHARS:
        subset = subset[-REPAIR_COMPILE_ERROR_TAIL_CHARS:]
    return subset


def _sanitize_java_chars(text: str) -> str:
    """Replace non-ASCII typographic characters that cause Java compile failures."""
    for bad, good in _JAVA_CHAR_FIXES:
        text = text.replace(bad, good)
    return text


def _effective_forbidden_tokens(service: str) -> List[str]:
    """Merge global FORBIDDEN_TOKENS with unconditional service-specific tokens."""
    if not skill_exists(service):
        return FORBIDDEN_TOKENS
    return FORBIDDEN_TOKENS + get_skill(service).forbidden_tokens()


def _is_hashmap_allowed(java_source: str) -> bool:
    return any(guard in java_source for guard in HASHMAP_ALLOW_IF_PRESENT)


def _forbidden_exception_applies(java_source: str, entry: dict) -> bool:
    """True when an except_if* guard lifts the ban for this entry."""
    single = entry.get("except_if_also_present")
    if single and single in java_source:
        return True
    for alt in entry.get("except_if_also_present_any") or []:
        if alt and alt in java_source:
            return True
    return False


def _scan_forbidden(java_source: str, service: str = "") -> List[str]:
    hits: List[str] = []
    # Global tokens (HashMap allowed only for BankResponse callback patterns)
    for tok in FORBIDDEN_TOKENS:
        if tok not in java_source:
            continue
        if tok == "new HashMap<" and _is_hashmap_allowed(java_source):
            continue
        hits.append(tok)
    # Service-specific tokens — respect apply_if_also_present / except_if_also_present*
    if service and skill_exists(service):
        for entry in get_skill(service).forbidden_token_entries():
            tok = entry["token"]
            if tok not in java_source:
                continue
            guard = entry.get("apply_if_also_present")
            if guard and guard not in java_source:
                continue  # conditional token — guard not triggered
            if _forbidden_exception_applies(java_source, entry):
                continue
            hits.append(tok)
    return hits


def _ensure_test_annotations(
    text: str,
    method_name: str,
    ticket_id: str,
    priority: str,
) -> str:
    """Inject @Feature/@Test when the LLM returns only the method body."""
    if re.search(r"@Test\b", text):
        return text
    pri = (priority or "P1").upper()
    if pri == "P0":
        groups = f'"smoke", "regression", "{ticket_id.lower()}"'
    elif pri == "P2":
        groups = f'"sanity", "{ticket_id.lower()}"'
    else:
        groups = f'"regression", "{ticket_id.lower()}"'
    prefix = ""
    if "@Feature" not in text:
        prefix += f'@Feature("{ticket_id}")\n'
    prefix += f'@Test(groups = {{{groups}}}, description = "{method_name}")\n'
    sig = re.search(rf"public\s+void\s+{re.escape(method_name)}\s*\(", text)
    if sig:
        return prefix + text[sig.start() :]
    return prefix + text


def _extract_test_methods(source: str) -> List[str]:
    """Extract complete @Test method blocks from Java source."""
    methods = []
    lines = source.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if "@Test" in line or ("@Feature" in line and i + 1 < len(lines) and "@Test" in lines[i + 1]):
            start = i
            # walk back to include annotations
            while start > 0 and (lines[start - 1].strip().startswith("@") or lines[start - 1].strip() == ""):
                start -= 1
            # walk forward to find closing brace
            brace_count = 0
            entered = False
            end = i
            while end < len(lines):
                brace_count += lines[end].count("{") - lines[end].count("}")
                if brace_count > 0:
                    entered = True
                if entered and brace_count == 0:
                    break
                if brace_count < 0:
                    break
                end += 1
            method_block = "\n".join(lines[start:end + 1])
            if "void " in method_block and "{" in method_block:
                methods.append(method_block.strip())
        i += 1
    return methods[:3]


def _read_previous_method_context(tc: TestCase) -> str:
    """Read on-disk method block for this testcase (repair passes)."""
    p = tc.java_file_path
    if not p.exists():
        return ""
    try:
        full = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    methods = _extract_test_methods(full)
    for m in methods:
        if f"void {tc.method_name}(" in m:
            return m[:REPAIR_PRIOR_METHOD_MAX_CHARS]
    return full[:REPAIR_PRIOR_METHOD_MAX_CHARS]


class TestImplAgent:
    """
    Generates complete Java test method bodies from TestCase specs.
    Uses full context stack (PROJECT_CONTEXT.md, CLAUDE.md, .mdc, memory, docs, ~/.claude)
    plus existing test file examples as pattern references.
    """

    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override
        # Stats from the most recent generate_implementations call.
        # Useful for metrics; reset at the start of every call.
        self.last_stats: Dict[str, int] = {
            "forbidden_hits": 0,
            "code_validation_failures": 0,
            "llm_failures": 0,
            "methods_total": 0,
            "methods_implemented": 0,
            "llm_calls": 0,
            "llm_input_tokens": 0,
            "llm_output_tokens": 0,
            "static_prefix_chars": 0,
            "repair_mode": 0,
        }

    def generate_implementations(
        self,
        cases: List[TestCase],
        ticket_id: str,
        service: str,
        compile_error: Optional[str] = None,
        include_file_excerpt: bool = False,
        diff_text: str = "",
        changed_files: Optional[List[str]] = None,
        prefix: Optional[ImplPromptPrefix] = None,
        run_id: Optional[str] = None,
    ) -> Dict[str, str]:
        """
        Returns a dict mapping method_name → complete Java method source
        (annotations + signature + full body).
        Falls back to stub if LLM fails for a specific method.

        Pass *prefix* to reuse an already-built ImplPromptPrefix (e.g. repair passes
        that share the same static context as the initial generation).
        """
        from ..core.run_control import assert_run_not_cancelled

        assert_run_not_cancelled(run_id)

        phase = COMPILE_REPAIR if compile_error else TESTCASE_GENERATION
        llm = get_provider_for_phase(phase, llm_override=self.llm_override)
        if prefix is None:
            api_tier = "repair" if compile_error else "minimal"
            prefix = build_impl_prompt_prefix(
                service,
                diff_text=diff_text,
                changed_files=changed_files,
                api_tier=api_tier,
                compile_error=compile_error or "",
            )
        else:
            api_tier = prefix.java_api_tier

        # Reset run-level stats.
        self.last_stats = {
            "forbidden_hits": 0,
            "code_validation_failures": 0,
            "llm_failures": 0,
            "methods_total": len(cases),
            "methods_implemented": 0,
            "llm_calls": 0,
            "llm_input_tokens": 0,
            "llm_output_tokens": 0,
            "static_prefix_chars": prefix.char_count,
            "repair_mode": 1 if compile_error else 0,
            "java_api_tier": 1 if api_tier == "repair" else 0,
            "java_api_file_count": prefix.java_api_file_count,
        }

        # Group by class to preserve per-class iteration order
        from collections import defaultdict
        by_class: Dict[str, List[TestCase]] = defaultdict(list)
        for tc in cases:
            by_class[tc.class_name].append(tc)

        # P-OPT-5: build API name set once for pre-gen spec checks
        _api_names: set = set()
        if skill_exists(service):
            try:
                idx = get_skill(service).java_api_index()
                for section in ("api_classes", "helper_classes", "dto_classes"):
                    for rel in idx.get(section, []):
                        from pathlib import Path as _Path
                        _api_names.add(_Path(rel).stem)
            except Exception:
                pass

        results: Dict[str, str] = {}

        for class_name, class_cases in by_class.items():
            assert_run_not_cancelled(run_id)
            for tc in class_cases:
                assert_run_not_cancelled(run_id)
                # P-OPT-5: pre-generation spec checks — catch likely failures before paying
                # for an LLM call. Non-blocking: log a warning and still attempt generation.
                _spec_text = " ".join(filter(None, [
                    tc.precondition, tc.assertion,
                    " ".join(tc.steps or []),
                    tc.api_under_test or "",
                ]))
                _forbidden_in_spec = [
                    tok for tok in _effective_forbidden_tokens(service)
                    if tok in _spec_text
                ]
                if _forbidden_in_spec:
                    logger.warning(
                        "[pre-gen] %s: spec contains forbidden token(s) %s — LLM may repeat them",
                        tc.method_name, _forbidden_in_spec,
                    )
                if tc.api_under_test and _api_names:
                    _missing_apis = [
                        name.strip()
                        for name in tc.api_under_test.split(",")
                        if name.strip() and name.strip().split()[0] not in _api_names
                    ]
                    if _missing_apis:
                        logger.warning(
                            "[pre-gen] %s: api_under_test has unknown API(s) %s not in skill index — LLM may hallucinate",
                            tc.method_name, _missing_apis,
                        )

            # P-OPT-1: chunked batch — send at most _MAX_BATCH_SIZE methods per LLM
            # call to avoid cursor_auto 900s timeouts on large classes.
            # On parse failure or partial failure, fall back to per-method for unparsed.
            if len(class_cases) > 1 and not compile_error:
                chunks = [
                    class_cases[i : i + self._MAX_BATCH_SIZE]
                    for i in range(0, len(class_cases), self._MAX_BATCH_SIZE)
                ]
                logger.info(
                    "[batch] class=%s: %d method(s) → %d chunk(s) of ≤%d",
                    class_name, len(class_cases), len(chunks), self._MAX_BATCH_SIZE,
                )
                for chunk_idx, chunk in enumerate(chunks, 1):
                    chunk_results = self._generate_class_batch(
                        class_cases=chunk,
                        ticket_id=ticket_id,
                        service=service,
                        prefix=prefix,
                        llm=llm,
                    )
                    for method_name, src in chunk_results.items():
                        if src is not None:
                            results[method_name] = src
                            self.last_stats["methods_implemented"] += 1
                    logger.info(
                        "[batch] class=%s chunk %d/%d: parsed %d/%d",
                        class_name, chunk_idx, len(chunks),
                        sum(1 for m in chunk if m.method_name in results),
                        len(chunk),
                    )
                # Determine which methods still need individual generation
                remaining = [tc for tc in class_cases if tc.method_name not in results]
                if not remaining:
                    continue  # all methods generated via batched chunks
                logger.info(
                    "[batch] class=%s: %d/%d parsed across all chunks, falling back per-method for: %s",
                    class_name, len(class_cases) - len(remaining), len(class_cases),
                    [tc.method_name for tc in remaining],
                )
                class_cases = remaining  # per-method fallback for unparsed ones

            for tc in class_cases:
                try:
                    method_source = self._generate_one(
                        tc=tc,
                        ticket_id=ticket_id,
                        service=service,
                        prefix=prefix,
                        llm=llm,
                        compile_error=compile_error,
                        include_file_excerpt=include_file_excerpt,
                    )
                    results[tc.method_name] = method_source
                    self.last_stats["methods_implemented"] += 1
                except ForbiddenSymbolError as e:
                    logger.warning("forbidden symbol(s) in %s: %s — falling back to stub", tc.method_name, e)
                    self.last_stats["forbidden_hits"] += 1
                    results[tc.method_name] = None
                except CodeValidationError as e:
                    logger.warning("code validation failed for %s: %s — falling back to stub", tc.method_name, e)
                    self.last_stats["code_validation_failures"] += 1
                    results[tc.method_name] = None
                except Exception as e:
                    logger.warning("LLM failed for %s: %s — falling back to stub", tc.method_name, e)
                    self.last_stats["llm_failures"] += 1
                    results[tc.method_name] = None

        return results

    # ── Batch sizing ────────────────────────────────────────────────────────────
    # Max methods sent to LLM in a single batch call.
    # 3 keeps prompts small enough to avoid 900s cursor_auto timeouts while still
    # saving LLM calls vs per-method fallback.
    _MAX_BATCH_SIZE: int = 3

    # ── Delimiter used to separate methods in batch responses ─────────────────
    _BATCH_BEGIN = "// ===BEGIN:"
    _BATCH_END   = "// ===END:"

    def _generate_class_batch(
        self,
        class_cases: List[TestCase],
        ticket_id: str,
        service: str,
        prefix: ImplPromptPrefix,
        llm,
    ) -> Dict[str, Optional[str]]:
        """
        P-OPT-1: Generate all methods for one class in a single LLM call.

        Static context (prefix) is sent once; all method specs follow as a list.
        Returns {method_name: java_source | None}. Methods that fail validation
        are returned as None — caller falls back to per-method generation for them.
        """
        # Detect providers once for the whole class (union of all method corpora)
        combined_corpus = " ".join(
            " ".join(filter(None, [
                tc.precondition, tc.assertion,
                " ".join(tc.steps or []),
                tc.api_under_test or "",
            ]))
            for tc in class_cases
        )
        providers = detect_providers(
            service=service,
            issue_summary="",
            issue_description=combined_corpus,
            diff_text="",
        )
        prov_body = assemble_provider_context(providers)
        provider_block = (
            f"\n---\n## RUNTIME PROVIDER PACKS ({', '.join(providers)})\n{prov_body}\n"
            if prov_body.strip()
            else ""
        )

        # SG3: use checklist pre-loaded in prefix (avoids redundant cookbook.md disk read)
        checklist = getattr(prefix, "validation_checklist", "") or (
            get_skill(service).validation_checklist() if skill_exists(service) else ""
        )
        checklist_block = (
            f"\n---\n## SERVICE VALIDATION CHECKLIST — verify every item for ALL methods:\n{checklist}\n"
            if checklist else ""
        )
        learned_block = (
            f"\n---\n{prefix.learned_hints}\n"
            if getattr(prefix, "learned_hints", "").strip()
            else ""
        )
        # S2: inject business invariants block — P0/P1 rules that generated code MUST respect.
        invariants_block = (
            f"\n---\n{prefix.invariants}\n"
            if getattr(prefix, "invariants", "").strip()
            else ""
        )
        # Option-2: service repo context — changed files [CHANGED] + key files [key].
        service_ctx_block = (
            f"\n---\n{prefix.service_context}\n"
            if getattr(prefix, "service_context", "").strip()
            else ""
        )

        # Build per-method spec section
        specs_text = ""
        for i, tc in enumerate(class_cases, 1):
            steps_text = "\n".join(f"    {j+1}. {s}" for j, s in enumerate(tc.steps)) if tc.steps else "    (see assertion)"
            api_hint = f"  - **API Under Test:** {tc.api_under_test}" if tc.api_under_test else ""
            specs_text += f"""
### METHOD {i}: {tc.method_name}
  - **Class:** {tc.class_name}
  - **Method:** {tc.method_name}
  - **Type:** {tc.test_type}
  - **Priority:** {tc.priority}
{api_hint}
  - **Precondition:** {tc.precondition or 'none'}
  - **Steps:**
{steps_text}
  - **Assertion:** {tc.assertion}
  - **Data Dependency:** {tc.data_deps or 'none'}
"""

        method_list = ", ".join(tc.method_name for tc in class_cases)
        prompt = f"""You are a senior Java QA engineer for Paytm Payment Gateway automation (TestNG + RestAssured).
Your task: write {len(class_cases)} complete, production-ready Java test methods for class {class_cases[0].class_name}.

---
## PG TEST COOKBOOK (HIGHEST PRIORITY — overrides any conflict below):

{prefix.cookbook_block}
{provider_block}{learned_block}
---
## MANDATORY FRAMEWORK PATTERNS (from pgp-automation.mdc — follow EXACTLY):

{prefix.mdc_section}

---
## SERVICE MEMORY: {service}
{prefix.service_memory}

---
## JAVA FRAMEWORK API — ACTUAL SOURCE (authoritative method signatures and constants):
Use these EXACT setter names, constants, and method signatures. Do NOT invent alternatives.

{prefix.java_api_sources}
{service_ctx_block}
---
## CURATED PATTERN EXAMPLES (copy these patterns exactly — they are guaranteed correct):

{prefix.examples}

---
## EXISTING API CLASSES FOR THIS SERVICE (do NOT recreate these):
{prefix.existing_apis}

---
## TICKET: {ticket_id}   CLASS: {class_cases[0].class_name}
## TEST CASES TO IMPLEMENT ({len(class_cases)} methods: {method_list}):
{specs_text}
{invariants_block}
---
## RULES:
1. Write ALL {len(class_cases)} methods — each complete: annotations + signature + full body.
2. Wrap EACH method with delimiters EXACTLY as shown:
   {self._BATCH_BEGIN}<MethodName>===
   <complete method here>
   {self._BATCH_END}<MethodName>===
3. Use `Reporter.report.info(...)` at each logical step. Never `System.out.println()`.
4. Assertions: `SoftAssertions softly = new SoftAssertions();` + `softly.assertAll()` MANDATORY at end.
5. Always qualify: `Constants.MerchantType.PGOnly`, `Constants.PayMode.CC`, etc.
6. **ASCII only** — no backticks, em-dashes, smart quotes, or non-ASCII characters.
7. **No explanations** — output ONLY the delimited Java methods, nothing else.
8. **ResponsePage chain is ILLEGAL** — `responsePage.waitUntilLoads()` returns void.
{checklist_block}
Output all {len(class_cases)} methods now, each wrapped in delimiters:
"""
        try:
            resp = llm.complete(prompt)
        except Exception as e:
            logger.warning("[batch] class=%s LLM call failed: %s — will fall back per-method", class_cases[0].class_name, e)
            self.last_stats["llm_failures"] += len(class_cases)
            return {}

        self.last_stats["llm_calls"] = int(self.last_stats.get("llm_calls", 0)) + 1
        in_tok = resp.input_tokens or approximate_token_count(prompt)
        out_tok = resp.output_tokens or approximate_token_count(resp.text)
        self.last_stats["llm_input_tokens"] = int(self.last_stats.get("llm_input_tokens", 0)) + in_tok
        self.last_stats["llm_output_tokens"] = int(self.last_stats.get("llm_output_tokens", 0)) + out_tok

        return self._parse_batch_response(resp.text, class_cases, ticket_id, service)

    def _parse_batch_response(
        self,
        text: str,
        class_cases: List[TestCase],
        ticket_id: str,
        service: str,
    ) -> Dict[str, Optional[str]]:
        """Extract per-method implementations from a batch response using delimiters."""
        results: Dict[str, Optional[str]] = {}
        expected = {tc.method_name: tc for tc in class_cases}

        # Find all // ===BEGIN:MethodName=== ... // ===END:MethodName=== blocks
        pattern = re.compile(
            r"// ===BEGIN:(\w+)===\s*(.*?)// ===END:\1===",
            re.DOTALL,
        )
        for m in pattern.finditer(text):
            method_name = m.group(1)
            body = m.group(2).strip()
            if method_name not in expected:
                continue
            tc = expected[method_name]
            try:
                cleaned = self._clean_response(body, method_name)
                cleaned = rewrite_llm_body(cleaned)
                cleaned = _ensure_test_annotations(cleaned, method_name, ticket_id, tc.priority or "P1")
                offenders = _scan_forbidden(cleaned, service=service)
                if offenders:
                    logger.warning("[batch] forbidden symbol(s) in %s: %s — will retry per-method", method_name, offenders)
                    self.last_stats["forbidden_hits"] += 1
                    results[method_name] = None
                    continue
                code_result = validate_code(method_name, cleaned, service=service, providers=[])
                if not code_result.ok:
                    logger.warning("[batch] code validation failed for %s: %s — will retry per-method", method_name, code_result.summary())
                    self.last_stats["code_validation_failures"] += 1
                    results[method_name] = None
                    continue
                results[method_name] = cleaned
            except Exception as e:
                logger.warning("[batch] parse error for %s: %s — will retry per-method", method_name, e)
                results[method_name] = None

        parsed_count = sum(1 for v in results.values() if v is not None)
        logger.info(
            "[batch] class=%s parsed %d/%d methods from batch response",
            class_cases[0].class_name if class_cases else "?", parsed_count, len(class_cases),
        )
        return results

    def _generate_one(
        self,
        tc: TestCase,
        ticket_id: str,
        service: str,
        prefix: ImplPromptPrefix,
        llm,
        compile_error: Optional[str] = None,
        include_file_excerpt: bool = False,
    ) -> str:
        steps_text = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(tc.steps)) if tc.steps else "  (see assertion)"

        # SG3: use checklist pre-loaded in prefix (avoids per-method cookbook.md disk read)
        checklist = getattr(prefix, "validation_checklist", "") or (
            get_skill(service).validation_checklist() if skill_exists(service) else ""
        )
        checklist_block = (
            f"\n---\n## SERVICE VALIDATION CHECKLIST — verify every item before closing the method:\n{checklist}\n"
            if checklist
            else ""
        )

        corpus = detection_corpus_from_testcase(
            precondition=tc.precondition,
            assertion=tc.assertion or "",
            api_under_test=tc.api_under_test or "",
            steps=tc.steps or [],
        )
        providers = detect_providers(
            service=service,
            issue_summary="",
            issue_description=corpus,
            diff_text="",
        )
        prov_body = assemble_provider_context(providers)
        provider_block = (
            f"\n---\n## RUNTIME PROVIDER PACKS ({', '.join(providers)})\n{prov_body}\n"
            if prov_body.strip()
            else ""
        )

        repair_block = ""
        if compile_error:
            # P-OPT-6: show only error lines that mention this specific method + context
            # instead of the raw tail. Reduces repair prompt by 60–80% when errors are
            # scattered across many methods.
            scoped_error = _subset_error_for_method(compile_error, tc.method_name)
            repair_block = (
                "\n## REPAIR PASS — PREVIOUS GENERATION FAILED `mvn -q test-compile`:\n"
                "Inspect these compile errors and produce a method that compiles cleanly.\n"
                "If a referenced symbol does not exist on the classpath, replace it with a\n"
                "cookbook-prescribed pattern. Errors (scoped to this method):\n\n"
                f"```\n{scoped_error}\n```\n"
            )
            if include_file_excerpt:
                prev = _read_previous_method_context(tc)
                if prev.strip():
                    repair_block += (
                        "\n## YOUR CURRENT METHOD ON DISK FOR THIS TEST (rewrite it to compile):\n\n"
                        f"```java\n{prev[:REPAIR_PRIOR_METHOD_MAX_CHARS]}\n```\n"
                    )
        api_hint = f"- **API Under Test:** {tc.api_under_test}" if tc.api_under_test else ""
        learned_block = (
            f"\n---\n{prefix.learned_hints}\n"
            if getattr(prefix, "learned_hints", "").strip()
            else ""
        )
        # S2: inject business invariants block — P0/P1 rules that generated code MUST respect.
        invariants_block = (
            f"\n---\n{prefix.invariants}\n"
            if getattr(prefix, "invariants", "").strip()
            else ""
        )
        # Option-2: service repo context — changed files [CHANGED] + key files [key].
        service_ctx_block = (
            f"\n---\n{prefix.service_context}\n"
            if getattr(prefix, "service_context", "").strip()
            else ""
        )
        prompt = f"""You are a senior Java QA engineer for Paytm Payment Gateway automation (TestNG + RestAssured).
Your task: write ONE complete, production-ready Java test method.
{repair_block}

---
## PG TEST COOKBOOK (HIGHEST PRIORITY — overrides any conflict below):

{prefix.cookbook_block}
{provider_block}{learned_block}
---
## MANDATORY FRAMEWORK PATTERNS (from pgp-automation.mdc — follow EXACTLY):

{prefix.mdc_section}

---
## SERVICE MEMORY: {service}
{prefix.service_memory}

---
## JAVA FRAMEWORK API — ACTUAL SOURCE (authoritative method signatures and constants):
Use these EXACT setter names, constants, and method signatures. Do NOT invent alternatives.

{prefix.java_api_sources}
{service_ctx_block}
---
## CURATED PATTERN EXAMPLES (copy these patterns exactly — they are guaranteed correct):

{prefix.examples}

---
## EXISTING API CLASSES FOR THIS SERVICE (do NOT recreate these):
{prefix.existing_apis}

---
## TEST CASE TO IMPLEMENT:

- **Ticket:** {ticket_id}
- **Class:** {tc.class_name}
- **Method:** {tc.method_name}
- **Type:** {tc.test_type}
- **Priority:** {tc.priority}
{api_hint}
- **Precondition:** {tc.precondition or 'none'}
- **Steps:**
{steps_text}
- **Assertion:** {tc.assertion}
- **Data Dependency:** {tc.data_deps or 'none'}
{invariants_block}
---
## RULES:
1. Write the COMPLETE method only — annotations + signature + full body. No class wrapper, no imports, no prose.
2. Use `Reporter.report.info(...)` at each logical step. Never `System.out.println()`.
3. Assertions: `SoftAssertions softly = new SoftAssertions();` (import `org.assertj.core.api.SoftAssertions` — plural, NOT `SoftAssertion`) + `softly.assertThat(...).as("desc").isEqualTo(...)` + `softly.assertAll()` at the end. **`softly.assertAll()` is MANDATORY** — omitting it means no assertion ever throws and the test is a fake green.
4. Never `Thread.sleep()` — use existing `Wait` strategies or `txnStatus.executeUntilNotPending()`.
5. Always qualify: `Constants.MerchantType.PGOnly`, `Constants.PayMode.CC`, `Constants.ResponseCode.TXN_SUCCESS`. A bare `MerchantType` will not compile.
6. Annotation order: `@Feature` → `@Test(groups=..., description=...)`. P0 → `{{"smoke","regression","{ticket_id.lower()}"}}`, P1 → `{{"regression","{ticket_id.lower()}"}}`, P2 → `{{"sanity","{ticket_id.lower()}"}}`.
7. **ASCII only** — do NOT use backticks, em-dashes (—), curly/smart quotes, or any non-ASCII character anywhere in the output. Use plain hyphen (-) and straight quotes (") instead.
8. **No explanations** — output ONLY the Java method.
9. **ResponsePage chain is ILLEGAL** — `responsePage.waitUntilLoads()` returns void; you CANNOT chain `.validatePaymentMode(...)` on it. Always call on separate lines: `responsePage.waitUntilLoads(); responsePage.validatePaymentMode("NB"); ... responsePage.assertAll();` Do NOT append any prose, root-cause analysis, markdown, or commentary after the closing brace. The output must end with the method closing brace and nothing else.
{checklist_block}
Write ONLY the Java method (from annotations to closing brace):
"""
        resp = llm.complete(prompt)
        self.last_stats["llm_calls"] = int(self.last_stats.get("llm_calls", 0)) + 1
        in_tok = resp.input_tokens or approximate_token_count(prompt)
        out_tok = resp.output_tokens or approximate_token_count(resp.text)
        self.last_stats["llm_input_tokens"] = int(self.last_stats.get("llm_input_tokens", 0)) + in_tok
        self.last_stats["llm_output_tokens"] = int(self.last_stats.get("llm_output_tokens", 0)) + out_tok
        cleaned = self._clean_response(resp.text, tc.method_name)
        cleaned = rewrite_llm_body(cleaned)
        cleaned = _ensure_test_annotations(
            cleaned, tc.method_name, ticket_id, tc.priority or "P1"
        )
        offenders = _scan_forbidden(cleaned, service=service)
        if offenders:
            raise ForbiddenSymbolError(", ".join(offenders))
        code_result = validate_code(tc.method_name, cleaned, service=service, providers=providers)
        if not code_result.ok:
            raise CodeValidationError(code_result.summary())
        return cleaned

    def _clean_response(self, text: str, method_name: str) -> str:
        """Strip markdown fences, prose, and illegal Java characters from LLM output."""
        # Remove ```java ... ``` fences
        text = re.sub(r"```(?:java)?\s*", "", text)
        text = re.sub(r"```\s*$", "", text, flags=re.MULTILINE)
        text = text.strip()

        # Trim leading prose before the first annotation or method declaration
        annotation_start = re.search(r"(@Feature|@Test|@Owner|public\s+void)", text)
        if annotation_start and annotation_start.start() > 0:
            text = text[annotation_start.start():]

        # Trim trailing prose after the method's closing brace.
        # LLM repair passes sometimes append explanation text after the closing }.
        # Walk braces from the method signature to find where the method ends, discard the rest.
        sig_match = re.search(rf"public\s+void\s+{re.escape(method_name)}\s*\(", text)
        if sig_match:
            lines = text.splitlines(keepends=True)
            # Find which line contains the signature start
            char_pos = sig_match.start()
            accumulated = 0
            start_line = 0
            for li, line in enumerate(lines):
                if accumulated + len(line) > char_pos:
                    start_line = li
                    break
                accumulated += len(line)
            # Walk from that line counting braces to find method close
            brace_count = 0
            entered = False
            end_line = len(lines) - 1
            for li in range(start_line, len(lines)):
                brace_count += lines[li].count("{") - lines[li].count("}")
                if brace_count > 0:
                    entered = True
                if entered and brace_count <= 0:
                    end_line = li
                    break
            text = "".join(lines[: end_line + 1])

        # Replace typographic characters that cause Java compile failures
        text = _sanitize_java_chars(text)

        return text.strip()
