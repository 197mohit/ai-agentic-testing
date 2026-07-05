"""
TomcatVersionResolver — derives tomcat_version for a service from config.

Resolution order (first match wins):
  1. services.json[service].tomcat_version  — explicit per-service override
  2. jenkins.yaml java_to_tomcat[java_version]  — derived from Java version
  3. jenkins.yaml default_tomcat_version  — last resort (WARN)

This means the common case (all Java 8 services → Tomcat 8, all Java 17/21 → Tomcat 9)
requires zero services.json entries.  Only services that deviate need an explicit
tomcat_version field added to their services.json entry — no code change required.

Usage:
    resolver = TomcatVersionResolver()
    version = resolver.resolve("theia", java_version=8)           # → 8
    version = resolver.resolve("merchant-status", java_version=21) # → 9
    param   = resolver.as_jenkins_param(9)  # → {"TomcatVersion": "tomcat-9"}
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class TomcatVersionResolver:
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
        self._default: int = int(jcfg.get("default_tomcat_version", 9))
        self._supported: list[int] = [
            int(v) for v in jcfg.get("supported_tomcat_versions", [8, 9])
        ]
        self._java_to_tomcat: dict[int, int] = {
            int(k): int(v) for k, v in (jcfg.get("java_to_tomcat") or {}).items()
        }
        # Jenkins build parameter name and value format: tomcat-8 | tomcat-9
        self._tomcat_param_name: str = jcfg.get("tomcat_param_name", "TomcatVersion")

    # ── public API ─────────────────────────────────────────────────

    def resolve(self, service: str, java_version: int) -> int:
        """Return the Tomcat version for a service + java_version pair.

        Resolution:
          1. services.json[service].tomcat_version  — explicit override
          2. jenkins.yaml java_to_tomcat[java_version]  — derived
          3. jenkins.yaml default_tomcat_version  — fallback (WARN)

        Never raises.
        """
        entry = self._find(service)
        if entry is not None:
            explicit = entry.get("tomcat_version")
            if explicit is not None:
                return int(explicit)

        derived = self._java_to_tomcat.get(java_version)
        if derived is not None:
            return derived

        logger.warning(
            "No tomcat_version for service='%s' java=%d and java_to_tomcat has no entry "
            "for java %d — defaulting to tomcat %d. "
            "Add java_to_tomcat[%d] to jenkins.yaml or tomcat_version to services.json.",
            service, java_version, java_version, self._default, java_version,
        )
        return self._default

    def as_jenkins_param(self, tomcat_version: int) -> dict[str, str]:
        """Return the Jenkins build param dict for this Tomcat version.

        e.g. resolve("theia", 8) → 8 → {"TomcatVersion": "tomcat-8"}
        Note the hyphen in the value — Jenkins dropdown uses tomcat-8 / tomcat-9,
        unlike javaVersion which uses java8 / java17 (no hyphen).
        """
        return {self._tomcat_param_name: f"tomcat-{tomcat_version}"}

    def is_supported(self, tomcat_version: int) -> bool:
        return tomcat_version in self._supported

    def is_explicit_override(self, service: str) -> bool:
        """Return True if this service has an explicit tomcat_version in services.json."""
        entry = self._find(service)
        return entry is not None and entry.get("tomcat_version") is not None

    @property
    def supported_versions(self) -> list[int]:
        return list(self._supported)

    @property
    def tomcat_param_name(self) -> str:
        return self._tomcat_param_name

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
