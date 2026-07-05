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

        # Fetch parent once — used for branch fallback AND design doc URL extraction
        parent_issue = agent.client.get_parent_issue(event.jira_id)

        if not branch and parent_issue and parent_issue.branch:
            logger.info(
                "[%s] branch derived from parent epic: %s",
                event.run_id[:8], parent_issue.branch,
            )
            branch = parent_issue.branch

        # Extract Confluence design doc URLs from child + parent descriptions
        child_urls = agent.client.extract_design_doc_urls(issue.description or "")
        parent_urls = agent.client.extract_design_doc_urls(
            parent_issue.description if parent_issue else ""
        )
        # Merge — child takes precedence, parent fills gaps (dedup by page_id)
        seen_pids = {u["page_id"] for u in child_urls}
        merged_urls = list(child_urls)
        for u in parent_urls:
            if u["page_id"] not in seen_pids:
                seen_pids.add(u["page_id"])
                merged_urls.append(u)
        if merged_urls:
            logger.info(
                "[%s] design doc URLs found: %s",
                event.run_id[:8],
                [f"{u['label']}:{u['page_id']}" for u in merged_urls],
            )

        child_component = issue.components[0] if issue.components else ""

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

        from .ta_doc_helpers import trigger_ta_doc_generation

        ta_doc = trigger_ta_doc_generation(
            event.jira_id,
            run_id=event.run_id,
            log_run_id=event.run_id[:8],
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
            "ta_doc": {
                "success": ta_doc.get("success"),
                "skipped": ta_doc.get("skipped"),
                "error": ta_doc.get("error"),
                "reason": ta_doc.get("reason"),
            },
            # Design doc extraction — consumed by DesignDocWorker
            "design_doc_urls": merged_urls,
            "parent_key": parent_issue.key if parent_issue else None,
            "parent_description": (parent_issue.description[:3000] if parent_issue else ""),
            "child_component": child_component,
        }


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    JiraWorker().run()
