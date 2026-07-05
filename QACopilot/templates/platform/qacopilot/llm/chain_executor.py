"""Provider-chain execution with fallback and observability."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .base import LLMResponse
from .errors import (
    ProviderChainExhausted,
    ProviderError,
    classify_exception,
    is_fallback_eligible,
)
from .routing_config import (
    get_chain_name,
    get_provider_chain,
    load_routing_config,
    resolve_tier_for_phase,
    tier_to_task_tier,
)

logger = logging.logging.getLogger(__name__) if False else logging.getLogger(__name__)

# Last routing decision per thread (for agents / metrics)
_local = threading.local()


@dataclass
class RoutingDecision:
    phase: str
    chain_name: str
    provider_chain: List[str] = field(default_factory=list)
    selected_provider: str = ""
    selected_model: str = ""
    tier: str = ""
    fallbacks: List[Dict[str, str]] = field(default_factory=list)


def get_last_routing_decision() -> Optional[RoutingDecision]:
    return getattr(_local, "decision", None)


def _log_fallback(enabled: bool, phase: str, from_p: str, to_p: str, reason: str) -> None:
    if enabled:
        logger.warning(
            "[llm_routing] phase=%s fallback %s → %s: %s",
            phase,
            from_p,
            to_p or "END",
            reason[:200],
        )


def _instantiate_provider(chain_id: str, tier: str, cli_override: Optional[str]):
    """Build a concrete LLMProvider for a chain slot."""
    from .router import _build_provider_for_slot

    return _build_provider_for_slot(chain_id, tier, cli_override)


def complete_with_chain(
    phase: str,
    prompt: str,
    system: Optional[str] = None,
    max_tokens: int = 8192,
    llm_override: Optional[str] = None,
    chain_name: Optional[str] = None,
) -> LLMResponse:
    """
    Try each provider in the configured chain until one succeeds.

    Records RoutingDecision on the current thread for observability.
    """
    cfg = load_routing_config()
    obs = cfg.get("observability") or {}
    log_fallback = bool(obs.get("log_fallback", True))
    log_selection = bool(obs.get("log_selection", True))

    tier = resolve_tier_for_phase(phase)
    cname = chain_name or get_chain_name(phase=phase)
    chain = get_provider_chain(cname)

    decision = RoutingDecision(
        phase=phase,
        chain_name=cname,
        provider_chain=list(chain),
        tier=tier,
    )
    attempts: List[Dict[str, str]] = []

    last_err: Optional[ProviderError] = None
    prev_slot = ""

    for slot in chain:
        try:
            provider = _instantiate_provider(slot, tier, llm_override)
            resp = provider.complete(prompt, system=system, max_tokens=max_tokens)
            decision.selected_provider = resp.provider or slot
            decision.selected_model = resp.model or ""
            decision.fallbacks = decision.fallbacks  # noqa — keep prior fallbacks
            _local.decision = decision
            if log_selection:
                logger.info(
                    "[llm_routing] phase=%s chain=%s selected=%s model=%s tier=%s",
                    phase,
                    cname,
                    decision.selected_provider,
                    decision.selected_model,
                    tier,
                )
            return resp
        except Exception as exc:
            classified = (
                exc
                if isinstance(exc, ProviderError)
                else classify_exception(exc, slot)
            )
            last_err = classified
            attempts.append({"provider": slot, "error": str(classified)[:300]})
            decision.fallbacks.append({"from": slot, "error": str(classified)[:200]})
            _log_fallback(log_fallback, phase, prev_slot or slot, "", str(classified))
            if is_fallback_eligible(classified):
                prev_slot = slot
                continue
            # Non-fallback fatal for this slot — still try next unless it's a hard ProviderError
            if not isinstance(classified, ProviderError):
                prev_slot = slot
                continue
            prev_slot = slot
            continue

    _local.decision = decision
    raise ProviderChainExhausted(
        f"All providers failed for phase={phase} chain={cname}: {last_err}",
        attempts=attempts,
    ) from last_err
