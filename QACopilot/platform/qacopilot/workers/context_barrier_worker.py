"""ContextBarrierWorker — synchronization gate between context prep and test generation.

Subscribes to: qacopilot.context.ready  (QAWorker output for batch runs)
Publishes to:  qacopilot.generation.requested  (ScaffoldWorker input for batch runs)

For each incoming context.ready event:
  - Marks that run's context as ready in batch_run_members.
  - If all sibling runs are now ready → atomically advances batch to 'generating'
    and publishes generation.requested for every ready run.
  - If siblings still pending → saves skipped artifact and waits.

Single-Jira runs (batch_id=None) never reach this worker.
"""
from __future__ import annotations

import json
import logging
import time as _time

from ..core.kafka_config import get_topic
from ..core.run_state import load_artifact
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db
from .base_worker import BaseWorker

logger = logging.getLogger(__name__)


class ContextBarrierWorker(BaseWorker):
    topic_in = get_topic("context_ready")
    topic_out = get_topic("generation_requested")
    stage_name = "context_barrier"
    group_key = "context_barrier"

    # B1: bounds for the in-memory fired-runs registry
    _FIRED_RUNS_TTL_SECS: int = 3600   # evict entries older than 1 hour
    _FIRED_RUNS_MAX_SIZE: int = 5000   # hard cap on total entries

    def __init__(self) -> None:
        super().__init__()
        # B1: run_id → monotonic timestamp when added.  Dict replaces unbounded set.
        self._fired_runs: dict[str, float] = {}

    def _clean_fired_runs(self) -> None:
        """B1: Evict TTL-expired entries; if still over cap, drop the oldest."""
        cutoff = _time.monotonic() - self._FIRED_RUNS_TTL_SECS
        self._fired_runs = {k: v for k, v in self._fired_runs.items() if v > cutoff}
        if len(self._fired_runs) > self._FIRED_RUNS_MAX_SIZE:
            by_age = sorted(self._fired_runs.items(), key=lambda t: t[1])
            self._fired_runs = dict(by_age[-self._FIRED_RUNS_MAX_SIZE:])

    def process(self, event: QACopilotEvent) -> dict:
        batch_id = event.batch_id
        if not batch_id:
            logger.warning("[%s] context_barrier: event has no batch_id — skipping", event.run_id[:8])
            return {"skipped": True, "reason": "no_batch_id"}

        ready_run_ids = db.try_advance_batch_to_generation(batch_id, event.run_id)

        if not ready_run_ids:
            batch = db.get_batch(batch_id) or {}

            # Crash-recovery: batch is already 'generating' but generation events were
            # never published (worker crashed between the atomic DB transition and the
            # Kafka produce loop). Without this path the batch stays stuck in 'generating'
            # until the 4-hour housekeeping timeout.
            if (
                batch.get("status") == "generating"
                and not batch.get("generation_events_published")
            ):
                recovered_ids = db.get_ready_run_ids_for_batch(batch_id)
                if recovered_ids:
                    logger.warning(
                        "[BATCH %s] crash-recovery: status=generating flag=0 — re-firing barrier "
                        "for %d run(s): %s",
                        batch_id[:8], len(recovered_ids), [r[:8] for r in recovered_ids],
                    )
                    self._clean_fired_runs()
                    self._fired_runs[event.run_id] = _time.monotonic()
                    return {
                        "barrier_fired": True,
                        "batch_id": batch_id,
                        "fired_run_ids": recovered_ids,
                    }

            logger.info(
                "[BATCH %s] barrier pending — %s/%s contexts ready",
                batch_id[:8],
                batch.get("context_ready_count", "?"),
                batch.get("total_count", "?"),
            )
            return {"skipped": True, "reason": "barrier_pending"}

        logger.info(
            "[BATCH %s] ── BARRIER FIRED ── firing generation for %d run(s): %s",
            batch_id[:8],
            len(ready_run_ids),
            [r[:8] for r in ready_run_ids],
        )
        # B1: register firing with timestamp so _emit() knows to proceed.
        self._clean_fired_runs()
        self._fired_runs[event.run_id] = _time.monotonic()
        return {
            "barrier_fired": True,
            "batch_id": batch_id,
            "fired_run_ids": ready_run_ids,
        }

    def _emit(self, event: QACopilotEvent, payload: dict) -> None:
        if not payload.get("barrier_fired"):
            return

        gen_topic = get_topic("generation_requested")
        batch_id = payload.get("batch_id", event.batch_id or "?")

        # B1: always remove from in-memory registry (keeps dict bounded regardless of path).
        fired_by_process = event.run_id in self._fired_runs
        self._fired_runs.pop(event.run_id, None)

        # B4: DB flag is the authoritative idempotency gate.
        # - flag=1: all events already published (normal re-delivery) → skip.
        # - flag=0 + fired_by_process: first fire in this process → publish.
        # - flag=0 + NOT fired_by_process: process restarted mid-publish → re-publish missed events.
        batch = db.get_batch(batch_id) or {}
        if batch.get("generation_events_published"):
            logger.info(
                "[BATCH %s] generation events already published (flag=1) — skipping re-emission for %s",
                batch_id[:8], event.run_id[:8],
            )
            return

        if not fired_by_process:
            logger.info(
                "[BATCH %s] re-publishing generation events after restart (flag=0, not in fired_runs) for %s",
                batch_id[:8], event.run_id[:8],
            )

        for run_id in payload.get("fired_run_ids", []):
            run = db.get_run(run_id)
            if not run:
                logger.error("[BATCH %s] run %s missing — skipping generation", batch_id[:8], run_id[:8])
                continue

            qa_artifact = load_artifact(run_id, "qa_plan")
            if not qa_artifact:
                logger.error(
                    "[BATCH %s] qa_plan artifact missing for run %s — marking failed",
                    batch_id[:8], run_id[:8],
                )
                db.update_run(run_id, status="failed", error="qa_plan artifact missing at generation time",
                              current_stage="failed")
                db.update_batch_member(run_id, generation_status="failed")
                continue

            config = json.loads(run.get("config") or "{}")
            out = QACopilotEvent(
                event_type="generation.requested",
                jira_id=run["jira_id"],
                run_id=run_id,
                service=run.get("service") or "",
                stage="qa_plan",
                payload=qa_artifact,
                metadata={
                    "llm": config.get("llm"),
                    "skip_memory": config.get("skip_memory", False),
                    "max_repair_attempts": config.get("max_repair_attempts", 1),
                    "compile_gate_enabled": config.get("compile_gate_enabled", True),
                    "environment": config.get("environment"),
                },
                batch_id=batch_id,
            )
            self._produce(gen_topic, out)
            logger.info(
                "[BATCH %s] → generation.requested for run %s (%s)",
                batch_id[:8], run_id[:8], run["jira_id"],
            )

        # B4: mark published only AFTER the loop so a crash mid-loop leaves flag=0,
        # allowing a clean re-publish on the next re-delivery.
        db.mark_generation_published(batch_id)
        logger.info("[BATCH %s] generation_events_published flag set", batch_id[:8])


if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO)
    ContextBarrierWorker().run()
