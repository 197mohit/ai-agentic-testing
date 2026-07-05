"""Shared TA doc stage — invoked after Jira validation (non-fatal on failure)."""
from __future__ import annotations

import logging
from typing import Any, Optional

from ..core.run_state import load_artifact, save_artifact
from ..integrations.ta_doc_client import generate_ta_doc

logger = logging.getLogger(__name__)


def trigger_ta_doc_generation(
    jira_id: str,
    *,
    run_id: Optional[str] = None,
    log_run_id: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """
    Generate TA doc for *jira_id* and persist ``ta_doc`` artifact when *run_id* is set.

    Skips when a prior successful artifact exists unless *force* is True.
    """
    prefix = f"[{log_run_id}] " if log_run_id else ""

    if run_id and not force:
        existing = load_artifact(run_id, "ta_doc")
        if existing and existing.get("success"):
            logger.info("%sTA doc already generated — skipping", prefix)
            return existing

    result = generate_ta_doc(jira_id)
    result["jira_key"] = jira_id

    if run_id:
        save_artifact(run_id, "ta_doc", result)

    if result.get("success"):
        logger.info("%sTA doc generation succeeded for %s", prefix, jira_id)
    elif result.get("skipped"):
        logger.info("%sTA doc skipped for %s — %s", prefix, jira_id, result.get("reason", ""))
    else:
        logger.warning(
            "%sTA doc generation failed for %s (non-fatal): %s — retry later via TA API",
            prefix,
            jira_id,
            result.get("error", "unknown error"),
        )

    return result
