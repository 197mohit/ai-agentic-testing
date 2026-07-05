"""Generates QA scope and test case suggestions from a Jira ticket."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..core.context_loader import load_framework_context, load_cookbook, load_service_memory
from ..core.jira_client import JiraIssue
from ..core.service_skill import get_skill, skill_exists
from ..llm.phases import QA_PLAN_BASIC
from ..llm.router import get_provider_for_phase
from ..utils.output_writer import write_qa_plan


class QAAgent:
    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    def plan(self, issue: JiraIssue, diff_summary: str = "", service: Optional[str] = None) -> Path:
        llm = get_provider_for_phase(QA_PLAN_BASIC, llm_override=self.llm_override)
        context = load_framework_context()
        service_name = service or (issue.components[0].lower().replace(" ", "-") if issue.components else "unknown")
        service_memory = load_service_memory(service_name)
        cookbook = load_cookbook(service=service_name)
        service_flows = get_skill(service_name).flows() if skill_exists(service_name) else ""

        skill_block = ""
        if cookbook or service_flows:
            skill_block = "\n### SERVICE SKILL\n"
            if cookbook:
                skill_block += f"#### Cookbook\n{cookbook[:3000]}\n\n"
            if service_flows:
                skill_block += f"#### Business Flows\n{service_flows[:2000]}\n"

        prompt = (
            f"You are a senior QA engineer for Paytm Payment Gateway.\n\n"
            f"### Global Context\n{context[:4000]}\n\n"
            f"### Service Memory\n{service_memory}\n"
            f"{skill_block}\n"
            f"### Jira Ticket\n"
            f"Key: {issue.key}\n"
            f"Summary: {issue.summary}\n"
            f"Status: {issue.status}\n"
            f"Components: {', '.join(issue.components)}\n"
            f"Branch: {issue.branch or 'unknown'}\n"
            f"Description: {issue.description[:2000]}\n\n"
            f"### Diff Summary\n{diff_summary}\n\n"
            "Generate a structured QA plan:\n\n"
            "## 1. QA Scope\n"
            "## 2. API Test Cases (with endpoint, method, payload hints)\n"
            "## 3. UI Test Cases (if applicable)\n"
            "## 4. DB Validation Points\n"
            "## 5. Regression Risk Areas\n"
            "## 6. Suggested TestNG Suite\n"
            "## 7. Priority (P0/P1/P2) for each test case\n\n"
            "Do NOT generate generic test cases. Base everything on the actual diff, "
            "ticket context, and the service skill cookbook/flows above."
        )
        resp = llm.complete(prompt)
        return write_qa_plan(issue.key, resp.text)
