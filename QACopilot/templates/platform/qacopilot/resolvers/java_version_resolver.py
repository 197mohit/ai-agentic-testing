"""
JavaVersionResolver — reads java_version from JenkinMCP's services.json.

Single source of truth for Java version per service. Config-only: upgrading a
service from Java 21 → 23 requires only a services.json edit, zero code changes.

Usage:
    resolver = JavaVersionResolver()
    version = resolver.resolve("theia")          # → 8
    version = resolver.resolve("merchant-status") # → 21
    job     = resolver.get_deploy_job("subscription-service", 21)
             # → "Preprod-BnR/Subscription-job-java21"
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class JavaVersionResolver:
    def __init__(self, agent_dir: Optional[Path] = None) -> None:
        if agent_dir is None:
            from ..integrations.jenkinsmcp.client import _get_agent_dir
            agent_dir = _get_agent_dir()

        svc_file = agent_dir / "services.json"
        self._services: dict = (
            json.loads(svc_file.read_text()) if svc_file.exists() else {}
        )

        from ..core.config import load_jenkins_config
        jcfg = load_jenkins_config().get("jenkins") or {}
        self._default: int = int(jcfg.get("default_java_version", 17))
        self._supported: list[int] = [
            int(v) for v in jcfg.get("supported_java_versions", [8, 11, 17, 21])
        ]
        # Jenkins Active Choices param name and value format (java8 / java17 / java21)
        self._java_param_name: str = jcfg.get("java_param_name", "javaVersion")

    # ── public API ─────────────────────────────────────────────────

    def resolve(self, service: str) -> int:
        """Return the Java version for a service.

        Falls back to default_java_version (from jenkins.yaml) with a WARN when
        the service has no java_version in services.json. Never raises.
        """
        entry = self._find(service)
        if entry is None:
            logger.warning(
                "Service '%s' not found in services.json — defaulting java_version to %d",
                service, self._default,
            )
            return self._default
        raw = entry.get("java_version")
        if raw is None:
            logger.warning(
                "No java_version configured for '%s' in services.json — defaulting to %d. "
                "Add java_version: <8|11|17|21> to that entry.",
                service, self._default,
            )
            return self._default
        return int(raw)

    def get_deploy_job(self, service: str, java_version: int) -> Optional[str]:
        """Return the correct deploy job for service + java_version.

        Resolution:
          1. deploy_jobs[str(java_version)]  — version-specific job
          2. deploy_job                      — default (toolchain set at job level)
        """
        entry = self._find(service)
        if entry is None:
            return None
        versioned = entry.get("deploy_jobs", {}).get(str(java_version))
        return versioned or entry.get("deploy_job")

    def as_jenkins_param(self, java_version: int) -> dict[str, str]:
        """Return the Jenkins build param dict for this java version.

        e.g. resolve("theia") → 8 → {"javaVersion": "java8"}
        The param name comes from jenkins.yaml java_param_name.
        """
        return {self._java_param_name: f"java{java_version}"}

    def is_supported(self, java_version: int) -> bool:
        return java_version in self._supported

    @property
    def supported_versions(self) -> list[int]:
        return list(self._supported)

    @property
    def java_param_name(self) -> str:
        return self._java_param_name

    # ── private ────────────────────────────────────────────────────

    def _find(self, service: str) -> Optional[dict]:
        if not service or not service.strip():
            return None
        name = service.lower().strip()
        if name in self._services:
            return self._services[name]
        for key, val in self._services.items():
            if name in key or key in name:
                return val
        return None
