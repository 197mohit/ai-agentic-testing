"""
DeploymentValidator — fail-fast checks before any Jenkins API call is made.

Validates:
  1. Service is known to JenkinMCP (services.json)
  2. java_version is in the supported list (jenkins.yaml)
  3. A deploy job exists for the service+java_version combination
  4. Environment is in the valid list (jenkins.yaml)

All errors surface as DeploymentError (non-retriable) so JenkinsWorker returns
{"skipped": True} rather than routing to DLQ.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)


class DeploymentValidator:
    def __init__(self) -> None:
        from ..resolvers.java_version_resolver import JavaVersionResolver
        from ..resolvers.tomcat_version_resolver import TomcatVersionResolver
        from ..core.config import load_jenkins_config

        self._resolver = JavaVersionResolver()
        self._tomcat_resolver = TomcatVersionResolver()
        jcfg = load_jenkins_config().get("jenkins") or {}
        self._valid_envs: list[str] = [e.lower() for e in (jcfg.get("valid_environments") or [])]
        self._supported_java: list[int] = self._resolver.supported_versions
        self._supported_tomcat: list[int] = self._tomcat_resolver.supported_versions
        self._java_to_tomcat: dict[int, int] = {
            int(k): int(v) for k, v in (jcfg.get("java_to_tomcat") or {}).items()
        }

    def validate_all(
        self,
        service: str,
        java_version: int,
        environment: str,
        raise_as: type = Exception,
        tomcat_version: Optional[int] = None,
    ) -> list[str]:
        """Run all checks. Returns list of error strings (empty = OK).

        Pass raise_as=DeploymentError to raise on first failure instead of collecting.
        """
        errors: list[str] = []

        err = self._check_service_known(service)
        if err:
            if raise_as is not Exception:
                raise raise_as(err)
            errors.append(err)
            return errors  # no point checking further without a valid service

        err = self._check_java_supported(java_version)
        if err:
            if raise_as is not Exception:
                raise raise_as(err)
            errors.append(err)

        err = self._check_deploy_job_exists(service, java_version)
        if err:
            if raise_as is not Exception:
                raise raise_as(err)
            errors.append(err)

        if tomcat_version is not None:
            err = self._check_tomcat_supported(tomcat_version)
            if err:
                if raise_as is not Exception:
                    raise raise_as(err)
                errors.append(err)

            err = self._check_java_tomcat_compatible(java_version, tomcat_version)
            if err:
                if raise_as is not Exception:
                    raise raise_as(err)
                errors.append(err)

        if environment:
            err = self._check_environment(environment)
            if err:
                if raise_as is not Exception:
                    raise raise_as(err)
                errors.append(err)

        return errors

    # ── individual checks ──────────────────────────────────────────

    def _check_service_known(self, service: str) -> Optional[str]:
        if not self._resolver._find(service):
            return (
                f"Unknown service '{service}'. "
                "Add it to JenkinMCP/jenkins-agent/services.json."
            )
        return None

    def _check_java_supported(self, java_version: int) -> Optional[str]:
        if not self._resolver.is_supported(java_version):
            return (
                f"Java {java_version} is not in supported_java_versions "
                f"{self._supported_java}. "
                "Add it to jenkins.yaml supported_java_versions if intentional."
            )
        return None

    def _check_deploy_job_exists(self, service: str, java_version: int) -> Optional[str]:
        job = self._resolver.get_deploy_job(service, java_version)
        if not job:
            return (
                f"No deploy_job configured for '{service}' (java_version={java_version}). "
                "Add deploy_job or deploy_jobs.{version} to services.json."
            )
        return None

    def _check_tomcat_supported(self, tomcat_version: int) -> Optional[str]:
        if not self._tomcat_resolver.is_supported(tomcat_version):
            return (
                f"Tomcat {tomcat_version} is not in supported_tomcat_versions "
                f"{self._supported_tomcat}. "
                "Add it to jenkins.yaml supported_tomcat_versions if intentional."
            )
        return None

    def _check_java_tomcat_compatible(self, java_version: int, tomcat_version: int) -> Optional[str]:
        expected = self._java_to_tomcat.get(java_version)
        if expected is not None and expected != tomcat_version:
            return (
                f"Java {java_version} maps to Tomcat {expected} in java_to_tomcat config "
                f"but tomcat_version={tomcat_version} was passed. "
                "Either update the service's tomcat_version override in services.json "
                "or correct the java_to_tomcat mapping in jenkins.yaml."
            )
        return None

    def _check_environment(self, environment: str) -> Optional[str]:
        if self._valid_envs and environment.lower() not in self._valid_envs:
            return (
                f"Unknown environment '{environment}'. "
                f"Valid: {self._valid_envs}"
            )
        return None
