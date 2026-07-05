"""
JenkinsAgent — deployment orchestration over JenkinMCP.

Responsibilities:
  1. Validate deployment payload (service known, environment valid, branches non-empty)
  2. Call JenkinsMCPClient.deploy_and_test()  (non-blocking, returns pipeline_run_id)
  3. Poll PipelineManager for live status
  4. Publish intermediate Kafka events (deployment.started, suite.execution.started, ...)
  5. Return final result dict for run_state artifact persistence
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, Optional

from ..core.config import load_jenkins_config
from ..core.deploy_tag_resolver import (
    deploy_result_status,
    enrich_deployment_with_image_tag,
)
from ..parsers.deployment_parser import DeploymentPayload
from ..resolvers.runtime_stack_resolver import RuntimeStackResolver
from ..validators.deployment_validator import DeploymentValidator

logger = logging.getLogger(__name__)

_TERMINAL_STATUSES = {"COMPLETED", "ERROR", "ABORTED"}
_TESTING_PHASES = {"TESTING"}


class DeploymentError(Exception):
    """Non-retriable deployment failure."""


class JenkinsAgent:
    """
    Orchestrates a single deployment cycle end-to-end.

    Not a Kafka worker itself — the JenkinsWorker wraps it.
    Can also be called directly from the CLI deploy command.
    """

    def __init__(self) -> None:
        jcfg = load_jenkins_config().get("jenkins") or {}
        self._poll_interval: int = int(jcfg.get("poll_interval", 30))
        self._valid_envs: list[str] = [
            e.lower() for e in (jcfg.get("valid_environments") or [])
        ]
        self._default_env: str = jcfg.get("default_environment", "qa12")
        # Total ceiling: deploy phase + suite phase combined
        self._total_timeout: int = (
            int(jcfg.get("deploy_timeout", 1800)) + int(jcfg.get("suite_timeout", 3600))
        )

    def run(
        self,
        payload: DeploymentPayload,
        jira_id: str,
        run_id: str,
        publish: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Execute the full deployment cycle.

        Args:
            payload:    Validated DeploymentPayload.
            jira_id:    Jira ticket key (for correlation and logging).
            run_id:     QACopilot run_id (correlation_id in all published events).
            publish:    Optional callback(topic_key, payload_dict) for Kafka events.
                        Topic keys match kafka.yaml: deployment_started,
                        suite_execution_started, suite_execution_completed, etc.

        Returns:
            dict suitable for run_state.save_artifact(run_id, "deployment", result)
        """
        # Apply default environment if missing
        if not payload.environment:
            payload.environment = self._default_env
            logger.info(
                "[%s] No environment specified — using default: %s",
                jira_id, payload.environment,
            )

        # Resolve Java + Tomcat versions from services.json if not already set.
        # (JenkinsWorker._build_payload pre-fills both from event metadata when present.)
        tomcat_explicit: bool = False
        if payload.java_version is None or payload.tomcat_version is None:
            try:
                stack = RuntimeStackResolver().resolve(payload.service)
                if payload.java_version is None:
                    payload.java_version = stack.java_version
                if payload.tomcat_version is None:
                    payload.tomcat_version = stack.tomcat_version
                tomcat_explicit = stack.tomcat_explicit
            except Exception as exc:
                # Resolver init failed (e.g. JenkinMCP path not found). Fall back to
                # configured defaults so Jenkins does not silently use its job-level
                # defaults — which could be wrong for services on non-default stacks.
                jcfg = load_jenkins_config().get("jenkins") or {}
                if payload.java_version is None:
                    payload.java_version = int(jcfg.get("default_java_version", 17))
                if payload.tomcat_version is None:
                    payload.tomcat_version = int(jcfg.get("default_tomcat_version", 9))
                logger.warning(
                    "[%s] RuntimeStackResolver failed — falling back to defaults "
                    "java=%d tomcat=%d: %s",
                    jira_id, payload.java_version, payload.tomcat_version, exc,
                )

        self._validate(payload)

        # Lazy import to avoid JenkinMCP path errors at module load time
        from ..integrations.jenkinsmcp.client import JenkinsMCPClient

        jmc = JenkinsMCPClient()

        # Use the JenkinsMCP service key (may differ from QACopilot's services.yaml key).
        # e.g. payload.service="ui" → jmcp_svc="checkoutjs" to avoid fuzzy-match collisions.
        jmcp_svc = payload.jenkinsmcp_service or payload.service

        logger.info(
            "[%s] Starting deployment: service=%s (jmcp=%s) java=%s tomcat=%s env=%s "
            "svc_branch=%s auto_branch=%s suite=%s",
            jira_id,
            payload.service, jmcp_svc, payload.java_version, payload.tomcat_version,
            payload.environment, payload.service_branch,
            payload.automation_branch, payload.suite_xml,
        )

        pipeline_run_id = jmc.deploy_and_test(
            service=jmcp_svc,
            environment=payload.environment,
            service_branch=payload.service_branch,
            automation_branch=payload.automation_branch,
            suite_xml=payload.suite_xml,
            java_version=payload.java_version,
            tomcat_version=payload.tomcat_version,
            jira_id=jira_id,
        )

        base_result: Dict[str, Any] = {
            "jira_id": jira_id,
            "correlation_id": run_id,
            "pipeline_run_id": pipeline_run_id,
            "service": payload.service,
            "java_version": payload.java_version,
            "tomcat_version": payload.tomcat_version,
            "tomcat_explicit": tomcat_explicit,
            "environment": payload.environment,
            "service_branch": payload.service_branch,
            "automation_branch": payload.automation_branch,
            "suite_xml": payload.suite_xml,
            "started_at": time.time(),
        }

        if publish:
            publish("deployment_started", {
                **base_result,
                "status": "started",
                "message": f"Deployment started for {payload.service} on {payload.environment}",
            })

        # Poll until terminal state or timeout
        suite_started_notified = False
        final_status: Dict[str, Any] = {}
        deadline = time.monotonic() + self._total_timeout

        while True:
            if time.monotonic() > deadline:
                timeout_msg = (
                    f"Pipeline timed out after {self._total_timeout}s "
                    f"(pipeline_run_id={pipeline_run_id})"
                )
                logger.error("[%s] %s", jira_id, timeout_msg)
                if publish:
                    publish("deployment_failed", {
                        **base_result,
                        "status": "timeout",
                        "reason": timeout_msg,
                    })
                raise TimeoutError(timeout_msg)

            status = jmc.get_pipeline_status(pipeline_run_id)
            pipeline_status = status.get("status", "RUNNING")
            current_phase = status.get("current_phase", "")

            # Notify once when the test phase begins
            if not suite_started_notified and current_phase in _TESTING_PHASES:
                suite_started_notified = True
                if publish:
                    publish("suite_execution_started", {
                        **base_result,
                        "pipeline_status": pipeline_status,
                        "message": f"Suite execution started: {payload.suite_xml}",
                    })
                logger.info("[%s] Suite execution phase started", jira_id)

            if pipeline_status in _TERMINAL_STATUSES:
                final_status = status
                break

            logger.debug(
                "[%s] Pipeline %s: status=%s phase=%s elapsed=%.1fm",
                jira_id, pipeline_run_id, pipeline_status,
                current_phase, status.get("elapsed_minutes", 0),
            )
            time.sleep(self._poll_interval)

        return self._build_result(
            base_result, final_status, payload, jira_id, publish
        )

    # ── private helpers ───────────────────────────────────────────────────────

    def deploy_phase(
        self,
        payload: DeploymentPayload,
        jira_id: str,
        run_id: str,
        publish: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Execute deploy-only phase (no regression trigger).

        Calls JenkinsMCPClient.deploy_only(), polls until the deploy pipeline
        reaches a terminal state, then returns a result dict for JenkinsWorker
        to emit as deployment_deployed.

        Regression is handled separately by DeploymentVerificationWorker +
        RegressionTriggerWorker after ArgoCD verification passes.
        """
        if not payload.environment:
            payload.environment = self._default_env

        if payload.java_version is None or payload.tomcat_version is None:
            try:
                stack = RuntimeStackResolver().resolve(payload.service)
                if payload.java_version is None:
                    payload.java_version = stack.java_version
                if payload.tomcat_version is None:
                    payload.tomcat_version = stack.tomcat_version
            except Exception as exc:
                jcfg = load_jenkins_config().get("jenkins") or {}
                if payload.java_version is None:
                    payload.java_version = int(jcfg.get("default_java_version", 17))
                if payload.tomcat_version is None:
                    payload.tomcat_version = int(jcfg.get("default_tomcat_version", 9))
                logger.warning(
                    "[%s] RuntimeStackResolver failed — defaults java=%d tomcat=%d: %s",
                    jira_id, payload.java_version, payload.tomcat_version, exc,
                )

        self._validate(payload)

        from ..integrations.jenkinsmcp.client import JenkinsMCPClient
        jmc = JenkinsMCPClient()

        # Use the JenkinsMCP service key (may differ from QACopilot's services.yaml key).
        jmcp_svc = payload.jenkinsmcp_service or payload.service

        logger.info(
            "[%s] Starting deploy-only: service=%s (jmcp=%s) java=%s tomcat=%s env=%s branch=%s",
            jira_id, payload.service, jmcp_svc, payload.java_version, payload.tomcat_version,
            payload.environment, payload.service_branch,
        )

        pipeline_run_id = jmc.deploy_only(
            service=jmcp_svc,
            environment=payload.environment,
            service_branch=payload.service_branch,
            java_version=payload.java_version,
            tomcat_version=payload.tomcat_version,
            jira_id=jira_id,
        )

        deploy_timeout = int(
            (load_jenkins_config().get("jenkins") or {}).get("deploy_timeout", 1800)
        )
        base_result: Dict[str, Any] = {
            "jira_id": jira_id,
            "correlation_id": run_id,
            "pipeline_run_id": pipeline_run_id,
            "service": payload.service,
            "environment": payload.environment,
            "service_branch": payload.service_branch,
            "automation_branch": payload.automation_branch,
            "suite_xml": payload.suite_xml,
            "java_version": payload.java_version,
            "tomcat_version": payload.tomcat_version,
            "started_at": time.time(),
        }

        if publish:
            publish("deployment_started", {
                **base_result,
                "status": "started",
                "message": f"Deploy started for {payload.service} on {payload.environment}",
            })

        deadline = time.monotonic() + deploy_timeout

        while True:
            if time.monotonic() > deadline:
                msg = f"Deploy timed out after {deploy_timeout}s (pipeline_run_id={pipeline_run_id})"
                logger.error("[%s] %s", jira_id, msg)
                if publish:
                    publish("deployment_failed", {**base_result, "status": "timeout", "reason": msg})
                raise TimeoutError(msg)

            status = jmc.get_pipeline_status(pipeline_run_id)
            pipeline_status = status.get("status", "RUNNING")

            if pipeline_status in _TERMINAL_STATUSES:
                pre_deploy = status.get("pre_deploy_results") or {}
                # JenkinsMCP returns results keyed by its own service name (jmcp_svc).
                # Fall back to the QACopilot service key for compatibility.
                deploy_entry = pre_deploy.get(
                    jmcp_svc, pre_deploy.get(payload.service, "UNKNOWN")
                )
                deploy_result = deploy_result_status(deploy_entry)
                success = pipeline_status == "COMPLETED" and deploy_result in (
                    "SUCCESS",
                    "COMPLETED",
                )

                result: Dict[str, Any] = {
                    **base_result,
                    "completed_at": time.time(),
                    "status": pipeline_status,
                    "deploy_result": deploy_result,
                    "pre_deploy_results": pre_deploy,
                    "success": success,
                    "elapsed_minutes": status.get("elapsed_minutes"),
                }
                if isinstance(deploy_entry, dict):
                    result["jenkins_deploy"] = deploy_entry

                icon = "✓" if success else "✗"
                logger.info(
                    "%s [%s] Deploy %s — service=%s deploy=%s",
                    icon, jira_id, pipeline_status, payload.service, deploy_result,
                )

                if not success:
                    reason = status.get("error") or f"deploy_result={deploy_result}"
                    if publish:
                        publish("deployment_failed", {**result, "status": "failed", "reason": reason})

                return result

            logger.debug(
                "[%s] Deploy pipeline %s: status=%s elapsed=%.1fm",
                jira_id, pipeline_run_id, pipeline_status,
                status.get("elapsed_minutes", 0),
            )
            time.sleep(self._poll_interval)

    def _validate(self, payload: DeploymentPayload) -> None:
        # Payload field completeness (service, branches, suite_xml non-empty)
        errors = payload.validate()
        if errors:
            raise DeploymentError(f"Invalid deployment payload: {errors}")
        # Service exists + java version supported + deploy job exists + env valid
        if payload.java_version is not None:
            try:
                validator = DeploymentValidator()
                validator.validate_all(
                    service=payload.service,
                    java_version=payload.java_version,
                    environment=payload.environment,
                    raise_as=DeploymentError,
                    tomcat_version=payload.tomcat_version,
                )
                return
            except DeploymentError:
                raise
            except Exception as exc:
                # Validator itself failed (e.g. services.json unreadable) — degrade gracefully
                logger.warning("DeploymentValidator unavailable: %s", exc)
        # Fallback: environment-only check (original behaviour)
        if self._valid_envs and payload.environment.lower() not in self._valid_envs:
            raise DeploymentError(
                f"Unknown environment '{payload.environment}'. "
                f"Valid: {self._valid_envs}"
            )

    def _build_result(
        self,
        base: Dict[str, Any],
        status: Dict[str, Any],
        payload: DeploymentPayload,
        jira_id: str,
        publish: Optional[Callable],
    ) -> Dict[str, Any]:
        pipeline_status = status.get("status", "UNKNOWN")
        test_result = status.get("test_result")
        test_url = status.get("test_url")
        test_build = status.get("test_build_number")
        abort_reason = status.get("abort_reason")
        error = status.get("error")

        pre_deploy_results = status.get("pre_deploy_results", {})
        deploy_entry = pre_deploy_results.get(payload.service, "UNKNOWN")
        deploy_result = deploy_result_status(deploy_entry)

        overall_ok = pipeline_status == "COMPLETED" and test_result == "SUCCESS"

        result: Dict[str, Any] = {
            **base,
            "completed_at": time.time(),
            "status": pipeline_status,          # read by DeploymentPanel as data.status
            "deploy_result": deploy_result,
            "pre_deploy_results": pre_deploy_results,
            "suite_result": test_result,
            "suite_build_number": test_build,
            "suite_build_url": test_url,
            "elapsed_minutes": status.get("elapsed_minutes"),
            "success": overall_ok,
        }
        enrich_deployment_with_image_tag(
            result, payload.service, payload.environment,
        )
        if abort_reason:
            result["abort_reason"] = abort_reason
        if error:
            result["error"] = error

        icon = "✓" if overall_ok else "✗"
        logger.info(
            "%s [%s] Deployment %s — deploy=%s suite=%s url=%s",
            icon, jira_id, pipeline_status, deploy_result, test_result, test_url,
        )

        if publish:
            if overall_ok:
                publish("suite_execution_completed", {**result, "status": "success"})
                publish("deployment_completed", {**result, "status": "success"})
            elif pipeline_status == "ABORTED":
                publish("deployment_failed", {
                    **result,
                    "status": "aborted",
                    "reason": abort_reason or "deployment aborted",
                })
            elif test_result in ("FAILURE", "ERROR", None) and pipeline_status == "COMPLETED":
                publish("suite_execution_failed", {**result, "status": "suite_failed"})
                publish("deployment_failed", {**result, "status": "suite_failed"})
            else:
                publish("deployment_failed", {
                    **result,
                    "status": "error",
                    "reason": error or "unknown error",
                })

        return result
