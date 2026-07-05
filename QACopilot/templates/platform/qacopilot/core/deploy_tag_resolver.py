"""Resolve Argo CD image-tag needles from Jenkins deploy metadata."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .config import load_k8s_config

logger = logging.getLogger(__name__)

_INSTAPROXY_TAG_RE = re.compile(
    r"instaproxy:([a-zA-Z0-9]+)-(\d+)_(\d+)",
    re.IGNORECASE,
)


def deploy_result_status(entry: Any) -> str:
    """Normalize pre_deploy_results value to a result string."""
    if isinstance(entry, dict):
        return str(entry.get("result") or "UNKNOWN")
    if isinstance(entry, str):
        return entry
    return "UNKNOWN"


def deploy_result_details(entry: Any) -> Dict[str, Any]:
    """Return deploy metadata dict (empty if legacy string-only entry)."""
    if isinstance(entry, dict):
        return dict(entry)
    return {}


def build_image_tag(profile: str, jenkins_build: int, docker_build: int) -> str:
    """ECR tag segment, e.g. openstackqa-5316_3639."""
    return f"{profile}-{jenkins_build}_{docker_build}"


def resolve_expected_image_tags(
    service: str,
    environment: str,
    deploy_details: Dict[str, Any],
    service_branch: str = "",
) -> Tuple[str, List[str], str]:
    """
    Compute primary expected_tag and alternates for Argo CD image substring checks.

    Returns:
        (primary_tag, all_candidates, source_label)
    """
    cfg = load_k8s_config()
    svc_cfg = (cfg.get("services") or {}).get(service) or {}
    template = svc_cfg.get("image_tag_template") or "{profile}-{jenkins_build}_{docker_build}"

    profile = (deploy_details.get("profile") or "").strip()
    parent = deploy_details.get("jenkins_build_number")
    docker = deploy_details.get("docker_build_number")

    if deploy_details.get("expected_image_tag"):
        primary = str(deploy_details["expected_image_tag"]).strip()
        alts = _alternates(primary, parent, docker)
        return primary, alts, "jenkins_console"

    if profile and parent is not None and docker is not None:
        try:
            primary = template.format(
                profile=profile,
                jenkins_build=int(parent),
                docker_build=int(docker),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("image_tag_template format failed for %s: %s", service, exc)
            primary = build_image_tag(profile, int(parent), int(docker))
        alts = _alternates(primary, parent, docker)
        return primary, alts, "jenkins_build_numbers"

    # Partial needles when docker sub-build was not discovered
    candidates: List[str] = []
    if parent is not None and docker is not None:
        candidates.append(f"{parent}_{docker}")
    if parent is not None:
        candidates.append(str(parent))
    if profile and parent is not None:
        candidates.append(f"{profile}-{parent}")
    candidates = _dedupe(candidates)

    if candidates:
        return candidates[0], candidates, "jenkins_partial"

    branch = (service_branch or deploy_details.get("service_branch") or "").strip()
    if branch:
        return branch, [branch], "git_branch_fallback"

    return "", [], "none"


def enrich_deployment_with_image_tag(
    result: Dict[str, Any],
    service: str,
    environment: str,
) -> Dict[str, Any]:
    """Set expected_tag / expected_tag_candidates on a deployment result dict."""
    pre_deploy = result.get("pre_deploy_results") or {}
    entry = pre_deploy.get(service)
    details = deploy_result_details(entry)
    if details:
        result["jenkins_deploy"] = details

    primary, candidates, source = resolve_expected_image_tags(
        service=service,
        environment=environment,
        deploy_details=details,
        service_branch=result.get("service_branch") or "",
    )
    result["expected_tag"] = primary
    result["expected_tag_candidates"] = candidates
    result["expected_tag_source"] = source

    if primary:
        logger.info(
            "[%s] Argo image tag: %s (source=%s, candidates=%s)",
            service,
            primary,
            source,
            candidates,
        )
    else:
        logger.warning(
            "[%s] No Argo image tag resolved — verification may skip tag check or fail",
            service,
        )
    return result


def parse_instaproxy_tag_from_text(text: str) -> Optional[Dict[str, Any]]:
    """Parse instaproxy:profile-parent_docker from console or Argo image URL."""
    m = _INSTAPROXY_TAG_RE.search(text or "")
    if not m:
        return None
    profile, parent, docker = m.group(1), int(m.group(2)), int(m.group(3))
    tag = build_image_tag(profile, parent, docker)
    return {
        "profile": profile,
        "jenkins_build_number": parent,
        "docker_build_number": docker,
        "expected_image_tag": tag,
    }


def _alternates(primary: str, parent: Any, docker: Any) -> List[str]:
    alts: List[str] = []
    if primary:
        alts.append(primary)
    if parent is not None and docker is not None:
        alts.append(f"{parent}_{docker}")
    if parent is not None:
        alts.append(str(parent))
    return _dedupe(alts)


def _dedupe(items: List[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for item in items:
        s = (item or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out
