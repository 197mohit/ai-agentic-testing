"""QAWorker — consumes diff.done, generates QA plan, emits qa.plan.done."""
from __future__ import annotations

import logging

from ..agents.context_test_agent import ContextTestAgent
from ..agents.jira_agent import JiraAgent
from ..agents.qa_agent import QAAgent
from ..core.kafka_config import get_topic
from ..core.run_state import load_artifact
from ..core.jira_client import JiraIssue
from ..events.schema import QACopilotEvent
from ..llm.gemini_provider import GeminiQuotaExhaustedError, is_gemini_quota_exhausted
from .base_worker import BaseWorker, TransientError

_CONTEXT_READY_TOPIC = get_topic("context_ready")

logger = logging.getLogger(__name__)


class QAWorker(BaseWorker):
    topic_in = get_topic("diff_done")
    topic_out = get_topic("qa_plan_done")
    stage_name = "qa_plan"
    group_key = "qa"

    def _emit(self, event: QACopilotEvent, payload: dict) -> None:
        if event.batch_id:
            # Batch run → route to context.ready (ContextBarrierWorker handles synchronization)
            out = event.next("context.ready", self.stage_name, payload)
            self._produce(_CONTEXT_READY_TOPIC, out)
        else:
            # Single-Jira → default (qa.plan.done → ScaffoldWorker)
            super()._emit(event, payload)

    def _on_stage_done(self, event: QACopilotEvent, payload: dict) -> None:
        if payload.get("type") == "context_test" and payload.get("output_path"):
            from pathlib import Path as _P
            from ..agents.context_test_agent import _post_test_cases_to_jira
            _post_test_cases_to_jira(event.jira_id, _P(payload["output_path"]))

    def process(self, event: QACopilotEvent) -> dict:
        llm_override = event.metadata.get("llm")
        full = event.metadata.get("full", False)
        diff_payload = event.payload

        logger.info("[%s] mode: %s | diff skipped: %s | llm: %s",
                    event.run_id[:8], "full context" if full else "qa plan",
                    diff_payload.get("skipped", False), llm_override or "default")

        # Re-fetch Jira issue (needed by QAAgent / ContextTestAgent)
        jira_art = load_artifact(event.run_id, "jira")
        if jira_art:
            logger.info("[%s] loading Jira issue from artifact cache", event.run_id[:8])
            issue = _dict_to_issue(jira_art)
        else:
            logger.info("[%s] artifact cache miss — re-fetching %s from Jira", event.run_id[:8], event.jira_id)
            try:
                agent = JiraAgent()
                issue = agent.fetch(event.jira_id)
            except Exception as e:
                raise TransientError(str(e))

        diff_summary = diff_payload.get("summary", "")

        # Load design doc test cases produced by DesignDocWorker (parallel, jira_fetched listener).
        # Brief polling covers the rare race condition where diff pipeline finishes before
        # design_doc_worker completes (fast repo pull + no LLM diff summary).
        # max.poll.interval.ms for the qa group is 600s — 16s wait is negligible.
        import time as _time
        design_doc_art = None
        for _ in range(8):
            design_doc_art = load_artifact(event.run_id, "design_doc")
            if design_doc_art is not None:
                break
            _time.sleep(2)
        design_test_cases = (design_doc_art or {}).get("test_cases_en", "")
        if design_test_cases:
            logger.info(
                "[%s] design doc test cases loaded (%d chars, fallback=%s)",
                event.run_id[:8], len(design_test_cases),
                (design_doc_art or {}).get("fallback_used", False),
            )
        else:
            logger.info("[%s] design_doc artifact not ready or empty — proceeding without it", event.run_id[:8])

        # Warn when the diff stage was skipped — QA plan will be generated from Jira
        # description only, with no code context. Tests may not reflect actual changes.
        if diff_payload.get("skipped") or not diff_payload.get("changed_files"):
            logger.warning(
                "[%s] diff is empty or skipped — QA plan will have NO code context. "
                "Check that the service repo branch was checked out correctly.",
                event.run_id[:8],
            )

        if full:
            logger.info("[%s] running ContextTestAgent (full analysis)", event.run_id[:8])
            ctx_agent = ContextTestAgent(llm_override=llm_override)

            # Load full_diff from disk if DiffWorker wrote it (avoids Kafka size limits)
            full_diff = ""
            full_diff_path = diff_payload.get("full_diff_path", "")
            if full_diff_path:
                from pathlib import Path as _Path
                p = _Path(full_diff_path)
                if p.exists():
                    full_diff = p.read_text(encoding="utf-8", errors="ignore")
                    logger.info("[%s] loaded full_diff from %s (%d chars)", event.run_id[:8], full_diff_path, len(full_diff))
                else:
                    logger.warning("[%s] full_diff_path not found on disk: %s", event.run_id[:8], full_diff_path)

            try:
                out_path, skill_meta = ctx_agent.analyze(
                    issue=issue,
                    service=event.service,
                    diff_stat=diff_payload.get("stat", ""),
                    full_diff=full_diff,
                    changed_files=diff_payload.get("changed_files", []),
                    commit_log=diff_payload.get("commit_log", ""),
                    base_branch=diff_payload.get("base_branch", "master"),
                    diff_summary=diff_summary,  # Phase 3 LLM summary → pre-analysis block
                    source=diff_payload.get("source", "git_diff"),
                    confidence=diff_payload.get("confidence", 0.0),
                    pr_url=diff_payload.get("pr_url"),
                    pr_title=diff_payload.get("pr_title", ""),
                    pr_description=diff_payload.get("pr_description", ""),
                    pr_state=diff_payload.get("pr_state", ""),
                    pr_author=diff_payload.get("pr_author", ""),
                    pr_merged_at=diff_payload.get("pr_merged_at"),
                    reviewer_comments=diff_payload.get("reviewer_comments", []),
                    unresolved_comment_count=diff_payload.get("unresolved_comment_count", 0),
                    fallback_reason=diff_payload.get("fallback_reason"),
                    design_test_cases=design_test_cases,
                )
            except GeminiQuotaExhaustedError:
                raise
            except Exception as e:
                if is_gemini_quota_exhausted(e):
                    raise GeminiQuotaExhaustedError(str(e)) from e
                raise TransientError(str(e))

            logger.info("[%s] context test written → %s", event.run_id[:8], out_path)
            return {"type": "context_test", "output_path": str(out_path), **skill_meta}
        else:
            logger.info("[%s] running QAAgent — generating QA plan", event.run_id[:8])
            try:
                qa_agent = QAAgent(llm_override=llm_override)
                out_path = qa_agent.plan(issue, diff_summary=diff_summary, service=event.service)
            except GeminiQuotaExhaustedError:
                raise
            except Exception as e:
                if is_gemini_quota_exhausted(e):
                    raise GeminiQuotaExhaustedError(str(e)) from e
                raise TransientError(str(e))
            logger.info("[%s] QA plan written → %s", event.run_id[:8], out_path)
            return {"type": "qa_plan", "output_path": str(out_path)}


def _dict_to_issue(d: dict) -> JiraIssue:
    return JiraIssue(
        key=d.get("key", ""),
        summary=d.get("summary", ""),
        status=d.get("status", ""),
        description=d.get("description", ""),
        assignee=d.get("assignee"),
        components=d.get("components", []),
        labels=d.get("labels", []),
        branch=d.get("branch"),
        pr_url=d.get("pr_url"),
        comments=d.get("comments", []),
        raw={},
    )


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    QAWorker().run()
