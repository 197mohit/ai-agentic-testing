"""
DeploymentParser — convert NLP deployment commands or event dicts into a
structured DeploymentPayload.  No LLM required: deterministic regex + service
registry lookup.

Handles inputs like:
  "deploy theia on qa12 using RU_2_Feb_2026 and run merchantstatus.xml from qa_pg2157_tests"
  "run pipeline on qa12, deploy theia with branch RU_2_Feb_2026, SuiteFileName temp/PG-2157.xml"
  {"service": "theia", "environment": "qa12", "service_branch": "...", ...}  ← already structured
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class DeploymentPayload:
    service: str
    environment: str
    service_branch: str
    automation_branch: str        # pgp_automation branch (e.g. "PG-2157-branch")
    suite_xml: str                # relative path, e.g. "temp/PG-2157.xml"
    jira_id: Optional[str] = None
    correlation_id: Optional[str] = None   # QACopilot run_id
    # JenkinsMCP service key — may differ from `service` (the QACopilot services.yaml key).
    # e.g. service="ui" → jenkinsmcp_service="checkoutjs" to avoid fuzzy-match collisions.
    jenkinsmcp_service: str = ""
    # Java + Tomcat versions resolved from services.json by RuntimeStackResolver.
    # None on construction — JenkinsAgent fills both before dispatch.
    java_version: Optional[int] = None
    tomcat_version: Optional[int] = None

    def validate(self) -> list[str]:
        errors = []
        if not self.service:
            errors.append("service is required")
        if not self.environment:
            errors.append("environment is required")
        if not self.service_branch:
            errors.append("service_branch is required")
        if not self.automation_branch:
            errors.append("automation_branch is required")
        if not self.suite_xml:
            errors.append("suite_xml is required")
        if self.suite_xml and not self.suite_xml.endswith(".xml"):
            errors.append(f"suite_xml must end with .xml, got: {self.suite_xml!r}")
        return errors


# ── patterns ──────────────────────────────────────────────────────────────────

_ENV_RE = re.compile(
    r'\b(qa\d{1,2}|preprod|uat|staging)\b',
    re.IGNORECASE,
)
_XML_RE = re.compile(
    r'\b((?:temp/)?[\w\-]+\.xml)\b',
    re.IGNORECASE,
)
# service_branch: word(s) after "using", "with branch", "service branch", "service_branch", "deploy branch"
_SVC_BRANCH_RE = re.compile(
    r'(?:using|(?:with|deploy|service)[\s_-]+branch)\s+([A-Za-z0-9_\-/.]+)',
    re.IGNORECASE,
)
# automation / test branch: after "from", "test branch", "test-branch", "automation branch"
_AUTO_BRANCH_RE = re.compile(
    r'(?:from|(?:test|automation)[\s_-]+branch)\s+([A-Za-z0-9_\-/.]+)',
    re.IGNORECASE,
)
# jira ticket key
_JIRA_RE = re.compile(r'\b([A-Z]+-\d+)\b')


class DeploymentParser:
    """
    Parses NLP text or a structured dict into a DeploymentPayload.

    Service names are fuzzy-matched against JenkinMCP's services.json via
    ServiceRegistry — the same registry used by the Jenkins agent. This means
    any service that Jenkins knows about is automatically supported here too.
    """

    def __init__(self) -> None:
        self._services: list[str] = self._load_service_names()

    @staticmethod
    def _load_service_names() -> list[str]:
        """Load service names from JenkinMCP's services.json (best-effort)."""
        try:
            from ..integrations.jenkinsmcp.client import _get_agent_dir
            import json
            agent_dir = _get_agent_dir()
            svc_file = agent_dir / "services.json"
            if svc_file.exists():
                return list(json.loads(svc_file.read_text()).keys())
        except Exception:
            pass
        return []

    def parse(self, source: str | dict) -> DeploymentPayload:
        """
        Parse NLP text or a pre-structured dict into DeploymentPayload.

        Structured dict (from Kafka event payload) is returned as-is with
        light normalization. NLP text goes through regex extraction.
        """
        if isinstance(source, dict):
            return self._from_dict(source)
        return self._from_nlp(str(source))

    def _from_dict(self, d: dict) -> DeploymentPayload:
        raw_jv = d.get("java_version")
        raw_tv = d.get("tomcat_version")
        return DeploymentPayload(
            service=d.get("service", ""),
            environment=d.get("environment", ""),
            service_branch=d.get("service_branch", ""),
            automation_branch=d.get("automation_branch", ""),
            suite_xml=self._normalise_xml(d.get("suite_xml", "")),
            jira_id=d.get("jira_id"),
            correlation_id=d.get("correlation_id"),
            java_version=int(raw_jv) if raw_jv is not None else None,
            tomcat_version=int(raw_tv) if raw_tv is not None else None,
        )

    def _from_nlp(self, text: str) -> DeploymentPayload:
        environment = self._extract_env(text)
        service = self._extract_service(text)
        service_branch = self._extract_svc_branch(text)
        auto_branch = self._extract_auto_branch(text)
        suite_xml = self._extract_xml(text)
        jira_id = self._extract_jira(text)

        # If automation_branch not found and we have a jira_id, derive it
        if not auto_branch and jira_id:
            try:
                from ..core.pgp_git_client import branch_name_for
                auto_branch = branch_name_for(jira_id)
            except Exception:
                auto_branch = f"{jira_id}-branch"

        return DeploymentPayload(
            service=service,
            environment=environment,
            service_branch=service_branch,
            automation_branch=auto_branch,
            suite_xml=self._normalise_xml(suite_xml),
            jira_id=jira_id,
        )

    # ── field extractors ──────────────────────────────────────────────────────

    def _extract_env(self, text: str) -> str:
        m = _ENV_RE.search(text)
        return m.group(1).lower() if m else ""

    def _extract_service(self, text: str) -> str:
        """Fuzzy match against known services (longest match wins)."""
        lower = text.lower()
        # Exact match first
        for svc in self._services:
            if re.search(r'\b' + re.escape(svc) + r'\b', lower):
                return svc
        # Partial match (service name is substring of a word in text or vice-versa)
        for svc in sorted(self._services, key=len, reverse=True):
            if svc in lower or any(w in svc for w in lower.split() if len(w) > 3):
                return svc
        # Fallback: word after "deploy" keyword
        m = re.search(r'deploy\s+([A-Za-z0-9_\-]+)', text, re.IGNORECASE)
        return m.group(1).lower() if m else ""

    def _extract_svc_branch(self, text: str) -> str:
        m = _SVC_BRANCH_RE.search(text)
        return m.group(1) if m else ""

    def _extract_auto_branch(self, text: str) -> str:
        m = _AUTO_BRANCH_RE.search(text)
        return m.group(1) if m else ""

    def _extract_xml(self, text: str) -> str:
        m = _XML_RE.search(text)
        return m.group(1) if m else ""

    def _extract_jira(self, text: str) -> Optional[str]:
        m = _JIRA_RE.search(text)
        return m.group(1) if m else None

    @staticmethod
    def _normalise_xml(xml: str) -> str:
        """Ensure suite_xml uses the correct relative path format: temp/<name>.xml"""
        if not xml:
            return xml
        # Strip any leading slash
        xml = xml.lstrip("/")
        # Ensure it's under temp/ if it's just a bare filename
        if "/" not in xml:
            xml = f"temp/{xml}"
        return xml
