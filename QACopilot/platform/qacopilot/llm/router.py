"""LLM provider resolution — phase routing, provider chains, legacy tier API."""
from __future__ import annotations

import logging
import os
import threading
from typing import Dict, Literal, Optional

_llm_cap = max(1, int(os.environ.get("LLM_MAX_CONCURRENCY", "5")))
_LLM_SEMAPHORE = threading.BoundedSemaphore(_llm_cap)

from ..core.config import get_default_llm_provider, get_provider_config
from .base import LLMProvider, LLMResponse

logger = logging.getLogger(__name__)

TaskTier = Literal["heavy", "medium", "light"]


class _TokenCountingProxy(LLMProvider):
    """Records token usage via thread-local tracker after each call."""

    def __init__(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.provider_name = inner.provider_name
        self.default_model = getattr(inner, "default_model", "")

    def complete(self, prompt: str, system=None, max_tokens: int = 8192) -> LLMResponse:
        with _LLM_SEMAPHORE:
            resp = self._inner.complete(prompt, system, max_tokens)
        try:
            from ..core.token_tracker import record as _record

            _record(resp.input_tokens, resp.output_tokens)
        except Exception:
            pass
        return resp


def _has_key(provider_name: str) -> bool:
    if provider_name == "claude" or provider_name == "claude_api":
        return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
    if provider_name == "openai":
        return bool(os.environ.get("OPENAI_API_KEY", "").strip())
    if provider_name == "gemini":
        return bool(os.environ.get("GEMINI_API_KEY", "").strip())
    return True


def _resolve_claudecode_model(cfg: dict, task_tier: Optional[TaskTier]) -> Optional[str]:
    if task_tier:
        tier_model = cfg.get("models", {}).get(task_tier)
        if tier_model:
            return tier_model
    return cfg.get("model")


def _legacy_provider_name(override: Optional[str]) -> str:
    return override or get_default_llm_provider()


def _build_provider_for_slot(
    slot: str,
    tier: str,
    cli_override: Optional[str],
) -> LLMProvider:
    """
    Instantiate one provider from a chain slot id.

    Slots: cursor_auto, claudecode_sonnet, claudecode_haiku, claude_api, openai, gemini, ollama
    Legacy: claudecode, claude map to tier from phase.
    """
    from .routing_config import tier_to_task_tier

    task_tier: TaskTier = tier_to_task_tier(tier)  # type: ignore[assignment]

    # cli_override takes priority over cursor_auto: when the user explicitly picks
    # a non-cursor provider (e.g. --llm claude), skip cursor_auto and use the override.
    # This ensures --llm claude actually uses Claude for testcase_generation instead
    # of falling through to Cursor (which ignores cli_override for the cursor_auto slot).
    if slot == "cursor_auto":
        if cli_override and cli_override not in ("cursor_auto", "cursor"):
            # Recurse with the override as the slot so the correct provider is built.
            return _build_provider_for_slot(cli_override, tier, cli_override)
        from .cursor_auto_provider import CursorAutoProvider

        return _TokenCountingProxy(CursorAutoProvider())

    if slot in ("claudecode", "claudecode_sonnet", "claudecode_haiku"):
        cfg = get_provider_config("claudecode")
        if slot == "claudecode_haiku":
            task_tier = "light"
        elif slot == "claudecode_sonnet":
            task_tier = "medium"
        elif slot == "claudecode":
            pass  # use phase tier
        model = _resolve_claudecode_model(cfg, task_tier)
        from .claudecode_provider import ClaudeCodeProvider

        return _TokenCountingProxy(ClaudeCodeProvider(model=model))

    if slot in ("claude", "claude_api"):
        if not _has_key("claude"):
            from .offline_provider import OfflineProvider

            return OfflineProvider(reason="missing ANTHROPIC_API_KEY")
        cfg = get_provider_config("claude")
        model = cfg.get("model")
        from .claude_provider import ClaudeProvider

        return _TokenCountingProxy(ClaudeProvider(model=model))

    if slot == "openai":
        if not _has_key("openai"):
            from .offline_provider import OfflineProvider

            return OfflineProvider(reason="missing OPENAI_API_KEY")
        from .openai_provider import OpenAIProvider

        return _TokenCountingProxy(OpenAIProvider(model=get_provider_config("openai").get("model")))

    if slot == "gemini":
        if not _has_key("gemini"):
            from .offline_provider import OfflineProvider

            return OfflineProvider(reason="missing GEMINI_API_KEY")
        from .gemini_provider import GeminiProvider

        return _TokenCountingProxy(GeminiProvider(model=get_provider_config("gemini").get("model")))

    if slot == "ollama":
        cfg = get_provider_config("ollama")
        from .ollama_provider import OllamaProvider

        return _TokenCountingProxy(
            OllamaProvider(model=cfg.get("model"), host=cfg.get("host", "http://localhost:11434"))
        )

    # CLI override as direct provider name (backward compat)
    if cli_override and slot == cli_override:
        return get_provider(cli_override, task_tier=task_tier)

    raise ValueError(f"Unknown provider chain slot: {slot}")


def get_provider(
    override: Optional[str] = None,
    task_tier: Optional[TaskTier] = None,
) -> LLMProvider:
    """Legacy: single provider, no chain fallback."""
    provider_name = _legacy_provider_name(override)
    cfg = get_provider_config(provider_name)

    if not _has_key(provider_name) and provider_name in {"claude", "openai", "gemini"}:
        from .offline_provider import OfflineProvider

        return OfflineProvider(reason=f"missing {provider_name} API key in environment/.env")

    if provider_name == "claudecode":
        model = _resolve_claudecode_model(cfg, task_tier)
        from .claudecode_provider import ClaudeCodeProvider

        return _TokenCountingProxy(ClaudeCodeProvider(model=model))

    model = cfg.get("model")

    if provider_name == "claude":
        from .claude_provider import ClaudeProvider

        return _TokenCountingProxy(ClaudeProvider(model=model))

    if provider_name == "openai":
        from .openai_provider import OpenAIProvider

        return _TokenCountingProxy(OpenAIProvider(model=model))

    if provider_name == "gemini":
        from .gemini_provider import GeminiProvider

        return _TokenCountingProxy(GeminiProvider(model=model))

    if provider_name == "ollama":
        host = cfg.get("host", "http://localhost:11434")
        from .ollama_provider import OllamaProvider

        return _TokenCountingProxy(OllamaProvider(model=model, host=host))

    if provider_name == "cursor_auto":
        from .cursor_auto_provider import CursorAutoProvider

        return _TokenCountingProxy(CursorAutoProvider())

    raise ValueError(
        f"Unknown LLM provider: '{provider_name}'. "
        "Valid options: claudecode, claude, openai, gemini, ollama, cursor_auto"
    )


def llm_complete(
    phase: str,
    prompt: str,
    system: Optional[str] = None,
    max_tokens: int = 8192,
    llm_override: Optional[str] = None,
) -> LLMResponse:
    """
    Preferred entry: run phase through provider chain (configs/llm-routing.yaml).

    Set QACOPILOT_LLM_CHAIN=cursor_only|cursor_first|claude_only (default: cursor_only).
    Set QACOPILOT_EXECUTION_MODE=ci|local_dev (ci forces claude_only).
    Per-phase override: compile_repair always uses cursor_first (configs/llm-routing.yaml).
    """
    from .chain_executor import complete_with_chain

    return complete_with_chain(
        phase=phase,
        prompt=prompt,
        system=system,
        max_tokens=max_tokens,
        llm_override=llm_override,
    )


def get_provider_with_retrieval_signal(
    override: Optional[str],
    task_tier: TaskTier,
    retrieval_chunk_count: int = 0,
    retrieval_avg_compile_weight: float = 0.0,
    phase: str = "testcase_generation",
) -> LLMProvider:
    """
    Retrieval-aware tier downgrade, then returns a provider for direct .complete() calls.

    For chain fallback, use llm_complete(phase, ...) instead.
    """
    high_confidence = (
        retrieval_chunk_count >= 4 and retrieval_avg_compile_weight > 0.65
    )
    effective_tier: TaskTier = task_tier
    if high_confidence:
        tier_map: Dict[str, TaskTier] = {"heavy": "medium", "medium": "light"}
        effective_tier = tier_map.get(task_tier, task_tier)  # type: ignore[assignment]
        if effective_tier != task_tier:
            logger.debug(
                "retrieval_router: %s→%s (chunks=%d avg_weight=%.2f)",
                task_tier,
                effective_tier,
                retrieval_chunk_count,
                retrieval_avg_compile_weight,
            )
    from .routing_config import resolve_tier_for_phase, tier_to_task_tier

    tier = resolve_tier_for_phase(phase, tier_to_task_tier(effective_tier))
    # Use first provider in chain as legacy behavior when agents call .complete() directly
    from .routing_config import get_provider_chain

    chain = get_provider_chain()
    return _build_provider_for_slot(chain[0], tier, override)


class _ChainedLLMProxy(LLMProvider):
    """Wraps llm_complete for agents that expect a provider object."""

    def __init__(
        self,
        phase: str,
        llm_override: Optional[str] = None,
        max_tokens: int = 8192,
    ) -> None:
        self._phase = phase
        self._override = llm_override
        self._max_tokens = max_tokens
        self.provider_name = "chain"
        self.default_model = ""

    def complete(self, prompt: str, system=None, max_tokens: int = 8192) -> LLMResponse:
        return llm_complete(
            self._phase,
            prompt,
            system=system,
            max_tokens=max_tokens or self._max_tokens,
            llm_override=self._override,
        )


def get_provider_for_phase(
    phase: str,
    llm_override: Optional[str] = None,
    task_tier: Optional[TaskTier] = None,
) -> LLMProvider:
    """Return a provider proxy that executes via the configured chain for this phase."""
    from .routing_config import resolve_tier_for_phase, tier_to_task_tier

    if task_tier:
        resolve_tier_for_phase(phase, tier_to_task_tier(task_tier))
    return _ChainedLLMProxy(phase, llm_override=llm_override)
