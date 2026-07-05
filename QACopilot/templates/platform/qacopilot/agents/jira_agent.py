"""Fetches and enriches Jira ticket data."""
from __future__ import annotations

from typing import List, Optional

from ..core.jira_client import JiraClient, JiraIssue


class JiraAgent:
    def __init__(self) -> None:
        self._client: Optional[JiraClient] = None

    @property
    def client(self) -> JiraClient:
        if self._client is None:
            self._client = JiraClient()
        return self._client

    def fetch(self, ticket: str) -> JiraIssue:
        issue = self.client.get_issue(ticket)
        svc = issue.components[0].lower().replace(" ", "-") if issue.components else ""
        try:
            from ..core.bitbucket_client import resolve_service_pr_url

            issue.pr_url = resolve_service_pr_url(svc, issue.branch, issue.pr_url)
        except Exception:
            pass
        return issue

    def ready_for_qa(self, project: str = "PG", max_results: int = 20) -> List[JiraIssue]:
        return self.client.get_ready_for_qa_issues(project=project, max_results=max_results)

    def summarize(self, issue: JiraIssue) -> str:
        lines = [
            f"**Ticket:** {issue.key}",
            f"**Summary:** {issue.summary}",
            f"**Status:** {issue.status}",
            f"**Assignee:** {issue.assignee or 'Unassigned'}",
            f"**Components:** {', '.join(issue.components) or 'None'}",
            f"**Labels:** {', '.join(issue.labels) or 'None'}",
            f"**Branch:** {issue.branch or 'Not found in comments'}",
            f"**PR:** {issue.pr_url or 'Not found in comments'}",
            f"**Comments ({len(issue.comments)}):**",
        ]
        for i, comment in enumerate(issue.comments[:5], 1):
            preview = comment[:200].replace("\n", " ")
            lines.append(f"  {i}. {preview}")
        return "\n".join(lines)
