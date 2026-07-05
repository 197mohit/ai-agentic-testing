"""
config_pr_merge_waiter.py — Blocks deployment until ALL config PRs are merged.

Sits between ConfigPRWorker (config.pr.raised) and JenkinsWorker (config.pr.merged).

Pipeline position:
  ConfigPRWorker → [config.pr.raised] → ConfigPRMergeWaiter → [config.pr.merged] → JenkinsWorker

Flow:
  1. If no config_pr_urls in payload → pass-through immediately (no config PRs raised).
  2. Poll ALL PR URLs every POLL_INTERVAL_S until every one is MERGED.
  3. On ALL MERGED → post Jira comment + emit to config.pr.merged.
  4. If any PR DECLINED → raise RuntimeError (deployment blocked).
  5. On timeout (24h) → raise RuntimeError.

Kafka:
  topic_in  = qacopilot.config.pr.raised
  topic_out = qacopilot.config.pr.merged
  group_key = config_pr_merge_wait

max.poll.interval.ms is set to 86400000 (24h) in kafka.yaml.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from ..core.bitbucket_client import get_pr_state
from ..core.jira_client import JiraClient
from ..core.kafka_config import get_topic
from ..events.schema import QACopilotEvent
from .base_worker import BaseWorker

logger = logging.getLogger(__name__)

_POLL_INTERVAL_S: int = 60          # poll every 60s
_MAX_WAIT_S: int      = 24 * 60 * 60  # 24h timeout
_LOG_EVERY_N_POLLS: int = 30        # log "still waiting" every 30 polls (~30 min)


class ConfigPRMergeWaiter(BaseWorker):
    """
    Polls Bitbucket until ALL config PRs raised by ConfigPRWorker are merged,
    then emits to config.pr.merged so JenkinsWorker can start deployment.

    Pass-through when config_pr_urls is empty (no config changes in Jira).
    """

    topic_in   = get_topic("config_pr_raised")
    topic_out  = get_topic("config_pr_merged")
    stage_name = "config_pr_merge_wait"
    group_key  = "config_pr_merge_wait"

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        payload = event.payload
        jira_id = event.jira_id
        pr_urls: List[str] = payload.get("config_pr_urls") or []

        # ── Pass-through: no config PRs ────────────────────────────────────────
        if not pr_urls:
            logger.info(
                "[%s] No config PRs to wait for — passing through to deployment",
                jira_id,
            )
            return {**payload, "_config_pr_merge_wait": "passthrough"}

        logger.info(
            "[%s] Config PR merge gate — waiting for %d PR(s) to be merged:\n  %s",
            jira_id,
            len(pr_urls),
            "\n  ".join(pr_urls),
        )

        start_mono = time.monotonic()
        poll_count = 0

        # Track per-PR merge state
        merged: set[str]  = set()
        pending: set[str] = set(pr_urls)

        while pending:
            elapsed_s = time.monotonic() - start_mono

            if elapsed_s > _MAX_WAIT_S:
                msg = (
                    f"Timed out waiting for config PRs to be merged after "
                    f"{elapsed_s / 3600:.1f}h. Still pending: {sorted(pending)}"
                )
                logger.error("[%s] %s", jira_id, msg)
                raise RuntimeError(msg)

            newly_merged: list[str] = []

            for pr_url in list(pending):
                try:
                    state = get_pr_state(pr_url)
                except Exception as exc:
                    logger.warning(
                        "[%s] PR state check failed for %s (retrying): %s",
                        jira_id, pr_url, exc,
                    )
                    continue

                if state == "MERGED":
                    logger.info(
                        "[%s] Config PR merged (%.1f min): %s",
                        jira_id, elapsed_s / 60, pr_url,
                    )
                    pending.discard(pr_url)
                    merged.add(pr_url)
                    newly_merged.append(pr_url)

                elif state == "DECLINED":
                    msg = (
                        f"Config PR was DECLINED — deployment blocked. "
                        f"Please re-raise and restart the run. PR: {pr_url}"
                    )
                    logger.error("[%s] %s", jira_id, msg)
                    self._post_declined_comment(jira_id, pr_url)
                    raise RuntimeError(msg)

            poll_count += 1
            if pending and poll_count % _LOG_EVERY_N_POLLS == 0:
                logger.info(
                    "[%s] Still waiting for %d config PR(s) "
                    "(elapsed=%.1f min, polls=%d): %s",
                    jira_id,
                    len(pending),
                    elapsed_s / 60,
                    poll_count,
                    sorted(pending),
                )

            if pending:
                time.sleep(_POLL_INTERVAL_S)

        # ── All PRs merged ─────────────────────────────────────────────────────
        elapsed_s = time.monotonic() - start_mono
        logger.info(
            "[%s] All %d config PR(s) merged after %.1f min — proceeding to deployment",
            jira_id, len(pr_urls), elapsed_s / 60,
        )
        self._post_merged_comment(jira_id, pr_urls)

        return {
            **payload,
            "_config_pr_merge_wait": "all_merged",
            "_config_pr_merged_elapsed_s": round(elapsed_s),
        }

    # ── Jira comment helpers ───────────────────────────────────────────────────

    def _post_merged_comment(self, jira_id: str, pr_urls: List[str]) -> None:
        pr_list = "\n".join(f"  • {u}" for u in pr_urls)
        comment = (
            "[Codion] ✅ All Config PRs Merged — Starting Deployment\n\n"
            "All config property PRs have been merged. Deployment is now starting.\n\n"
            f"Merged PRs:\n{pr_list}"
        )
        self._safe_post_comment(jira_id, comment, "all-merged")

    def _post_declined_comment(self, jira_id: str, pr_url: str) -> None:
        comment = (
            "[Codion] ❌ Config PR Declined — Deployment Aborted\n\n"
            "A config PR was declined. Deployment has been blocked.\n"
            "Please review, re-raise the PR, and restart the run.\n\n"
            f"Declined PR: {pr_url}"
        )
        self._safe_post_comment(jira_id, comment, "declined")

    def _safe_post_comment(self, jira_id: str, comment: str, label: str) -> None:
        try:
            JiraClient().post_comment(jira_id, comment)
            logger.info("[%s] Posted config PR %s Jira comment", jira_id, label)
        except Exception as exc:
            logger.warning(
                "[%s] Could not post Jira comment (%s, non-fatal): %s",
                jira_id, label, exc,
            )
