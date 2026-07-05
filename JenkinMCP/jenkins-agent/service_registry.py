"""
Service-to-Jenkins-job mapping registry.

Loads services.json and provides lookup helpers so the LLM
can resolve service names to Jenkins job paths and parameter names.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_SERVICES_FILE = Path(__file__).resolve().parent / "services.json"


def _load_raw() -> dict:
    if _SERVICES_FILE.exists():
        return json.loads(_SERVICES_FILE.read_text())
    logger.warning("services.json not found at %s", _SERVICES_FILE)
    return {}


_RAW = _load_raw()
# Public service map: filters out _metadata keys (e.g. _java_to_tomcat)
SERVICES: dict = {k: v for k, v in _RAW.items() if not k.startswith("_")}

# Runtime stack mappings stored in services.json under _ prefixed keys
_JAVA_TO_TOMCAT: dict[int, int] = {
    int(k): int(v) for k, v in (_RAW.get("_java_to_tomcat") or {}).items()
}
_DEFAULT_TOMCAT: int = int(_RAW.get("_default_tomcat_version", 9))


def _resolve_name(name: str) -> Optional[tuple[str, dict]]:
    """Return (canonical_name, entry) or None if not found."""
    name = name.lower().strip()
    if name in SERVICES:
        return name, SERVICES[name]
    for key, val in SERVICES.items():
        if name in key or key in name:
            return key, val
    return None


def lookup_service(args: dict) -> dict:
    """Resolve a service name to its Jenkins job mappings."""
    result = _resolve_name(args["service_name"])
    if result:
        canon, entry = result
        return {"service": canon, **entry}
    name = args["service_name"].lower().strip()
    return {
        "error": f"Unknown service '{name}'",
        "available": sorted(SERVICES.keys()),
    }


def list_services(_: dict) -> dict:
    """Return a summary of all known services."""
    summary = {}
    for name, info in SERVICES.items():
        summary[name] = {
            "description": info.get("description", ""),
            "deploy_job": info.get("deploy_job", ""),
            "java_version": info.get("java_version"),
        }
    return {"services": summary, "count": len(summary)}


def get_java_version(args: dict) -> dict:
    """Return the configured Java version for a service.

    Returns {"java_version": 21, "service": "merchant-status"} on success.
    Returns {"java_version": null, "note": "..."} when not configured.
    """
    result = _resolve_name(args["service_name"])
    if not result:
        name = args["service_name"].lower().strip()
        return {"error": f"Unknown service '{name}'", "available": sorted(SERVICES.keys())}
    canon, entry = result
    version = entry.get("java_version")
    if version is None:
        return {
            "java_version": None,
            "service": canon,
            "note": f"No java_version configured for '{canon}' in services.json",
        }
    return {"java_version": int(version), "service": canon}


def get_tomcat_version(args: dict) -> dict:
    """Return the explicit tomcat_version for a service, or null if using derived mapping.

    Returns {"tomcat_version": 9, "service": "merchant-status", "explicit": False} on success.
    explicit=True means the value came from a services.json override.
    explicit=False means the caller should derive tomcat_version from java_to_tomcat in jenkins.yaml.
    """
    result = _resolve_name(args["service_name"])
    if not result:
        name = args["service_name"].lower().strip()
        return {"error": f"Unknown service '{name}'", "available": sorted(SERVICES.keys())}
    canon, entry = result
    version = entry.get("tomcat_version")
    return {
        "tomcat_version": int(version) if version is not None else None,
        "service": canon,
        "explicit": version is not None,
    }


def resolve_stack_for_service(svc_name: str) -> dict[str, int] | None:
    """Return {"java": jv, "tomcat": tv} for a service, or None if java_version not configured."""
    result = _resolve_name(svc_name)
    if not result:
        return None
    _, entry = result
    jv = entry.get("java_version")
    if jv is None:
        return None
    jv = int(jv)
    tv_explicit = entry.get("tomcat_version")
    tv = int(tv_explicit) if tv_explicit is not None else _JAVA_TO_TOMCAT.get(jv, _DEFAULT_TOMCAT)
    return {"java": jv, "tomcat": tv}


def build_job_stacks() -> dict[str, dict[str, int]]:
    """Return a dict mapping every known deploy_job path → {"java": jv, "tomcat": tv}.

    Used by _phase_regression() to inject the correct javaVersion + TomcatVersion
    params for each job in the regression pipeline without hardcoding anything.
    Services with no java_version in services.json are omitted (Jenkins uses job default).
    """
    # Build reverse map: job_path → svc_name
    job_to_svc: dict[str, str] = {}
    for svc_name, entry in SERVICES.items():
        for field in ("deploy_job", "deploy_job_alt"):
            job = entry.get(field)
            if job:
                job_to_svc[job] = svc_name
        for job in (entry.get("deploy_jobs") or {}).values():
            if job:
                job_to_svc[job] = svc_name

    stacks: dict[str, dict[str, int]] = {}
    for job_path, svc_name in job_to_svc.items():
        stack = resolve_stack_for_service(svc_name)
        if stack is not None:
            stacks[job_path] = stack
    return stacks


def get_deploy_job_for_java(args: dict) -> dict:
    """Return the correct deploy job path for a service + java version.

    Resolution order:
      1. deploy_jobs[str(java_version)]  — version-specific job (e.g. subscription java21)
      2. deploy_job                      — default job (toolchain set at job level in Jenkins)

    Returns {"deploy_job": "...", "java_specific": True/False} on success.
    """
    result = _resolve_name(args["service_name"])
    if not result:
        name = args["service_name"].lower().strip()
        return {"error": f"Unknown service '{name}'"}
    canon, entry = result
    java_version = str(args.get("java_version", ""))
    deploy_jobs: dict = entry.get("deploy_jobs", {})
    versioned = deploy_jobs.get(java_version)
    job = versioned or entry.get("deploy_job")
    if not job:
        return {
            "error": f"No deploy_job configured for '{canon}' (java_version={java_version}). "
                     f"Add it to services.json."
        }
    return {
        "deploy_job": job,
        "service": canon,
        "java_specific": bool(versioned),
        "java_version": java_version,
    }
