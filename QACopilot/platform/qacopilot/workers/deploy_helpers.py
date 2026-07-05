"""Deployment payload helpers — sanity-only deploy when automation scaffold is skipped."""
from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

from ..core.config import (
    get_automation_base_branch,
    get_jenkinsmcp_service,
    load_jenkins_config,
    normalize_suite_xml_for_jenkins,
    resolve_regression_sanity_suite,
)
from ..core.run_state import load_artifact
from ..events.schema import QACopilotEvent
from ..parsers.deployment_parser import DeploymentPayload

logger = logging.getLogger(__name__)


def is_skip_automation_scaffold_result(scaffold: dict[str, Any]) -> bool:
    """True when scaffold was skipped due to automation_scaffold.skip_components policy."""
    return bool(scaffold.get("skip_automation_scaffold"))


def build_sanity_only_deployment_payload(
    event: QACopilotEvent,
    scaffold: dict[str, Any],
) -> Tuple[Optional[DeploymentPayload], str]:
    """
    Build deploy + regression context for component-based scaffold skip.

    Uses service application branch, automation repo base branch, and configured sanity suite.
    Returns (payload, "") on success or (None, reason) when deploy cannot proceed.
    """
    service = (event.service or "").strip()
    if not service:
        return None, "no service on event"

    jira_art = load_artifact(event.run_id, "jira") or {}
    components = list(jira_art.get("components") or [])
    service_branch = (jira_art.get("branch") or "").strip()
    if not service_branch:
        service_branch = (event.metadata.get("base") or "").strip()
    if not service_branch:
        return None, "no service branch in jira artifact"

    suite_raw = resolve_regression_sanity_suite(service, components=components)
    if not suite_raw:
        return None, (
            "no sanity suite configured — set automation_sanity_suite on the service, "
            "automation_scaffold.component_sanity_suites, or automation_scaffold.default_sanity_suite"
        )

    suite_xml = normalize_suite_xml_for_jenkins(suite_raw, service)
    automation_branch = get_automation_base_branch(service)

    jcfg = load_jenkins_config().get("jenkins") or {}
    environment = (
        (event.metadata.get("environment") or "").strip()
        or jcfg.get("default_environment", "ite")
    )

    raw_jv = event.metadata.get("java_version")
    java_version = int(raw_jv) if raw_jv is not None else None
    raw_tv = event.metadata.get("tomcat_version")
    tomcat_version = int(raw_tv) if raw_tv is not None else None

    payload = DeploymentPayload(
        service=service,
        jenkinsmcp_service=get_jenkinsmcp_service(service),
        environment=environment,
        service_branch=service_branch,
        automation_branch=automation_branch,
        suite_xml=suite_xml,
        jira_id=event.jira_id,
        correlation_id=event.run_id,
        java_version=java_version,
        tomcat_version=tomcat_version,
    )

    errors = payload.validate()
    if errors:
        return None, f"invalid sanity-only deployment payload: {errors}"

    logger.info(
        "[%s] Sanity-only deploy — service=%s branch=%s auto_branch=%s suite=%s",
        event.jira_id,
        service,
        service_branch,
        automation_branch,
        suite_xml,
    )
    return payload, ""
