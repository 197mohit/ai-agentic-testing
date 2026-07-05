"""Load configs/llm-routing.yaml and resolve chains / phase tiers."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any, Dict, List, Optional

from ..core.config import CONFIGS_DIR, _load_yaml

Tier = str  # haiku | sonnet | opus


def load_routing_config() -> Dict[str, Any]:
    return _load_yaml("llm-routing.yaml")


def get_execution_mode() -> str:
    return (
        os.environ.get("QACOPILOT_EXECUTION_MODE", "").strip().lower()
        or load_routing_config().get("execution_mode", "local_dev")
    )


def get_chain_name(override: Optional[str] = None, phase: Optional[str] = None) -> str:
    """Return the active chain name.

    Resolution order:
      1. override (CLI --llm or explicit chain_name arg)
      2. QACOPILOT_LLM_CHAIN env var (global override — bypasses per-phase config)
      3. CI mode → ci_chain
      4. phases.<phase>.chain in llm-routing.yaml (per-phase override)
      5. default_chain in llm-routing.yaml
    """
    if override:
        return override.strip().lower()
    env = os.environ.get("QACOPILOT_LLM_CHAIN", "").strip().lower()
    if env:
        return env
    cfg = load_routing_config()
    if get_execution_mode() == "ci":
        return cfg.get("ci_chain", "claude_only")
    # Per-phase chain override — lets compile_repair use cursor_first while other
    # phases stay on cursor_only, without touching the global env var.
    if phase:
        phase_cfg = get_phase_config(phase)
        phase_chain = phase_cfg.get("chain")
        if phase_chain:
            return phase_chain
    return cfg.get("default_chain", "cursor_first")


def get_provider_chain(chain_name: Optional[str] = None) -> List[str]:
    cfg = load_routing_config()
    name = chain_name or get_chain_name()
    chains = cfg.get("chains") or {}
    chain = chains.get(name)
    if not chain:
        raise ValueError(
            f"Unknown QACOPILOT_LLM_CHAIN '{name}'. "
            f"Valid: {', '.join(sorted(chains.keys()))}"
        )
    if get_execution_mode() == "ci":
        return [p for p in chain if p != "cursor_auto"]
    return list(chain)


def get_phase_config(phase: str) -> Dict[str, Any]:
    cfg = load_routing_config()
    phases = cfg.get("phases") or {}
    return phases.get(phase) or {"tier": "sonnet", "allow_opus": False}


def resolve_tier_for_phase(phase: str, requested_tier: Optional[Tier] = None) -> Tier:
    """Return effective tier; blocks opus unless phase is in opus_only_phases."""
    cfg = load_routing_config()
    opus_only = set(cfg.get("opus_only_phases") or [])
    phase_cfg = get_phase_config(phase)
    tier = (requested_tier or phase_cfg.get("tier") or "sonnet").lower()

    if tier == "opus":
        if phase in opus_only or phase_cfg.get("allow_opus"):
            return "opus"
        return "sonnet"
    if tier in ("haiku", "sonnet", "light", "medium", "heavy"):
        mapping = {
            "light": "haiku",
            "medium": "sonnet",
            "heavy": "opus",
        }
        mapped = mapping.get(tier, tier)
        if mapped == "opus" and phase not in opus_only:
            return "sonnet"
        return mapped if mapped in ("haiku", "sonnet", "opus") else "sonnet"
    return "sonnet"


@lru_cache(maxsize=8)
def tier_to_task_tier(tier: Tier) -> str:
    """Map routing tier to legacy router TaskTier."""
    return {"haiku": "light", "sonnet": "medium", "opus": "heavy"}.get(tier, "medium")
