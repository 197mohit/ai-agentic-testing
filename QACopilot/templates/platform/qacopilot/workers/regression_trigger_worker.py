"""
RegressionTriggerWorker — triggers PGP_OnDemand_Regression after ArgoCD verification passes.

Consumes: deployment_verified
Emits:    regression_completed  (with suite_result, build_number, allure_url)

Build number is captured atomically before triggering the Jenkins job so the
Allure URL ({jenkins_url}/job/{test_job}/{build_number}/allure/) is deterministic
even when concurrent builds run on the same job.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict

from ..core.config import load_jenkins_config
from ..core.kafka_config import get_topic
from ..core.run_state import load_artifact, save_artifact
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db
from .base_worker import BaseWorker, TransientError

logger = logging.getLogger(__name__)


class RegressionTriggerWorker(BaseWorker):

    topic_in  = get_topic("deployment_verified")
    topic_out = get_topic("regression_completed")
    stage_name = "regression"
    group_key  = "regression_trigger"

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        # Skip if the run was cancelled / already failed terminally — avoids
        # re-triggering Jenkins for a run the user gave up on (e.g. after a
        # transient bug forced manual cancellation).
        run_row = db.get_run(event.run_id) or {}
        run_status = (run_row.get("status") or "").lower()
        if run_status in ("failed", "cancelled", "completed"):
            logger.info(
                "[%s] Skipping regression — run already terminal (status=%s)",
                event.run_id[:8], run_status,
            )
            return {"skipped": True, "reason": f"run status={run_status}"}

        # Load deployment artifact to get suite_xml, automation_branch
        deploy_art = load_artifact(event.run_id, "deployment")
        if not deploy_art:
            raise ValueError(
                f"[{event.run_id[:8]}] No deployment artifact found — cannot trigger regression"
            )

        suite_xml        = deploy_art.get("suite_xml", "")
        automation_branch = deploy_art.get("automation_branch", "")
        environment      = deploy_art.get("environment", "")
        service          = deploy_art.get("service", event.service or "")
        service_branch   = deploy_art.get("service_branch", "")

        if not suite_xml or not automation_branch:
            raise ValueError(
                f"[{event.run_id[:8]}] Missing suite_xml ({suite_xml!r}) or "
                f"automation_branch ({automation_branch!r}) in deployment artifact"
            )

        jcfg = load_jenkins_config().get("jenkins") or {}
        test_job = jcfg.get("test_job", "pgp-ondemand-regression")

        from ..integrations.jenkinsmcp.client import JenkinsMCPClient
        jmc = JenkinsMCPClient()
        jenkins_job = jmc._resolved_test_job

        logger.info(
            "[%s] Triggering regression: job=%s (%s) suite=%s branch=%s env=%s",
            event.run_id[:8], jenkins_job, test_job, suite_xml,
            automation_branch, environment,
        )

        # Step 1: trigger regression job, capture build number atomically
        try:
            build_number = jmc.trigger_regression(
                automation_branch=automation_branch,
                suite_xml=suite_xml,
                environment=environment,
            )
        except Exception as exc:
            raise TransientError(f"Failed to trigger regression job: {exc}") from exc

        jenkins_url = jmc._jenkins.base.rstrip("/")
        job_path = JenkinsMCPClient._job_url_path(jenkins_job)
        allure_url = f"{jenkins_url}/{job_path}/{build_number}/allure/"

        logger.info(
            "[%s] Regression build #%d triggered — Allure: %s",
            event.run_id[:8], build_number, allure_url,
        )

        # Emit regression_triggered for observability
        self._publish_event(
            event,
            "regression_triggered",
            {
                "build_number": build_number,
                "test_job": jenkins_job,
                "allure_url": allure_url,
                "suite_xml": suite_xml,
                "automation_branch": automation_branch,
            },
        )

        # Step 2: poll until build completes
        try:
            build_result = jmc.get_build_result(build_number)
        except TimeoutError as exc:
            logger.error("[%s] Regression build #%d timed out: %s", event.run_id[:8], build_number, exc)
            return self._build_result(
                event, deploy_art, build_number, allure_url, jenkins_job,
                suite_result="TIMEOUT",
                build_url=f"{jenkins_url}/{job_path}/{build_number}/",
                elapsed_minutes=None, service=service, service_branch=service_branch,
                environment=environment,
            )

        suite_result = build_result.get("result") or "UNKNOWN"
        build_url    = build_result.get("url", "")
        duration_ms  = build_result.get("duration", 0)
        elapsed_min  = round(duration_ms / 60000, 1) if duration_ms else None

        logger.info(
            "[%s] Regression #%d completed: result=%s elapsed=%sm",
            event.run_id[:8], build_number, suite_result, elapsed_min,
        )

        return self._build_result(
            event, deploy_art, build_number, allure_url, jenkins_job,
            suite_result=suite_result, build_url=build_url,
            elapsed_minutes=elapsed_min, service=service, service_branch=service_branch,
            environment=environment,
        )

    # ── private ───────────────────────────────────────────────────────────────

    def _build_result(
        self,
        event: QACopilotEvent,
        deploy_art: dict,
        build_number: int,
        allure_url: str,
        test_job: str,
        suite_result: str,
        build_url: str,
        elapsed_minutes,
        service: str,
        service_branch: str,
        environment: str,
    ) -> Dict[str, Any]:
        return {
            # Core regression result
            "suite_result": suite_result,
            "build_number": build_number,
            "allure_url": allure_url,
            "suite_build_url": build_url,
            "test_job": test_job,
            "elapsed_minutes": elapsed_minutes,
            "success": suite_result == "SUCCESS",
            # Context for JiraCompletionWorker
            "service": service,
            "service_branch": service_branch,
            "environment": environment,
            "suite_xml": deploy_art.get("suite_xml", ""),
            "automation_branch": deploy_art.get("automation_branch", ""),
            "jira_id": event.jira_id,
            "run_id": event.run_id,
        }

    def _publish_event(self, event: QACopilotEvent, topic_key: str, data: dict) -> None:
        try:
            evt = event.next(topic_key.replace("_", "."), self.stage_name, data)
            self._producer.produce(get_topic(topic_key), evt.to_bytes(), key=event.run_id.encode())
            self._producer.poll(0)
        except Exception as exc:
            logger.warning("Failed to publish %s: %s", topic_key, exc)
