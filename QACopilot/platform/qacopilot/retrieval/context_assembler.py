"""Phase 2: RetrievalContextAssembler — budget-managed retrieval-grounded context.

Replaces whole-file dumps (cookbook.md ~3000 tok, java API ~8000 tok) with
semantically relevant chunks (~500-1500 tok total) for each generation call.

Falls back transparently to the existing file-based path when:
  - ES is not available
  - Retrieval times out or raises any exception
  - All section retrievals return empty results

Callers never need try/except — all errors produce fallback_used=True.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .config import RetrievalConfig
from . import retriever

logger = logging.getLogger(__name__)

_CHAR_PER_TOKEN = 4


@dataclass
class RetrievedContext:
    """All chunk sets from one parallel retrieval round."""

    cookbook_chunks: List[Dict] = field(default_factory=list)
    java_api_chunks: List[Dict] = field(default_factory=list)
    example_chunks: List[Dict] = field(default_factory=list)
    service_code_chunks: List[Dict] = field(default_factory=list)
    provider_chunks: List[Dict] = field(default_factory=list)
    forbidden_chunks: List[Dict] = field(default_factory=list)
    retrieval_ms: float = 0.0
    fallback_used: bool = False

    def is_empty(self) -> bool:
        return not (
            self.cookbook_chunks or self.java_api_chunks or self.example_chunks
            or self.service_code_chunks
        )

    def total_chunks(self) -> int:
        return (
            len(self.cookbook_chunks)
            + len(self.java_api_chunks)
            + len(self.example_chunks)
            + len(self.service_code_chunks)
            + len(self.provider_chunks)
            + len(self.forbidden_chunks)
        )


class RetrievalContextAssembler:
    """
    Orchestrates parallel retrieval and formats results into prompt sections.

    Usage::

        assembler = RetrievalContextAssembler(service="merchant-status", provider="upi")
        ctx = assembler.assemble(query_text="UPI payment flow refund test")
        if not ctx.fallback_used and not ctx.is_empty():
            cookbook_block = assembler.format_cookbook_section(ctx)
            java_api_block = assembler.format_java_api_section(ctx)
        else:
            # fall back to existing file-based loading
    """

    # Per-section token budgets (tighter than full-file — chunks are pre-filtered).
    SECTION_BUDGETS: Dict[str, int] = {
        "cookbook":  2000,   # ~6-8 chunks × 250 tokens
        "java_api":  1500,   # ~8-10 method contracts × 150 tokens
        "examples":  1500,   # 3 compile-verified examples × ~500 tokens
        "service_code": 2000,  # ~5 microservice method bodies
        "forbidden":  400,   # compact forbidden pattern list
        "provider":   800,   # provider behavioral chunks
    }

    def __init__(
        self,
        service: str,
        provider: str = "",
        timeout_ms: Optional[int] = None,
    ) -> None:
        self.service = service
        self.provider = provider
        self.timeout_ms = timeout_ms or RetrievalConfig.timeout_ms()

    def assemble(
        self,
        query_text: str,
        compile_errors: Optional[List[str]] = None,
        test_type: str = "",
    ) -> RetrievedContext:
        """
        Run parallel retrieval for all section types.

        Checks the process-level prefetch cache first (populated by
        RetrievalEnrichmentWorker when it ran ahead of this call).
        Falls back to inline ES retrieval on cache miss.

        Returns populated RetrievedContext on success or a context with
        fallback_used=True when ES is unavailable or retrieval fails.
        """
        # Phase 5: check prefetch cache — RetrievalEnrichmentWorker may have
        # already assembled this context while QAWorker was starting up.
        if not compile_errors:  # pre-fetched context is not repair-specific
            try:
                from .prefetch_cache import get as _cache_get
                cached = _cache_get(self.service, query_text)
                if cached is not None:
                    logger.debug(
                        "[assembler] prefetch hit service=%s chunks=%d",
                        self.service, cached.total_chunks(),
                    )
                    return cached
            except Exception:
                pass

        from .es_client import is_available

        if not is_available():
            return RetrievedContext(fallback_used=True)

        t0 = time.monotonic()
        try:
            raw = retriever.assemble_retrieval_context(
                query_text=query_text,
                service=self.service,
                provider=self.provider,
                compile_errors=compile_errors,
                test_type=test_type,
                timeout_ms=self.timeout_ms,
            )
        except Exception as exc:
            logger.debug("[assembler] retrieval failed: %s", exc)
            return RetrievedContext(fallback_used=True)

        elapsed_ms = (time.monotonic() - t0) * 1000

        cookbook = raw.get("cookbook") or []
        java_api = raw.get("java_api") or []
        examples = raw.get("examples") or []
        service_code = raw.get("service_code") or []
        provider = raw.get("provider") or []
        forbidden = raw.get("forbidden") or []

        is_empty = not (cookbook or java_api or examples or service_code)
        ctx = RetrievedContext(
            cookbook_chunks=cookbook,
            java_api_chunks=java_api,
            example_chunks=examples,
            service_code_chunks=service_code,
            provider_chunks=provider,
            forbidden_chunks=forbidden,
            retrieval_ms=elapsed_ms,
            fallback_used=is_empty,
        )
        logger.debug(
            "[assembler] service=%s cookbook=%d java_api=%d examples=%d service_code=%d provider=%d elapsed=%.0fms",
            self.service,
            len(cookbook), len(java_api), len(examples), len(service_code), len(provider), elapsed_ms,
        )
        return ctx

    def assemble_for_phase(
        self,
        phase: str,
        query_text: str,
        compile_errors: Optional[List[str]] = None,
        test_type: str = "",
    ) -> RetrievedContext:
        """Phase 8: Phase-specific retrieval routing.

        Routes different ES queries per phase to avoid wasting token budget on
        sections the phase never uses.

        phase="qa_plan"       — retrieves cookbook + provider only.
                                Skips java_api + examples (never in QA plan sections list).
        phase="scaffold"      — retrieves all (cookbook + java_api + examples + forbidden).
                                impl_prompt_prefix.py has file-based fallback for each.
        phase="compile_repair"— same as scaffold but compile_errors passed for targeted lookup.

        Falls back to assemble() behaviour on any unknown phase value.
        Never raises — all errors return fallback_used=True.
        """
        if phase == "qa_plan":
            # QA plan does not inject java_api or example chunks — skip their retrieval.
            # Saves two ES queries (~50-100 ms) without changing the output.
            from .es_client import is_available
            if not is_available():
                return RetrievedContext(fallback_used=True)
            try:
                raw = retriever.assemble_retrieval_context(
                    query_text=query_text,
                    service=self.service,
                    provider=self.provider,
                    compile_errors=None,
                    test_type=test_type,
                    timeout_ms=self.timeout_ms,
                )
            except Exception as exc:
                logger.debug("[assembler/qa_plan] retrieval failed: %s", exc)
                return RetrievedContext(fallback_used=True)

            cookbook  = raw.get("cookbook")  or []
            provider  = raw.get("provider")  or []
            forbidden = raw.get("forbidden") or []
            is_empty  = not cookbook
            return RetrievedContext(
                cookbook_chunks=cookbook,
                java_api_chunks=[],    # intentionally empty — QA plan does not use
                example_chunks=[],     # intentionally empty — QA plan does not use
                provider_chunks=provider,
                forbidden_chunks=forbidden,
                fallback_used=is_empty,
            )

        if phase in ("scaffold", "compile_repair"):
            # Scaffold needs all sections — delegate to standard assemble().
            return self.assemble(
                query_text=query_text,
                compile_errors=compile_errors,
                test_type=test_type,
            )

        # Unknown phase — safe fallback to full assemble()
        logger.warning("[assembler] unknown phase=%r — falling back to assemble()", phase)
        return self.assemble(query_text=query_text, compile_errors=compile_errors, test_type=test_type)

    # ── Section formatters ────────────────────────────────────────────────────

    def format_cookbook_section(self, ctx: RetrievedContext) -> str:
        """Format retrieved cookbook chunks into a budget-capped prompt section."""
        if not ctx.cookbook_chunks:
            return ""

        budget_chars = self.SECTION_BUDGETS["cookbook"] * _CHAR_PER_TOKEN
        lines: List[str] = [
            f"### RETRIEVED COOKBOOK PATTERNS (service={self.service})",
            "Use ONLY the patterns shown — they are compile-verified for this service.\n",
        ]
        total_chars = sum(len(l) for l in lines)

        for i, chunk in enumerate(ctx.cookbook_chunks):
            title = chunk.get("title") or f"Pattern {i + 1}"
            content = chunk.get("content") or ""
            chunk_type = chunk.get("chunk_type") or ""

            header = f"#### {title}"
            if chunk_type:
                header += f" [{chunk_type}]"
            entry = f"{header}\n{content}\n"

            if total_chars + len(entry) > budget_chars:
                break
            lines.append(entry)
            total_chars += len(entry)

        return "\n".join(lines)

    def format_java_api_section(self, ctx: RetrievedContext) -> str:
        """Format retrieved Java API chunks as compact method-contract reference."""
        if not ctx.java_api_chunks:
            return ""

        budget_chars = self.SECTION_BUDGETS["java_api"] * _CHAR_PER_TOKEN
        lines: List[str] = [
            "### RETRIEVED JAVA API CONTRACTS",
            "Use EXACTLY these method signatures — they exist in the classpath.\n",
        ]
        total_chars = sum(len(l) for l in lines)

        for chunk in ctx.java_api_chunks:
            sig = chunk.get("method_signature") or ""
            if not sig:
                continue
            desc = chunk.get("description") or ""
            imports = ", ".join(chunk.get("imports_required") or [])
            java_class = chunk.get("java_class") or ""

            parts: List[str] = []
            if java_class:
                parts.append(f"  // class: {java_class}")
            parts.append(f"  {sig}")
            if desc:
                parts.append(f"    // {desc}")
            if imports:
                parts.append(f"    // imports: {imports}")
            parts.append("")
            entry = "\n".join(parts)

            if total_chars + len(entry) > budget_chars:
                break
            lines.append(entry)
            total_chars += len(entry)

        return "\n".join(lines)

    def format_examples_section(self, ctx: RetrievedContext) -> str:
        """Format retrieved compile-verified example test methods."""
        if not ctx.example_chunks:
            return ""

        budget_chars = self.SECTION_BUDGETS["examples"] * _CHAR_PER_TOKEN
        lines: List[str] = [
            "### RETRIEVED EXAMPLE TESTS (compile-verified — match their patterns)",
            "DO NOT copy verbatim. Use structure, imports, and assertion style as reference.\n",
        ]
        total_chars = sum(len(l) for l in lines)

        for chunk in ctx.example_chunks:
            content = chunk.get("content") or ""
            source = chunk.get("source_file") or ""
            entry = f"// from: {source}\n{content}\n" if source else f"{content}\n"

            if total_chars + len(entry) > budget_chars:
                break
            lines.append(entry)
            total_chars += len(entry)

        return "\n".join(lines)

    def format_provider_section(self, ctx: RetrievedContext) -> str:
        """Format provider behavioral chunks."""
        if not ctx.provider_chunks:
            return ""

        budget_chars = self.SECTION_BUDGETS["provider"] * _CHAR_PER_TOKEN
        lines: List[str] = [f"### PROVIDER BEHAVIOR ({self.provider})\n"]
        total_chars = len(lines[0])

        for chunk in ctx.provider_chunks:
            title = chunk.get("title") or ""
            content = chunk.get("content") or ""
            entry = f"#### {title}\n{content}\n" if title else f"{content}\n"

            if total_chars + len(entry) > budget_chars:
                break
            lines.append(entry)
            total_chars += len(entry)

        return "\n".join(lines)

    def format_service_code_section(self, ctx: RetrievedContext) -> str:
        """Format retrieved microservice method bodies (Phase 2)."""
        if not ctx.service_code_chunks:
            return ""

        budget_chars = self.SECTION_BUDGETS["service_code"] * _CHAR_PER_TOKEN
        lines: List[str] = [
            f"### RETRIEVED SERVICE CODE — {self.service} (microservice implementation)",
            "Use to understand business logic, fields, and response shapes.",
            "⚠️  DO NOT import these classes in test code — use automation wrappers from java_api above.\n",
        ]
        total_chars = sum(len(l) for l in lines)

        for chunk in ctx.service_code_chunks:
            cls = chunk.get("class_name") or "?"
            method = chunk.get("method_name") or "?"
            src = chunk.get("source_file_path") or ""
            content = chunk.get("content") or ""
            header = f"#### {cls}.{method}"
            if src:
                header += f" [{src}]"
            entry = f"{header}\n{content}\n"

            if total_chars + len(entry) > budget_chars:
                break
            lines.append(entry)
            total_chars += len(entry)

        return "\n".join(lines)

    def format_forbidden_section(self, ctx: RetrievedContext) -> str:
        """Format forbidden patterns as a compact bullet list (always full, small set)."""
        if not ctx.forbidden_chunks:
            return ""

        lines: List[str] = ["### FORBIDDEN PATTERNS (DO NOT use in generated code)\n"]
        for chunk in ctx.forbidden_chunks[:20]:
            title = chunk.get("title") or ""
            content = (chunk.get("content") or "")[:200]
            if title:
                lines.append(f"- **{title}**: {content}")
            elif content:
                lines.append(f"- {content}")

        return "\n".join(lines)
