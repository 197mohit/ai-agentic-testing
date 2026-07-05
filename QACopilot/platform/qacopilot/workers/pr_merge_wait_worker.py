"""PRMergeWaitWorker — blocks deployment until the scaffold-raised PR is merged.

Sits between ScaffoldWorker (scaffold.done) and JenkinsWorker (pr.merged).

Pipeline position:
  ScaffoldWorker → [scaffold.done] → PRMergeWaitWorker → [pr.merged] → JenkinsWorker

Flow:
  1. If scaffold was skipped (no pr_url) → pass through immediately (no PR to wait for).
  2. Poll Bitbucket every POLL_INTERVAL_S seconds until PR state = MERGED.
  3. On MERGED  → post "[Codion] PR Merged — Starting Deployment" comment to Jira
               → emit payload to pr.merged topic.
  4. On DECLINED → raise RuntimeError (deployment blocked; run marked failed).
  5. On timeout (24 h) → raise RuntimeError (run marked failed).

Kafka:
  topic_in  = qacopilot.scaffold.done
  topic_out = qacopilot.pr.merged
  group_key = pr_merge_wait

max.poll.interval.ms is set to 86400000 (24 h) in kafka.yaml because a PR
review + merge can take many hours.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

from ..core.bitbucket_client import get_pr_state
from ..core.jira_client import JiraClient
from ..core.kafka_config import get_topic
from ..events.schema import QACopilotEvent
from .base_worker import BaseWorker

logger = logging.getLogger(__name__)

# How often to poll Bitbucket for PR state (seconds)
_POLL_INTERVAL_S: int = 60

# Maximum time to wait for a PR merge before giving up (24 hours)
_MAX_WAIT_S: int = 24 * 60 * 60

# Log a "still waiting" message every N polls to avoid log spam
_LOG_EVERY_N_POLLS: int = 30  # every ~30 minutes


class PRMergeWaitWorker(BaseWorker):
    """
    Polls Bitbucket until the automation PR raised by ScaffoldWorker is merged,
    then emits to pr.merged so JenkinsWorker can start deployment.

    If scaffold was skipped (no pr_url in payload), the event passes through
    immediately so the rest of the pipeline continues unchanged.
    """

    topic_in   = get_topic("scaffold_done")
    topic_out  = get_topic("pr_merged")
    stage_name = "pr_merge_wait"
    group_key  = "pr_merge_wait"

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        scaffold = event.payload

        # ── Pass-through: no PR was raised ────────────────────────────────────
        if scaffold.get("skipped"):
            logger.info(
                "[%s] Scaffold was skipped — no PR to wait for; passing through to deployment",
                event.jira_id,
            )
            return {**scaffold, "_pr_merge_wait": "passthrough"}

        pr_url: Optional[str] = scaffold.get("pr_url")
        if not pr_url:
            logger.info(
                "[%s] No pr_url in scaffold payload (compile failed?) — passing through",
                event.jira_id,
            )
            return {**scaffold, "_pr_merge_wait": "passthrough"}

        # ── Poll loop ─────────────────────────────────────────────────────────
        logger.info(
            "[%s] PR merge gate — waiting for PR to be merged: %s",
            event.jira_id,
            pr_url,
        )

        start_mono = time.monotonic()
        poll_count = 0

        while True:
            elapsed_s = time.monotonic() - start_mono

            if elapsed_s > _MAX_WAIT_S:
                msg = (
                    f"Timed out waiting for PR to be merged after "
                    f"{elapsed_s / 3600:.1f} h: {pr_url}"
                )
                logger.error("[%s] %s", event.jira_id, msg)
                raise RuntimeError(msg)

            # Check PR state — transient network errors are retried
            try:
                state = get_pr_state(pr_url)
            except Exception as exc:
                logger.warning(
                    "[%s] PR state check failed (retrying in %ds): %s",
                    event.jira_id,
                    _POLL_INTERVAL_S,
                    exc,
                )
                time.sleep(_POLL_INTERVAL_S)
                poll_count += 1
                continue

            if state == "MERGED":
                logger.info(
                    "[%s] PR merged after %.1f min — triggering deployment: %s",
                    event.jira_id,
                    elapsed_s / 60,
                    pr_url,
                )
                self._post_jira_pr_merged(event.jira_id, pr_url)
                return {
                    **scaffold,
                    "_pr_merge_wait": "merged",
                    "_pr_merged_elapsed_s": round(elapsed_s),
                }

            if state == "DECLINED":
                msg = (
                    f"PR Declined — Deployment Aborted. "
                    f"Re-raise the PR or create a new scaffold run. PR: {pr_url}"
                )
                logger.error("[%s] %s", event.jira_id, msg)
                self._post_jira_pr_declined(event.jira_id, pr_url)
                raise RuntimeError(msg)

            # OPEN / SUPERSEDED / UNKNOWN — keep polling
            poll_count += 1
            if poll_count % _LOG_EVERY_N_POLLS == 0:
                logger.info(
                    "[%s] Still waiting for PR merge "
                    "(elapsed=%.1f min, state=%s, polls=%d): %s",
                    event.jira_id,
                    elapsed_s / 60,
                    state,
                    poll_count,
                    pr_url,
                )

            time.sleep(_POLL_INTERVAL_S)

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _post_jira_pr_merged(self, jira_id: str, pr_url: str) -> None:
        """Post a Jira comment confirming the PR was merged and deployment is starting."""
        comment = (
            "[Codion] ✅ PR Merged — Starting Deployment\n\n"
            "The automation PR has been reviewed, approved, and merged.\n"
            "Deployment is now beginning.\n\n"
            f"PR: {pr_url}"
        )
        try:
            client = JiraClient()
            client.post_comment(jira_id, comment)
            logger.info("[%s] Posted PR-merged Jira comment", jira_id)
        except Exception as exc:
            # Non-fatal — deployment must still proceed even if Jira comment fails
            logger.warning(
                "[%s] Could not post PR-merged Jira comment (non-fatal): %s",
                jira_id,
                exc,
            )

    def _post_jira_pr_declined(self, jira_id: str, pr_url: str) -> None:
        """Post a Jira comment notifying that the PR was declined and run is aborted."""
        comment = (
            "[Codion] ❌ PR Declined — Deployment Aborted\n\n"
            "The automation PR was declined. Deployment has been blocked.\n"
            "Please review the PR, re-raise it, and restart the run.\n\n"
            f"PR: {pr_url}"
        )
        try:
            client = JiraClient()
            client.post_comment(jira_id, comment)
            logger.info("[%s] Posted PR-declined Jira comment", jira_id)
        except Exception as exc:
            logger.warning(
                "[%s] Could not post PR-declined Jira comment (non-fatal): %s",
                jira_id,
                exc,
            )
