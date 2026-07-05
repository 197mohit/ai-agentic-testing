"""JiraWorker — consumes workflow.requested, fetches Jira ticket, emits jira.fetched."""
from __future__ import annotations

import logging

from ..agents.jira_agent import JiraAgent
from ..core.kafka_config import get_topic
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db
from .base_worker import BaseWorker, TransientError

logger = logging.getLogger(__name__)


class JiraWorker(BaseWorker):
    topic_in = get_topic("workflow_requested")
    topic_out = get_topic("jira_fetched")
    stage_name = "jira"
    group_key = "jira"

    def process(self, event: QACopilotEvent) -> dict:
        logger.info("[%s] fetching Jira ticket %s", event.run_id[:8], event.jira_id)
        try:
            agent = JiraAgent()
            issue = agent.fetch(event.jira_id)
        except Exception as e:
            # Treat all network/HTTP errors (429, 503, timeout, connection reset) as transient.
            # Only hard config errors (missing URL/token) will propagate as fatal.
            err = str(e)
            if "JIRA_URL not configured" in err or "JIRA_EMAIL" in err or "JIRA_TOKEN" in err:
                raise  # fatal config error — no point retrying
            raise TransientError(err)

        svc = (
            event.service
            or event.metadata.get("service")
            or (issue.components[0].lower().replace(" ", "-") if issue.components else "")
        )
        if not svc:
            raise ValueError(f"Cannot determine service for {event.jira_id}")

        branch = issue.branch or agent.client.branch_from_issue_body(issue)

        # propagate service into the event so downstream workers have it
        event.service = svc
        db.update_run(event.run_id, service=svc)

        from ..core.bitbucket_client import resolve_service_pr_url

        jira_pr = issue.pr_url
        pr_url = resolve_service_pr_url(svc, branch, jira_pr)

        # Prefer PR source branch when linked PR matches service (fixes stale Jira dev-info slugs).
        if pr_url:
            try:
                from ..core.pr_reader import PRReader
                from ..core.bitbucket_client import pr_url_belongs_to_service

                if pr_url_belongs_to_service(pr_url, svc):
                    pr_data = PRReader().read(pr_url)
                    if pr_data.head_branch:
                        branch = pr_data.head_branch
                        logger.info(
                            "[%s] branch from PR head: %s (%s)",
                            event.run_id[:8],
                            branch,
                            pr_url,
                        )
            except Exception as exc:
                logger.debug("[%s] PR head branch lookup skipped: %s", event.run_id[:8], exc)

        logger.info("[%s] ticket: %s | status: %s | service: %s | branch: %s",
                    event.run_id[:8], issue.summary[:60], issue.status, svc, branch or "none")
        if pr_url and pr_url != jira_pr:
            logger.info("[%s] PR resolved via branch lookup: %s", event.run_id[:8], pr_url)
        elif branch and not pr_url:
            logger.info("[%s] no service PR for branch %r (service=%s)", event.run_id[:8], branch, svc)
        elif jira_pr and not pr_url:
            logger.warning(
                "[%s] ignored Jira PR (wrong repo): %s — service=%s branch=%s",
                event.run_id[:8],
                jira_pr,
                svc,
                branch or "none",
            )

        return {
            "key": issue.key,
            "summary": issue.summary,
            "status": issue.status,
            "components": issue.components,
            "labels": issue.labels,
            "branch": branch,
            "pr_url": pr_url,
            "assignee": issue.assignee,
            "comments": issue.comments[-20:],
            "service": svc,
            "description": issue.description[:3000],
        }


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    JiraWorker().run()
