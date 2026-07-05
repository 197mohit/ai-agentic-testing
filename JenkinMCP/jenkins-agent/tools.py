"""
Backward-compatible re-export facade.

The tools module has been split into:
  - tool_schemas.py     — Gemini function declarations
  - service_registry.py — service loading + lookup
  - cascade_rules.py    — reactive parameter derivation
  - dispatcher.py       — dispatch table + execute_tool

This file re-exports the public API so existing imports continue to work.
"""

from tool_schemas import FUNCTION_DECLARATIONS, get_gemini_tools  # noqa: F401
from service_registry import SERVICES  # noqa: F401
from cascade_rules import (  # noqa: F401
    build_cascade_rules,
    fill_reactive_params,
)
from dispatcher import build_dispatch, execute_tool  # noqa: F401
from regression import RegressionRunner, RegressionManager, REGRESSION_PIPELINE, REGRESSION_JOBS  # noqa: F401
