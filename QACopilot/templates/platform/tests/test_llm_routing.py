"""Unit tests for LLM routing config (no live API calls)."""
from __future__ import annotations

import os

import pytest


def test_resolve_tier_blocks_opus_outside_allowlist():
    from qacopilot.llm.routing_config import resolve_tier_for_phase

    assert resolve_tier_for_phase("context_test_plan") == "sonnet"
    assert resolve_tier_for_phase("context_test_plan", "opus") == "sonnet"
    assert resolve_tier_for_phase("adaptive_learning_governance") == "opus"


def test_ci_mode_uses_claude_only_chain():
    from qacopilot.llm.routing_config import get_chain_name, get_provider_chain

    os.environ["QACOPILOT_EXECUTION_MODE"] = "ci"
    try:
        assert get_chain_name() == "claude_only"
        chain = get_provider_chain()
        assert "cursor_auto" not in chain
    finally:
        os.environ.pop("QACOPILOT_EXECUTION_MODE", None)


def test_chain_name_env_override():
    from qacopilot.llm.routing_config import get_chain_name

    os.environ["QACOPILOT_LLM_CHAIN"] = "claude_only"
    try:
        assert get_chain_name() == "claude_only"
    finally:
        os.environ.pop("QACOPILOT_LLM_CHAIN", None)


def test_cursor_only_chain():
    from qacopilot.llm.routing_config import get_provider_chain

    os.environ["QACOPILOT_LLM_CHAIN"] = "cursor_only"
    os.environ["QACOPILOT_EXECUTION_MODE"] = "local_dev"
    try:
        assert get_provider_chain() == ["cursor_auto"]
    finally:
        os.environ.pop("QACOPILOT_LLM_CHAIN", None)
        os.environ.pop("QACOPILOT_EXECUTION_MODE", None)
