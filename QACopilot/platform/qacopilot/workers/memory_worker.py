"""MemoryWorker — consumes deployment terminal topics, updates memory, emits memory.updated."""
from __future__ import annotations

import logging

from ..agents.memory_agent import MemoryAgent
from ..core.kafka_config import get_topic
from ..core.run_state import complete_run
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db
from .base_worker import BaseWorker, TransientError

logger = logging.getLogger(__name__)


class MemoryWorker(BaseWorker):
    topic_in = [
        get_topic("deployment_completed"),
        get_topic("deployment_failed"),
    ]
    topic_out = get_topic("memory_updated")
    stage_name = "memory"
    group_key = "memory"

    def process(self, event: QACopilotEvent) -> dict:
        skip_memory = event.metadata.get("skip_memory", False)
        llm_override = event.metadata.get("llm")
        service = event.service

        logger.info("[%s] service: %s | skip_memory: %s", event.run_id[:8], service, skip_memory)

        if skip_memory or not service:
            reason = "skip_memory flag" if skip_memory else "no service in event"
            logger.info("[%s] memory update skipped — %s", event.run_id[:8], reason)
            result = {"service": service, "skipped": True, "reason": reason}
        else:
            try:
                logger.info("[%s] updating memory for service: %s", event.run_id[:8], service)
                from ..core.config import get_platform_root

                def _run_memory_update() -> object:
                    agent = MemoryAgent(llm_override=llm_override)
                    return agent.update(
                        service=service,
                        ticket_id=event.jira_id,
                    )

                try:
                    import filelock as _fl
                except ImportError:
                    logger.warning(
                        "[%s] filelock not installed — run: pip install -r requirements.txt "
                        "(from QACopilot/) or pip install filelock. Proceeding without cross-process lock.",
                        event.run_id[:8],
                    )
                    mem_path = _run_memory_update()
                else:
                    _lock_path = get_platform_root() / "memory" / f".{service}.lock"
                    _lock_path.parent.mkdir(parents=True, exist_ok=True)
                    with _fl.FileLock(str(_lock_path), timeout=300):
                        mem_path = _run_memory_update()
                logger.info("[%s] memory updated → %s", event.run_id[:8], mem_path)
                result = {"service": service, "memory_path": str(mem_path), "skipped": False}
            except Exception as e:
                err_str = str(e)
                if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "quota" in err_str.lower():
                    logger.warning("[%s] memory skipped — LLM quota exhausted: %s", event.run_id[:8], err_str[:200])
                    result = {"service": service, "skipped": True, "reason": "llm_quota_exhausted"}
                else:
                    raise TransientError(err_str)

        return result

    def _on_stage_done(self, event: QACopilotEvent, payload: dict) -> None:
        updated = db.try_complete_run(event.run_id)
        # Always sync file-layer run_meta.json regardless of DB transition outcome.
        # If DB was already terminal (updated=False), the file state may still lag.
        complete_run(event.run_id)
        if updated:
            logger.info("[%s] ── run complete ──", event.run_id[:8])
        else:
            logger.info(
                "[%s] memory done — run already in terminal state (deployment may have failed)",
                event.run_id[:8],
            )

        try:
            from ..hooks.post_execution import run_post_execution_hooks

            run_row = db.get_run(event.run_id) or {}
            run_status = str(run_row.get("status") or "completed")
            run_post_execution_hooks(
                run_id=event.run_id,
                jira_id=event.jira_id,
                status=run_status,
            )
        except Exception as hook_err:
            logger.warning(
                "[%s] post_execution hook failed (non-fatal): %s",
                event.run_id[:8],
                hook_err,
            )

        # Batch runs: mark generation done and clean up the isolated worktree.
        if event.batch_id:
            db.update_batch_member(event.run_id, generation_status="completed")
            if event.service:
                self._cleanup_worktree(event)

    def _cleanup_worktree(self, event: QACopilotEvent) -> None:
        try:
            from ..core.config import get_service_repo_path, get_service_worktree_path
            from ..core.git_client import GitClient
            main_path = get_service_repo_path(event.service)
            worktree_path = get_service_worktree_path(event.service, event.run_id)
            if main_path.exists():
                GitClient.remove_worktree(main_path, worktree_path)
        except Exception as wt_err:
            logger.warning("[%s] worktree cleanup failed (non-fatal): %s", event.run_id[:8], wt_err)


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    MemoryWorker().run()
