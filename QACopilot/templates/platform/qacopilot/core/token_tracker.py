"""Thread-local token accumulator — records LLM token usage per stage.

Usage pattern (BaseWorker handles this automatically):
    token_tracker.start(run_id, stage_name)
    payload = self.process(event)          # agents call LLM internally
    toks = token_tracker.flush()           # returns totals; resets accumulator

LLM providers call record() via the TokenCountingProxy in router.py.
No agent or provider needs to import this directly.

Phase 0 addition: ContextCompositionTracker records per-section token breakdown
for baseline KPI measurement. Agents call record_section() after each section
is assembled; flush_composition() writes the snapshot to SQLite.
"""
from __future__ import annotations

import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)

_local = threading.local()

# ── Phase 0: per-section context composition tracker ──────────────────────────

_CHAR_PER_TOKEN = 4  # same approximation as PromptBuilder


class ContextCompositionTracker:
    """Thread-local accumulator for per-section token breakdown.

    Agents call record_section() as they assemble each prompt section.
    flush() persists to SQLite (via state.record_context_composition) and resets.
    Zero impact on generation when not started — all methods are no-ops if
    start() was never called on this thread.
    """

    @staticmethod
    def start(run_id: str, stage: str) -> None:
        _local.ctx_run_id = run_id
        _local.ctx_stage = stage
        _local.ctx_sections: dict = {}

    @staticmethod
    def record_section(section: str, text: str) -> None:
        """Accumulate token estimate for a named section. Safe if start() was never called."""
        if not hasattr(_local, "ctx_sections"):
            return
        tokens = len(text) // _CHAR_PER_TOKEN
        _local.ctx_sections[section] = _local.ctx_sections.get(section, 0) + tokens

    @staticmethod
    def record_section_tokens(section: str, tokens: int) -> None:
        """Accumulate pre-counted tokens for a section."""
        if not hasattr(_local, "ctx_sections"):
            return
        _local.ctx_sections[section] = _local.ctx_sections.get(section, 0) + tokens

    @staticmethod
    def flush(
        compile_attempts: int = 0,
        compile_success: int = 0,
        repair_passes: int = 0,
        first_compile_success: bool = False,
        hallucination_flags: Optional[list] = None,
    ) -> dict:
        """Persist snapshot to SQLite and return the section breakdown dict."""
        sections = dict(getattr(_local, "ctx_sections", {}))
        run_id = getattr(_local, "ctx_run_id", None)
        stage = getattr(_local, "ctx_stage", None)

        # clear regardless of whether persistence succeeds
        for attr in ("ctx_run_id", "ctx_stage", "ctx_sections"):
            _local.__dict__.pop(attr, None)

        if run_id and sections:
            try:
                from ..orchestrator.state import record_context_composition
                record_context_composition(
                    run_id=run_id,
                    stage=stage or "unknown",
                    sections=sections,
                    compile_attempts=compile_attempts,
                    compile_success=compile_success,
                    repair_passes=repair_passes,
                    first_compile_success=first_compile_success,
                    hallucination_flags=hallucination_flags,
                )
            except Exception:
                pass  # never block generation on observability failure

        return sections

    @staticmethod
    def current_sections() -> dict:
        """Return accumulated sections so far (read-only, does not flush)."""
        return dict(getattr(_local, "ctx_sections", {}))

# P-OPT-7: log warnings when accumulated input tokens cross these thresholds per stage.
# These are soft limits — no generation is blocked. Values are per-stage, not per-run.
_WARN_INPUT_THRESHOLD = 50_000   # warn: stage is getting expensive
_ERROR_INPUT_THRESHOLD = 150_000  # error: likely prompt amplification bug


def start(run_id: str, stage: str) -> None:
    """Reset accumulator for this thread and set context for the upcoming stage."""
    _local.run_id = run_id
    _local.stage = stage
    _local.input_tokens = 0
    _local.output_tokens = 0
    _local._warned = False
    _local._errored = False


def record(input_tokens: int, output_tokens: int) -> None:
    """Add tokens from one LLM call. Called automatically by TokenCountingProxy."""
    if not hasattr(_local, "input_tokens"):
        return
    _local.input_tokens += max(0, input_tokens)
    _local.output_tokens += max(0, output_tokens)

    # P-OPT-7: emit threshold warnings once per stage to surface token amplification.
    total_in = _local.input_tokens
    stage = getattr(_local, "stage", "?")
    run_id = getattr(_local, "run_id", "?")
    if not getattr(_local, "_errored", False) and total_in >= _ERROR_INPUT_THRESHOLD:
        logger.error(
            "[token_budget] stage=%s run=%s input_tokens=%d ≥ %d — likely prompt amplification",
            stage, str(run_id)[:8] if run_id else "?", total_in, _ERROR_INPUT_THRESHOLD,
        )
        _local._errored = True
        _local._warned = True
    elif not getattr(_local, "_warned", False) and total_in >= _WARN_INPUT_THRESHOLD:
        logger.warning(
            "[token_budget] stage=%s run=%s input_tokens=%d ≥ %d — consider batching or context reduction",
            stage, str(run_id)[:8] if run_id else "?", total_in, _WARN_INPUT_THRESHOLD,
        )
        _local._warned = True


def flush() -> dict:
    """Return accumulated totals and reset. Safe to call even if start() was never called."""
    result = {
        "run_id": getattr(_local, "run_id", None),
        "stage": getattr(_local, "stage", None),
        "input_tokens": getattr(_local, "input_tokens", 0),
        "output_tokens": getattr(_local, "output_tokens", 0),
    }
    _local.__dict__.clear()
    return result
