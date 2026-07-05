"""
JiraCompletionWorker — posts "QA Testing Done" Jira comment and closes the run.

Consumes: regression_completed
Emits:    deployment_completed  ← MemoryWorker gates on this topic

Responsibilities:
  1. Read regression result (suite_result, allure_url, build_number)
  2. Load jira + deployment artifacts for context
  3. Post structured Jira comment with environment, services, result, Allure URL
  4. Emit deployment_completed so MemoryWorker closes the run
  5. Jira post failure is non-fatal — run still closes successfully
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from ..core.kafka_config import get_topic
from ..core.run_state import load_artifact
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db
from .base_worker import BaseWorker

logger = logging.getLogger(__name__)


class JiraCompletionWorker(BaseWorker):

    topic_in  = get_topic("regression_completed")
    topic_out = get_topic("deployment_completed")   # MemoryWorker gate
    stage_name = "jira_completion"
    group_key  = "jira_completion"

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        payload = event.payload

        suite_result  = payload.get("suite_result", "UNKNOWN")
        allure_url    = payload.get("allure_url", "")
        build_number  = payload.get("build_number", "")
        service       = payload.get("service", event.service or "")
        service_branch = payload.get("service_branch", "")
        environment   = payload.get("environment", "")

        # Load jira artifact for ticket key + summary
        jira_art = load_artifact(event.run_id, "jira")
        jira_id  = (jira_art or {}).get("key") or event.jira_id

        # Load deployment artifact to fill in any missing fields
        deploy_art = load_artifact(event.run_id, "deployment") or {}
        if not service:
            service = deploy_art.get("service", "")
        if not service_branch:
            service_branch = deploy_art.get("service_branch", "")
        if not environment:
            environment = deploy_art.get("environment", "")

        logger.info(
            "[%s] Posting Jira comment to %s — result=%s build=#%s",
            event.run_id[:8], jira_id, suite_result, build_number,
        )

        comment = self._build_comment(
            environment=environment,
            service=service,
            service_branch=service_branch,
            suite_result=suite_result,
            allure_url=allure_url,
            build_number=build_number,
        )

        comment_posted = self._post_jira_comment(jira_id, comment)

        # Publish jira_comment_posted for observability (secondary topic)
        try:
            posted_event = event.next(
                "jira.comment.posted",
                self.stage_name,
                {"jira_id": jira_id, "comment_length": len(comment)},
            )
            self._producer.produce(
                get_topic("jira_comment_posted"),
                posted_event.to_bytes(),
                key=event.run_id.encode(),
            )
            self._producer.poll(0)
        except Exception as exc:
            logger.warning("Failed to publish jira_comment_posted: %s", exc)

        # Build the final deployment artifact — frontend reads allure_url from here
        overall_success = suite_result == "SUCCESS"
        final_artifact: Dict[str, Any] = {
            **deploy_art,
            "suite_result": suite_result,
            "allure_url": allure_url,
            "build_number": build_number,
            "suite_build_url": payload.get("suite_build_url", ""),
            "elapsed_minutes": payload.get("elapsed_minutes"),
            "jira_comment_posted": comment_posted,   # actual result, not always True
            "success": overall_success,
        }

        if not overall_success:
            error_msg = f"regression {suite_result}: build #{build_number}"
            db.update_run(event.run_id, status="failed", error=error_msg)
            from ..core.run_state import fail_run
            try:
                fail_run(event.run_id, "regression", error_msg)
            except Exception:
                pass

        return final_artifact

    def _emit(self, event: QACopilotEvent, payload: dict) -> None:
        # Emit deployment_completed so MemoryWorker closes the run (regardless of suite result).
        # MemoryWorker's gate topic is deployment_completed; it marks the run complete.
        out = event.next("deployment.completed", self.stage_name, payload)
        self._producer.produce(
            get_topic("deployment_completed"),
            out.to_bytes(),
            key=event.run_id.encode(),
        )
        self._producer.flush()
        logger.info("[%s] deployment.completed published — run closing", event.run_id[:8])

        if payload.get("success"):
            if db.try_complete_run(event.run_id):
                from ..core.run_state import complete_run as _fs_complete
                try:
                    _fs_complete(event.run_id)
                except Exception:
                    pass

    # ── private ───────────────────────────────────────────────────────────────

    @staticmethod
    def _build_comment(
        environment: str,
        service: str,
        service_branch: str,
        suite_result: str,
        allure_url: str,
        build_number,
    ) -> str:
        result_line = suite_result if suite_result else "UNKNOWN"
        allure_line = allure_url if allure_url else "Not available"
        build_line  = f"#{build_number}" if build_number else "N/A"
        env_line    = environment or "N/A"
        svc_line    = f"- {service} → {service_branch}" if service else "N/A"

        return (
            f"QA Testing Done\n\n"
            f"Environment: {env_line}\n\n"
            f"Services Deployed:\n{svc_line}\n\n"
            f"Regression Result: {result_line}\n\n"
            f"Allure Report:\n{allure_line}\n\n"
            f"Build: {build_line}"
        )

    def _post_jira_comment(self, jira_id: str, comment: str) -> bool:
        """Post comment with up to 3 attempts. Returns True if posted, False otherwise."""
        import time as _time
        from ..core.jira_client import JiraClient
        client = JiraClient()
        last_exc = None
        for attempt in range(1, 4):
            try:
                client.post_comment(jira_id, comment)
                logger.info("[%s] Jira comment posted successfully (attempt %d)", jira_id, attempt)
                return True
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "[%s] Jira comment attempt %d/3 failed: %s",
                    jira_id, attempt, exc,
                )
                if attempt < 3:
                    _time.sleep(5 * attempt)   # 5s, 10s backoff
        # Non-fatal — run must close even if Jira is unreachable.
        logger.error(
            "[%s] Jira comment NOT posted after 3 attempts — last error: %s",
            jira_id, last_exc,
        )
        return False
