"""
JenkinsWorker — consumes qacopilot.scaffold.done and runs deploy-only phase.

On each message:
  1. Skip if scaffold was skipped or PR was not raised (no point deploying)
  2. Resolve deployment context from scaffold payload + jira artifact
  3. Delegate to JenkinsAgent.deploy_phase() — deploy only, NO regression trigger
  4. Publish deployment_started + deployment_deployed (or deployment_failed) events
  5. Return deploy artifact → BaseWorker publishes to deployment_deployed

Regression is triggered downstream by DeploymentVerificationWorker after ArgoCD
verification passes. Jira comment is posted by JiraCompletionWorker at end of chain.

Also consumes qacopilot.deployment.requested for CLI / UI triggered deployments.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from ..core.config import load_jenkins_config, get_jenkinsmcp_service
from ..core.kafka_config import get_topic
from ..core.run_state import load_artifact, save_artifact
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db
from ..parsers.deployment_parser import DeploymentParser, DeploymentPayload
from .base_worker import BaseWorker, TransientError

logger = logging.getLogger(__name__)


class JenkinsWorker(BaseWorker):
    """
    Consumes scaffold.done — runs deploy-only Jenkins phase.

    Emits deployment_deployed on success so DeploymentVerificationWorker can run
    ArgoCD checks. On deploy failure emits deployment_failed and marks run failed.
    Regression is NOT triggered here — that is DeploymentVerificationWorker's job.
    """

    topic_in  = get_topic("config_pr_merged")   # waits for config PRs after test PR merge
    topic_out = get_topic("deployment_deployed")
    stage_name = "deployment"
    group_key  = "deployment"

    def __init__(self) -> None:
        super().__init__()
        self._parser = DeploymentParser()

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        from .deploy_helpers import (
            build_sanity_only_deployment_payload,
            is_skip_automation_scaffold_result,
        )

        scaffold = event.payload

        # Component-based scaffold skip — deploy service + run base sanity suite (no automation PR).
        if is_skip_automation_scaffold_result(scaffold):
            payload, err = build_sanity_only_deployment_payload(event, scaffold)
            if payload is None:
                logger.error("[%s] Sanity-only deploy aborted: %s", event.jira_id, err)
                return {"skipped": True, "reason": err, "skip_automation_scaffold": True}
            return self._run_deploy(event, payload)

        # Skip if scaffold did not produce a PR (failed compile, other skip reasons, etc.)
        if scaffold.get("skipped"):
            logger.info("[%s] Scaffold was skipped — no deployment triggered", event.jira_id)
            return {"skipped": True, "reason": scaffold.get("reason", "scaffold skipped")}

        if not scaffold.get("pr_url"):
            logger.info(
                "[%s] Scaffold has no pr_url (compile failed?) — no deployment triggered",
                event.jira_id,
            )
            return {"skipped": True, "reason": "no pr_url in scaffold result"}

        payload = self._build_payload(event, scaffold)
        return self._run_deploy(event, payload)

    def _run_deploy(
        self,
        event: QACopilotEvent,
        payload: DeploymentPayload,
    ) -> Dict[str, Any]:
        from ..agents.jenkins_agent import JenkinsAgent, DeploymentError

        errors = payload.validate()
        if errors:
            logger.error("[%s] Deployment payload invalid: %s", event.jira_id, errors)
            return {"skipped": True, "reason": f"invalid payload: {errors}"}

        def _publish(topic_key: str, data: Dict[str, Any]) -> None:
            try:
                next_event = event.next(
                    event_type=topic_key.replace("_", "."),
                    stage="deployment",
                    payload=data,
                )
                topic = get_topic(topic_key)
                self._producer.produce(
                    topic,
                    next_event.to_bytes(),
                    callback=lambda err, _: (
                        logger.error("Kafka produce error [%s]: %s", topic_key, err)
                        if err else None
                    ),
                )
                self._producer.poll(0)
            except Exception as exc:
                logger.warning("Failed to publish %s event: %s", topic_key, exc)

        agent = JenkinsAgent()
        try:
            result = agent.deploy_phase(
                payload=payload,
                jira_id=event.jira_id,
                run_id=event.run_id,
                publish=_publish,
            )
        except DeploymentError as exc:
            logger.error("[%s] Deployment validation failed: %s", event.jira_id, exc)
            return {"skipped": True, "reason": str(exc)}
        except TimeoutError as exc:
            logger.error("[%s] Deploy timed out — marking failed: %s", event.jira_id, exc)
            return {
                "skipped": False,
                "success": False,
                "status": "TIMEOUT",
                "error": f"Deploy timed out: {exc}",
            }
        except Exception as exc:
            logger.error("[%s] Deploy agent crashed: %s", event.jira_id, exc, exc_info=True)
            raise TransientError(str(exc)) from exc

        if is_skip_automation_scaffold_result(event.payload):
            result["skip_automation_scaffold"] = True
            result["sanity_only_deploy"] = True
        return result

    def _emit(self, event: QACopilotEvent, payload: dict) -> None:
        # Deploy phase is complete. Two paths:
        #
        # SKIPPED: scaffold had no PR / failed compile — publish deployment_completed
        #   directly so MemoryWorker's gate fires and the run closes cleanly.
        #
        # DEPLOY FAILED: mark run failed in DB, publish deployment_failed so
        #   MemoryWorker closes the run. Regression is never triggered.
        #
        # DEPLOY SUCCESS: BaseWorker emits deployment_deployed (topic_out).
        #   DeploymentVerificationWorker picks it up and runs ArgoCD checks.
        #   Run stays in 'running' state until JiraCompletionWorker emits
        #   deployment_completed at the very end of the pipeline.

        if payload.get("skipped"):
            if event.batch_id:
                db.mark_batch_member_deploy_skipped(event.run_id)
            # Publish deployment_completed → MemoryWorker gate fires and closes the run.
            # Do NOT call try_complete_run here: run must stay 'running' until
            # MemoryWorker finishes memory update and marks it complete itself.
            # (Closing early causes the UI to show 'completed' while memory stage still runs.)
            out = event.next("deployment.completed", "deployment", payload)
            self._producer.produce(
                get_topic("deployment_completed"),
                out.to_bytes(),
                key=event.run_id.encode(),
            )
            self._producer.flush()
            logger.info("[%s] deployment.completed published (skipped path) — MemoryWorker will close", event.run_id[:8])
            return

        if not payload.get("skipped") and payload.get("success") is False:
            if event.batch_id:
                db.mark_batch_member_deploy_failed(event.run_id)
            # Deploy failed — mark run and publish deployment_failed.
            error_msg = f"deploy failed: status={payload.get('status', 'UNKNOWN')} deploy={payload.get('deploy_result', 'N/A')}"
            db.update_run(event.run_id, status="failed", error=error_msg)
            from ..core.run_state import fail_run
            try:
                fail_run(event.run_id, "deployment", error_msg)
            except Exception:
                pass
            out = event.next("deployment.failed", "deployment", {**payload, "error": error_msg})
            self._producer.produce(
                get_topic("deployment_failed"),
                out.to_bytes(),
                key=event.run_id.encode(),
            )
            self._producer.flush()
            logger.warning("[%s] deployment.failed published — regression blocked", event.run_id[:8])
            return

        # Deploy succeeded — BaseWorker emits to topic_out (deployment_deployed).
        if event.batch_id:
            db.mark_batch_member_deploy_ready(event.run_id)
        self._producer.flush()
        super()._emit(event, payload)

    def _build_payload(
        self, event: QACopilotEvent, scaffold: Dict[str, Any]
    ) -> DeploymentPayload:
        """
        Assemble DeploymentPayload from the scaffold artifact + jira artifact + event metadata.

        Field resolution:
          service         → event.service (set by JiraWorker)
          environment     → event.metadata["environment"] → jenkins.yaml default
          service_branch  → jira artifact → event.metadata["base"] → empty
          automation_branch → derived as "<jira_id>-branch" (the pushed pgp branch)
          suite_xml       → scaffold artifact xml_path → basename normalised
        """
        # Environment — UI / CLI sets this in metadata; fallback to configured default
        jcfg = load_jenkins_config().get("jenkins") or {}
        environment = (
            (event.metadata.get("environment") or "").strip()
            or jcfg.get("default_environment", "ite")
        )

        # Service branch — from jira artifact (issue.branch), fallback to metadata
        service_branch = ""
        jira_art = load_artifact(event.run_id, "jira")
        if jira_art:
            service_branch = jira_art.get("branch", "") or ""
        if not service_branch:
            service_branch = event.metadata.get("base", "")

        # Automation branch — always the pgp_automation branch pushed by scaffold.
        # For batch runs batch_id is set, producing the "qacopilot/<jira>-<batch[:8]>" form;
        # for single-Jira runs batch_id is None, producing the "<jira>-branch" form.
        from ..core import pgp_git_client as pgp_git
        automation_branch = pgp_git.branch_name_for(event.jira_id, batch_id=event.batch_id)

        # Suite XML — path from scaffold artifact, normalised to temp/<name>.xml
        suite_xml = ""
        xml_path = scaffold.get("xml_path", "")
        if xml_path:
            from ..core.config import suite_xml_path_to_jenkins_relative
            suite_xml = suite_xml_path_to_jenkins_relative(xml_path, event.service or "")

        # Carry java_version + tomcat_version from event metadata if explicitly set
        # (e.g. from UI/API override). If absent, JenkinsAgent.run() resolves both
        # from services.json via RuntimeStackResolver.
        raw_jv = event.metadata.get("java_version")
        java_version = int(raw_jv) if raw_jv is not None else None
        raw_tv = event.metadata.get("tomcat_version")
        tomcat_version = int(raw_tv) if raw_tv is not None else None

        svc_key = event.service or ""
        return DeploymentPayload(
            service=svc_key,
            jenkinsmcp_service=get_jenkinsmcp_service(svc_key),
            environment=environment,
            service_branch=service_branch,
            automation_branch=automation_branch,
            suite_xml=suite_xml,
            jira_id=event.jira_id,
            correlation_id=event.run_id,
            java_version=java_version,
            tomcat_version=tomcat_version,
        )


class ManualDeploymentWorker(JenkinsWorker):
    """
    Variant that consumes deployment.requested (CLI / UI triggered flows).

    Identical logic — just a different input topic and consumer group.
    """

    topic_in  = get_topic("deployment_requested")
    group_key = "deployment_manual"

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        # deployment.requested payload IS the structured deployment dict
        payload = self._parser.parse(event.payload)
        if not payload.jira_id:
            payload.jira_id = event.jira_id
        if not payload.correlation_id:
            payload.correlation_id = event.run_id

        from ..agents.jenkins_agent import JenkinsAgent, DeploymentError

        def _publish(topic_key: str, data: dict) -> None:
            try:
                evt = event.next(topic_key.replace("_", "."), "deployment", data)
                self._producer.produce(get_topic(topic_key), evt.to_bytes())
                self._producer.poll(0)
            except Exception as exc:
                logger.warning("Failed to publish %s: %s", topic_key, exc)

        agent = JenkinsAgent()
        try:
            result = agent.deploy_phase(
                payload=payload,
                jira_id=event.jira_id,
                run_id=event.run_id,
                publish=_publish,
            )
        except DeploymentError as exc:
            return {"skipped": True, "reason": str(exc)}
        except TimeoutError as exc:
            logger.error("[%s] Deploy timed out — marking failed: %s", event.jira_id, exc)
            return {
                "skipped": False,
                "success": False,
                "status": "TIMEOUT",
                "error": f"Deploy timed out: {exc}",
            }
        except Exception as exc:
            raise TransientError(str(exc)) from exc

        return result


if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO)
    JenkinsWorker().run()
