"""
Post-execution hooks — run after the pipeline reaches a terminal state.

Placeholder for future debug-request initiation when regression tests fail.
Solutioning in progress; hooks are no-ops but logged and artifact-friendly.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from ..core.run_state import load_artifact, save_artifact

logger = logging.getLogger(__name__)


def run_post_execution_hooks(
    *,
    run_id: str,
    jira_id: str,
    status: str = "completed",
) -> Dict[str, Any]:
    """
    Entry point for post-run actions (e.g. user-initiated debug on test failures).

    Currently a placeholder — persists a ``post_execution`` artifact when *run_id* is set.
    """
    regression = load_artifact(run_id, "regression") if run_id else {}
    deploy = load_artifact(run_id, "deployment") if run_id else {}

    suite_result = ""
    if isinstance(regression, dict):
        suite_result = str(regression.get("suite_result") or "")
    if not suite_result and isinstance(deploy, dict):
        suite_result = str(deploy.get("suite_result") or "")

    result: Dict[str, Any] = {
        "placeholder": True,
        "status": status,
        "jira_id": jira_id,
        "suite_result": suite_result or None,
        "debug_request": {
            "available": False,
            "message": (
                "Debug request initiation is not implemented yet. "
                "This hook will allow triggering a debug workflow after test execution."
            ),
        },
    }

    logger.info(
        "[%s] post_execution hook (placeholder) — jira=%s status=%s suite=%s",
        run_id[:8] if run_id else "—",
        jira_id,
        status,
        suite_result or "n/a",
    )

    if run_id:
        save_artifact(run_id, "post_execution", result)

    return result
