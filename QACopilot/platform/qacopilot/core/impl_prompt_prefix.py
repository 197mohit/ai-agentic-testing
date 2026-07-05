"""Shared static prefix for TestImplAgent — built once per generate_implementations call."""
from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from typing import List, Optional

from .context_loader import (
    load_framework_context,
    load_cookbook_filtered,
    load_java_api_sources,
    load_service_memory,
    load_business_invariants,
    load_service_context,
    reorder_memory_sections,
    mine_test_examples,
)
from .java_api_tier import ApiTier
from .impl_examples import CURATED_EXAMPLES, scan_api_classes

logger = logging.getLogger(__name__)

# SG1: raised from 8000 → 24000. At 8K the 8,233-char "CRITICAL: API Class Creation
# Checklist", DTO Builder Pattern, Soft Assertions, and Anti-Patterns sections were
# all silently dropped — 62% of the MDC file (13K chars / 3,251 tok) never reached
# the LLM. 24K gives headroom beyond the current 21,007-char file size.
_MDC_SECTION_MAX = 24000

# SG2: cookbook safety cap for the ES-OFF file-based fallback path.
# load_cookbook_filtered() has no built-in char limit, so cap here to avoid
# the rare case where a very large cookbook with no filterable sections blows the budget.
_SCAFFOLD_COOKBOOK_MAX_CHARS = 12000  # same as _IMPL_COOKBOOK_MAX_CHARS in context_loader

# S1: cap for java_api on the ES-OFF file-based fallback path (same value as QA plan F1).
# repair tier is exempt — it needs full source to see exact failing code.
# minimal tier without cap = 38,170 tok for insta; with cap = ~3,240 tok.
_SCAFFOLD_JAVA_API_TOKEN_CAP = 8000
_SCAFFOLD_JAVA_API_CAP_CHARS = _SCAFFOLD_JAVA_API_TOKEN_CAP * 4  # 1 token ≈ 4 chars

# P-OPT-8: in-process prefix cache. Keyed by (service, tier, diff_fingerprint).
# TTL of 300 s ensures stale memory/skill files are refreshed within a session.
# The cache is process-scoped — no cross-process sharing needed since workers are independent.
_PREFIX_CACHE: dict = {}
_PREFIX_CACHE_TTL = 300  # seconds


@dataclass
class ImplPromptPrefix:
    """Reusable prompt body shared across all methods in one scaffold run."""

    cookbook_block: str
    mdc_section: str
    service_memory: str
    java_api_sources: str
    examples: str
    existing_apis: str
    learned_hints: str
    char_count: int
    java_api_tier: str
    java_api_file_count: int
    # S2: P0/P1 business invariants — compact rules block injected before RULES section
    invariants: str = ""
    # SG3: service validation checklist — loaded once per prefix, used in every method prompt.
    # Avoids N×disk-read of cookbook.md in _generate_one() per-method fallback path.
    validation_checklist: str = ""
    # Option-2: changed files (diff) + curated key files from service-repo-index.yaml.
    # Gives LLM enum values, field names, constants from actual microservice — even when
    # those files weren't modified in this diff. Small files use raw content (enum values
    # preserved); large files use signature extraction + per-file cap.
    service_context: str = ""
    # Phase 4: retrieval confidence signal for RetrievalAwareLLMRouter
    retrieval_chunk_count: int = 0
    retrieval_avg_compile_weight: float = 0.0


def _extract_mdc_section(global_context: str) -> str:
    match = re.search(
        r"=== FILE:.*pgp-automation\.mdc ===\n(.*?)(?:=== FILE:|$)",
        global_context,
        re.DOTALL,
    )
    if match:
        return match.group(1).strip()[:_MDC_SECTION_MAX]
    return "(mdc not found — follow patterns from examples above)"


def _strip_ticket_history(memory: str) -> str:
    """Remove ## Ticket History section from service memory before sending to LLM.

    Ticket History is append-only audit log (PG-XXXX + date lines) — pure noise
    for Java code generation. Stripping it saves 50-200+ tokens per call with
    zero loss of signal (Known Good/Bad Patterns and Open Observations are kept).
    """
    if not memory or "## Ticket History" not in memory:
        return memory
    # Remove from '## Ticket History' up to the next '##' section or end of string
    stripped = re.sub(
        r"## Ticket History\s*\n.*?(?=\n## |\Z)",
        "",
        memory,
        flags=re.DOTALL,
    ).strip()
    return stripped


def _cache_key(service: str, tier: str, diff_text: str, changed_files: Optional[List[str]]) -> str:
    diff_sig = hashlib.md5(
        ((diff_text or "")[:200] + "|" + ",".join(sorted(changed_files or []))).encode()
    ).hexdigest()[:8]
    return f"{service}:{tier}:{diff_sig}"


def build_impl_prompt_prefix(
    service: str,
    *,
    diff_text: str = "",
    changed_files: Optional[List[str]] = None,
    api_tier: ApiTier = "minimal",
    compile_error: str = "",
) -> ImplPromptPrefix:
    """Load heavy context once per ticket/service (not per test method).

    P-OPT-8: in-process cache with 300 s TTL. compile_error bypasses the cache
    since repair-tier prefixes are error-specific. Cache key includes diff fingerprint
    so different diffs get fresh examples without a session restart.
    """
    if not compile_error:
        key = _cache_key(service, api_tier, diff_text, changed_files)
        cached = _PREFIX_CACHE.get(key)
        if cached and (time.monotonic() - cached["ts"]) < _PREFIX_CACHE_TTL:
            logger.debug("[impl_prefix] cache hit service=%s tier=%s key=%s", service, api_tier, key)
            return cached["prefix"]

    global_context = load_framework_context()
    # S4: reorder memory sections (Known Good → Known Bad → Open Observations) so
    # any future cap/truncation always cuts from the least-critical end.
    service_memory = reorder_memory_sections(
        _strip_ticket_history(load_service_memory(service))
    )
    existing_apis = scan_api_classes(service)
    mdc_section = _extract_mdc_section(global_context)

    # Phase 2: attempt retrieval-grounded context for cookbook, java_api, examples.
    # Falls back to existing file-based loading for any section where retrieval
    # is disabled or returns empty results.
    cookbook_block: str = ""
    java_api_sources: str = ""
    java_api_file_count: int = 0
    examples: str = ""
    service_code_block: str = ""
    _retrieval_used: bool = False
    _retrieval_chunk_count: int = 0
    _retrieval_avg_weight: float = 0.0

    try:
        from ..retrieval.config import RetrievalConfig as _RC
        from ..retrieval.context_assembler import RetrievalContextAssembler

        _any_enabled = (
            _RC.is_enabled_for("cookbook")
            or _RC.is_enabled_for("java_api")
            or _RC.is_enabled_for("examples")
            or _RC.is_enabled_for("service_code")
        )
        if _any_enabled:
            _query = (diff_text or "")[:600] or service
            _assembler = RetrievalContextAssembler(
                service=service, timeout_ms=_RC.timeout_ms()
            )
            # Phase 8: scaffold and compile_repair use phase-specific retrieval routing.
            _compile_errs = compile_error.splitlines()[:20] if compile_error else None
            _phase = "compile_repair" if _compile_errs else "scaffold"
            _ctx = _assembler.assemble_for_phase(_phase, _query, compile_errors=_compile_errs)

            if not _ctx.fallback_used and not _ctx.is_empty():
                _retrieval_used = True
                if _RC.is_enabled_for("cookbook") and _ctx.cookbook_chunks:
                    cookbook_block = _assembler.format_cookbook_section(_ctx)
                if _RC.is_enabled_for("java_api") and _ctx.java_api_chunks:
                    java_api_sources = _assembler.format_java_api_section(_ctx)
                    java_api_file_count = 0  # retrieval, not file-based
                if _RC.is_enabled_for("examples") and _ctx.example_chunks:
                    examples = _assembler.format_examples_section(_ctx)
                if _RC.is_enabled_for("service_code") and _ctx.service_code_chunks:
                    service_code_block = _assembler.format_service_code_section(_ctx)
                # Phase 4: capture retrieval confidence for RetrievalAwareLLMRouter
                _all_chunks = _ctx.cookbook_chunks + _ctx.java_api_chunks
                _retrieval_chunk_count = len(_all_chunks)
                if _all_chunks:
                    _weights = [c.get("compile_success_weight", 0.5) for c in _all_chunks]
                    _retrieval_avg_weight = sum(_weights) / len(_weights)
                logger.info(
                    "[impl_prefix] retrieval service=%s cookbook=%d java_api=%d examples=%d service_code=%d elapsed=%.0fms avg_weight=%.2f",
                    service,
                    len(_ctx.cookbook_chunks), len(_ctx.java_api_chunks),
                    len(_ctx.example_chunks), len(_ctx.service_code_chunks),
                    _ctx.retrieval_ms, _retrieval_avg_weight,
                )
    except Exception as _ret_exc:
        logger.debug("[impl_prefix] retrieval skipped: %s", _ret_exc)

    # Fill any section that retrieval didn't populate with file-based fallback.
    if not cookbook_block:
        # SG2: use filtered cookbook (same as QA plan) so irrelevant payment-mode sections
        # (e.g. NB/QC blocks for a UPI ticket) are skipped. diff_text is the best available
        # signal here — issue text is not available in the scaffold prefix builder.
        _kw_corpus = (diff_text or "")[:600] or service
        cookbook = load_cookbook_filtered(service=service, keyword_corpus=_kw_corpus)
        if cookbook and len(cookbook) > _SCAFFOLD_COOKBOOK_MAX_CHARS:
            cookbook = cookbook[:_SCAFFOLD_COOKBOOK_MAX_CHARS] + "\n... (cookbook truncated for impl prompt)"
        cookbook_block = cookbook if cookbook else "(cookbook not found — rely on framework patterns + examples below)"
    if not java_api_sources:
        # signatures_only=True for initial generation (minimal tier):
        #   LLM needs method signatures and constants — not full bodies.
        # repair tier keeps full source so the LLM sees the exact failing code.
        _sigs_only = (api_tier != "repair")
        java_api_sources = load_java_api_sources(
            service=service,
            tier=api_tier,
            compile_error=compile_error,
            diff_text=diff_text,
            changed_files=changed_files,
            signatures_only=_sigs_only,
        )
        java_api_file_count = java_api_sources.count("=== com/")

        # S1: apply file-boundary-aware cap on the ES-OFF fallback path (minimal tier only).
        # repair tier exempt — it needs full source to diagnose compile errors.
        # Without cap: insta minimal tier = 38,170 tok (wasted context + cost).
        # With cap: cuts at last complete file boundary within 32K chars (~8K tokens).
        if api_tier != "repair" and len(java_api_sources) > _SCAFFOLD_JAVA_API_CAP_CHARS:
            original_len = len(java_api_sources)
            cutoff = java_api_sources.rfind("\n=== ", 0, _SCAFFOLD_JAVA_API_CAP_CHARS)
            java_api_sources = java_api_sources[:cutoff] if cutoff > 0 else java_api_sources[:_SCAFFOLD_JAVA_API_CAP_CHARS]
            java_api_file_count = java_api_sources.count("=== com/")
            logger.info(
                "[impl_prefix] S1 java_api cap: %d → %d chars (%d files kept) service=%s tier=%s",
                original_len, len(java_api_sources), java_api_file_count, service, api_tier,
            )

    # Fix 5: drop class names from EXISTING API CLASSES that are already shown with
    # full signatures in JAVA FRAMEWORK API above — same class name in two sections
    # is pure token waste, no added signal. "" / "none found" left untouched.
    if existing_apis and existing_apis != "none found":
        _shown_basenames = {
            p.rsplit("/", 1)[-1]
            for p in re.findall(r"^=== (\S+) ===", java_api_sources, re.MULTILINE)
        }
        _existing_list = [n for n in existing_apis.split(", ") if n not in _shown_basenames]
        existing_apis = ", ".join(_existing_list)

    if not examples:
        mined = mine_test_examples(
            service=service,
            diff_text=diff_text,
            changed_files=changed_files,
        )
        examples = (mined if mined and not mined.startswith("(") else "") or CURATED_EXAMPLES

    learned_hints = ""
    try:
        from ..skill_learning.skill_hint_builder import build_learned_hints
        learned_hints = build_learned_hints(service)
    except Exception as _lh_exc:
        logger.debug("[impl_prefix] learned hints skipped: %s", _lh_exc)

    # S2: load P0/P1 business invariants — injected before RULES in every method prompt.
    # These are the same invariants visible in the QA plan (Phase 5); scaffold (Phase 6)
    # needs them too because it generates actual Java code, not just specs.
    # Compact by design (~1K tok); non-raising; returns "" when yaml missing.
    invariants = load_business_invariants(service)

    # SG3: load validation checklist once per prefix instead of per-method disk read.
    # validation_checklist() reads cookbook.md every call — loading once here avoids
    # N redundant reads when _generate_one() is called per-method in the fallback path.
    validation_checklist = ""
    try:
        from .service_skill import get_skill as _get_skill, skill_exists as _skill_exists
        if _skill_exists(service):
            validation_checklist = _get_skill(service).validation_checklist()
    except Exception as _vc_exc:
        logger.debug("[impl_prefix] validation_checklist skipped: %s", _vc_exc)

    # Option-2: service repo context — ES retrieval (Phase 2) + disk fallback.
    disk_service_context = load_service_context(
        service=service,
        changed_files=changed_files,
    )
    if service_code_block and disk_service_context:
        service_context = service_code_block + "\n\n---\n\n" + disk_service_context
    elif service_code_block:
        service_context = service_code_block
    else:
        service_context = disk_service_context

    char_count = (
        len(cookbook_block)
        + len(mdc_section)
        + len(service_memory)
        + len(java_api_sources)
        + len(examples)
        + len(existing_apis)
        + len(learned_hints)
        + len(invariants)
        + len(validation_checklist)
        + len(service_context)
    )
    logger.info(
        "impl_prompt_prefix service=%s tier=%s java_files=%d chars=%d invariants=%d checklist=%d svc_ctx=%d learned_hints=%d diff_signal=%s retrieval=%s",
        service,
        api_tier,
        java_api_file_count,
        char_count,
        len(invariants),
        len(validation_checklist),
        len(service_context),
        len(learned_hints),
        bool(diff_text or changed_files),
        _retrieval_used,
    )
    prefix = ImplPromptPrefix(
        cookbook_block=cookbook_block,
        mdc_section=mdc_section,
        service_memory=service_memory,
        java_api_sources=java_api_sources,
        examples=examples,
        existing_apis=existing_apis,
        learned_hints=learned_hints,
        invariants=invariants,
        validation_checklist=validation_checklist,
        service_context=service_context,
        char_count=char_count,
        java_api_tier=api_tier,
        java_api_file_count=java_api_file_count,
        retrieval_chunk_count=_retrieval_chunk_count,
        retrieval_avg_compile_weight=_retrieval_avg_weight,
    )

    # P-OPT-8: store in process-level cache (skip if compile_error made this repair-specific)
    if not compile_error:
        key = _cache_key(service, api_tier, diff_text, changed_files)
        _PREFIX_CACHE[key] = {"prefix": prefix, "ts": time.monotonic()}
        # Evict entries beyond 20 to bound memory; drop oldest first
        if len(_PREFIX_CACHE) > 20:
            oldest = min(_PREFIX_CACHE, key=lambda k: _PREFIX_CACHE[k]["ts"])
            del _PREFIX_CACHE[oldest]

    return prefix
