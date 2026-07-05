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
    load_impl_cookbook,
    load_java_api_sources,
    load_service_memory,
    mine_test_examples,
)
from .java_api_tier import ApiTier
from .impl_examples import CURATED_EXAMPLES, scan_api_classes

logger = logging.getLogger(__name__)

_MDC_SECTION_MAX = 4000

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
    service_memory = load_service_memory(service)
    existing_apis = scan_api_classes(service)
    mdc_section = _extract_mdc_section(global_context)

    # Phase 2: attempt retrieval-grounded context for cookbook, java_api, examples.
    # Falls back to existing file-based loading for any section where retrieval
    # is disabled or returns empty results.
    cookbook_block: str = ""
    java_api_sources: str = ""
    java_api_file_count: int = 0
    examples: str = ""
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
        )
        if _any_enabled:
            _query = (diff_text or "")[:600] or service
            _assembler = RetrievalContextAssembler(
                service=service, timeout_ms=_RC.timeout_ms()
            )
            _compile_errs = compile_error.splitlines()[:20] if compile_error else None
            _ctx = _assembler.assemble(_query, compile_errors=_compile_errs)

            if not _ctx.fallback_used and not _ctx.is_empty():
                _retrieval_used = True
                if _RC.is_enabled_for("cookbook") and _ctx.cookbook_chunks:
                    cookbook_block = _assembler.format_cookbook_section(_ctx)
                if _RC.is_enabled_for("java_api") and _ctx.java_api_chunks:
                    java_api_sources = _assembler.format_java_api_section(_ctx)
                    java_api_file_count = 0  # retrieval, not file-based
                if _RC.is_enabled_for("examples") and _ctx.example_chunks:
                    examples = _assembler.format_examples_section(_ctx)
                # Phase 4: capture retrieval confidence for RetrievalAwareLLMRouter
                _all_chunks = _ctx.cookbook_chunks + _ctx.java_api_chunks
                _retrieval_chunk_count = len(_all_chunks)
                if _all_chunks:
                    _weights = [c.get("compile_success_weight", 0.5) for c in _all_chunks]
                    _retrieval_avg_weight = sum(_weights) / len(_weights)
                logger.info(
                    "[impl_prefix] retrieval service=%s cookbook=%d java_api=%d examples=%d elapsed=%.0fms avg_weight=%.2f",
                    service,
                    len(_ctx.cookbook_chunks), len(_ctx.java_api_chunks),
                    len(_ctx.example_chunks), _ctx.retrieval_ms, _retrieval_avg_weight,
                )
    except Exception as _ret_exc:
        logger.debug("[impl_prefix] retrieval skipped: %s", _ret_exc)

    # Fill any section that retrieval didn't populate with file-based fallback.
    if not cookbook_block:
        cookbook = load_impl_cookbook(service=service)
        cookbook_block = cookbook if cookbook else "(cookbook not found — rely on framework patterns + examples below)"
    if not java_api_sources:
        java_api_sources = load_java_api_sources(
            service=service,
            tier=api_tier,
            compile_error=compile_error,
            diff_text=diff_text,
            changed_files=changed_files,
        )
        java_api_file_count = java_api_sources.count("=== com/")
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

    char_count = (
        len(cookbook_block)
        + len(mdc_section)
        + len(service_memory)
        + len(java_api_sources)
        + len(examples)
        + len(existing_apis)
        + len(learned_hints)
    )
    logger.info(
        "impl_prompt_prefix service=%s tier=%s java_files=%d chars=%d learned_hints=%d diff_signal=%s retrieval=%s",
        service,
        api_tier,
        java_api_file_count,
        char_count,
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
