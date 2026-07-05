"""
Tool dispatch table and execution logic.

Maps tool names to callables and handles result serialization,
guardrail errors, and generic exceptions.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from config import SafetyConfig
from jenkins_client import JenkinsClient
from guardrails import Guardrails, GuardrailError
from cascade_rules import build_cascade_rules
from actions import JenkinsActions
from service_registry import lookup_service, list_services
from regression import RegressionManager

logger = logging.getLogger(__name__)


def build_dispatch(
    client: JenkinsClient,
    guardrails: Guardrails,
    safety_cfg: SafetyConfig | None = None,
) -> dict[str, Any]:
    """
    Return a mapping of tool-name -> callable(args_dict) -> result.
    Write operations go through JenkinsActions (guardrails + cascade).
    """
    cascade_rules = build_cascade_rules(
        safety_cfg.aws_account_id if safety_cfg else ""
    )
    actions = JenkinsActions(client, guardrails, cascade_rules)

    # Non-blocking: start() returns immediately with run_id; agent polls get_status().
    regression_manager = RegressionManager(client, cascade_rules)

    def _run_regression(args: dict) -> dict:
        profile = args["profile"]
        branch = args["branch"]
        guardrails.authorize_trigger(
            f"REGRESSION:{profile}", {"profile": profile, "branch": branch}
        )
        return regression_manager.start(profile, branch)

    return {
        "list_jobs": lambda _: client.list_jobs(),
        "get_job_info": lambda a: client.get_job_info(a["job_name"]),
        "get_build_status": lambda a: client.get_build_status(
            a["job_name"], a["build_number"]
        ),
        "get_console_log": lambda a: client.get_console_log(
            a["job_name"], a["build_number"]
        ),
        "get_build_params": lambda a: client.get_build_params(
            a["job_name"], a["build_number"]
        ),
        "find_builds_by_param": lambda a: client.find_builds_by_param(
            a["job_name"], a["param_name"], a["param_value"]
        ),
        "get_queue_info": lambda _: client.get_queue_info(),
        "get_job_parameters": lambda a: client.get_job_parameters(a["job_name"]),
        "trigger_build": lambda a: actions.trigger_build(
            a["job_name"], a.get("params") or {}
        ),
        "abort_build": lambda a: actions.abort_build(
            a["job_name"], a["build_number"]
        ),
        "lookup_service": lookup_service,
        "list_services": list_services,
        "run_regression": _run_regression,
        "get_regression_status": lambda a: regression_manager.get_status(a["run_id"]),
    }


def execute_tool(
    dispatch: dict[str, Any],
    tool_name: str,
    args: dict,
) -> dict:
    """
    Execute a tool with the parsed argument dict from Gemini's
    function call and return the result as a dict.
    """
    if tool_name not in dispatch:
        logger.error("Unknown tool requested: %s", tool_name)
        return {"error": f"Unknown tool: {tool_name}"}

    try:
        result = dispatch[tool_name](args)
        if isinstance(result, str):
            return {"output": result}
        serialized = json.loads(json.dumps(result, default=str))
        if isinstance(serialized, list):
            return {"items": serialized, "count": len(serialized)}
        return serialized
    except GuardrailError as exc:
        logger.warning("Guardrail blocked %s: %s", tool_name, exc)
        return {"error": f"Guardrail blocked: {exc}"}
    except Exception as exc:
        logger.error("Tool %s failed: %s", tool_name, exc, exc_info=True)
        return {"error": f"{type(exc).__name__}: {exc}"}
