"""
RuntimeStackResolver — resolves the complete runtime stack (Java + Tomcat) for a service.

Single entry point for callers that need both versions in one call.
Internally delegates to JavaVersionResolver (java_version) and
TomcatVersionResolver (tomcat_version).

Usage:
    stack = RuntimeStackResolver().resolve("theia")
    # → RuntimeStack(java_version=8, tomcat_version=8)

    stack = RuntimeStackResolver().resolve("merchant-status")
    # → RuntimeStack(java_version=21, tomcat_version=9)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .java_version_resolver import JavaVersionResolver
from .tomcat_version_resolver import TomcatVersionResolver

logger = logging.getLogger(__name__)


@dataclass
class RuntimeStack:
    java_version: int
    tomcat_version: int
    tomcat_explicit: bool = False  # True when tomcat_version came from services.json override


class RuntimeStackResolver:
    """
    Resolves java_version + tomcat_version for a service in one call.

    This is the preferred entry point for all new code. Direct use of
    JavaVersionResolver or TomcatVersionResolver individually should be
    reserved for cases where only one version is needed.
    """

    def __init__(self, agent_dir: Optional[Path] = None) -> None:
        self._java = JavaVersionResolver(agent_dir)
        self._tomcat = TomcatVersionResolver(agent_dir)

    def resolve(self, service: str) -> RuntimeStack:
        """Return the full runtime stack for a service.

        java_version is resolved from services.json → jenkins.yaml default.
        tomcat_version is resolved from services.json override → java_to_tomcat map → default.
        """
        java_version = self._java.resolve(service)
        tomcat_version = self._tomcat.resolve(service, java_version)
        tomcat_explicit = self._tomcat.is_explicit_override(service)
        logger.debug(
            "RuntimeStack resolved: service=%s java=%d tomcat=%d%s",
            service, java_version, tomcat_version,
            " (explicit override)" if tomcat_explicit else " (derived)",
        )
        return RuntimeStack(
            java_version=java_version,
            tomcat_version=tomcat_version,
            tomcat_explicit=tomcat_explicit,
        )
