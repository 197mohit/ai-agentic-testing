"""DLQ Consumer — reads dead-letter events, stores in SQLite, supports requeue."""
from __future__ import annotations

import json
import logging
import threading
import time as _time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# B6: stages that are safe to auto-retry once after a 30-minute cooling period.
# These are idempotent and transient-failure-prone; scaffold/jenkins are excluded
# because they have side effects (git writes, Jenkins pipelines).
_AUTO_RETRY_STAGES: tuple = ("diff", "repo", "memory")
_AUTO_RETRY_DELAY_MINUTES: int = 30
_AUTO_RETRY_INTERVAL_SECS: int = 300  # scan every 5 min

# Stage → input topic key mapping (for requeue routing).
#
# "deployment" routes to "deployment_requested" — consumed by ManualDeploymentWorker.
# For automated pipeline failures (JenkinsWorker consuming scaffold_done), the DLQ
# event stage is "scaffold" (set by ScaffoldWorker on emit), so routing goes through
# "qa_plan_done" → ScaffoldWorker (idempotent skip) → scaffold_done → JenkinsWorker.
#
# "memory" routes to "deployment_completed" because MemoryWorker now gates on the
# deployment terminal topics (deployment_completed / deployment_failed). Routing to
# scaffold_done would re-trigger the entire ScaffoldWorker → JenkinsWorker → MemoryWorker
# chain unnecessarily; routing to deployment_completed replays just the memory stage.
_STAGE_TOPIC_IN: dict[str, str] = {
    "jira":            "workflow_requested",
    "repo":            "jira_fetched",
    "diff":            "repo_ready",
    "qa_plan":         "diff_done",
    "context_barrier": "context_ready",       # re-enters barrier worker; idempotent if already fired
    "scaffold":        "qa_plan_done",
    "memory":          "deployment_completed",
    "deployment":      "deployment_requested",
    "verification":    "deployment_verified",   # deployment.verified events DLQ'd after regression retries
    "regression":        "deployment_verified",
}


class DLQConsumer:
    """Kafka consumer for qacopilot.dlq — persists dead events to SQLite."""

    def __init__(self) -> None:
        from confluent_kafka import Consumer
        from ..core.kafka_config import get_bootstrap_servers, get_consumer_group, get_topic
        from . import state as db

        self._topic = get_topic("dlq")
        self._db = db
        self._running = False
        self._consumer = Consumer({
            "bootstrap.servers": get_bootstrap_servers(),
            "group.id": get_consumer_group("orchestrator"),
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "broker.address.family": "v4",
        })

    def start_in_thread(self) -> threading.Thread:
        self._running = True
        t = threading.Thread(target=self._run, daemon=True, name="dlq-consumer")
        t.start()
        # B6: start auto-retry background thread alongside the main consumer.
        threading.Thread(target=self._auto_retry_loop, daemon=True, name="dlq-auto-retry").start()
        logger.info("DLQ consumer started — topic: %s", self._topic)
        return t

    def stop(self) -> None:
        self._running = False

    def _auto_retry_loop(self) -> None:
        """B6: Periodically auto-requeue dead events for safe-to-retry stages.

        Runs every _AUTO_RETRY_INTERVAL_SECS seconds. Only retries events that have been
        dead for at least _AUTO_RETRY_DELAY_MINUTES minutes and have never been requeued
        (status='dead'). requeue_event() sets status='requeued', giving a natural 1-retry cap.
        Excluded stages: scaffold, jenkins (side effects — git writes, Jenkins pipelines).
        """
        while self._running:
            _time.sleep(_AUTO_RETRY_INTERVAL_SECS)
            if not self._running:
                break
            try:
                cutoff = (
                    datetime.now(timezone.utc) - timedelta(minutes=_AUTO_RETRY_DELAY_MINUTES)
                ).isoformat()
                candidates = self._db.get_auto_retry_candidates(cutoff, _AUTO_RETRY_STAGES)
                for row in candidates:
                    try:
                        target = requeue_event(row["dlq_id"])
                        logger.info(
                            "DLQ auto-retry: [%s] ticket=%s stage=%s → %s",
                            row["run_id"][:8], row["jira_id"], row["stage"], target,
                        )
                    except Exception as e:
                        logger.warning(
                            "DLQ auto-retry failed for dlq_id=%s: %s", row["dlq_id"], e,
                        )
            except Exception as e:
                logger.warning("DLQ auto-retry scan failed: %s", e)

    def _run(self) -> None:
        self._consumer.subscribe([self._topic])
        try:
            while self._running:
                msg = self._consumer.poll(timeout=1.0)
                if msg is None:
                    continue
                if msg.error():
                    logger.error("DLQ consumer error: %s", msg.error())
                    continue
                self._handle(msg)
        finally:
            self._consumer.close()

    def _handle(self, msg) -> None:
        from ..events.schema import QACopilotEvent
        try:
            event = QACopilotEvent.from_json(msg.value())
        except Exception as e:
            logger.error("DLQ: failed to deserialize message: %s", e)
            self._consumer.commit(message=msg)
            return

        # G2: use event_id as dlq_id so INSERT OR IGNORE is idempotent on crash+restart.
        # A crashed handler that re-delivers the same Kafka message produces the same
        # event_id, so the second INSERT is silently ignored instead of creating a
        # duplicate DLQ row with a different UUID.
        dlq_id = event.event_id
        now = datetime.now(timezone.utc).isoformat()
        self._db.add_dlq_event(
            dlq_id=dlq_id,
            event_id=event.event_id,
            run_id=event.run_id,
            jira_id=event.jira_id,
            stage=event.stage,
            error=event.error or "unknown",
            received_at=now,
            event_json=event.to_json(),
        )
        logger.warning(
            "DLQ ← [%s] ticket=%s stage=%s retries=%d error=%s",
            event.run_id[:8], event.jira_id, event.stage,
            event.retry_count, (event.error or "")[:120],
        )
        # G3: unblock the context barrier for remaining batch members.
        # When a context-stage event is dead-lettered, the barrier would hang forever
        # waiting for this member's context_status to leave 'pending'.  Marking it
        # failed here lets the barrier fire (best_effort) or fail the whole batch
        # (require_all) immediately, without waiting for the 2-hour housekeeping timeout.
        try:
            self._db.fail_batch_member_for_run(event.run_id)
        except Exception as exc:
            logger.warning("DLQ: fail_batch_member_for_run failed for run %s: %s", event.run_id[:8], exc)
        self._consumer.commit(message=msg)


def requeue_event(dlq_id: str) -> str:
    """Republish a DLQ event back to the correct input topic. Returns the target topic name."""
    from confluent_kafka import Producer
    from ..core.kafka_config import get_bootstrap_servers, get_topic
    from ..events.schema import QACopilotEvent
    from . import state as db

    row = db.get_dlq_event(dlq_id)
    if not row:
        raise ValueError(f"DLQ event '{dlq_id}' not found")
    if row["status"] == "requeued":
        raise ValueError(f"DLQ event '{dlq_id}' already requeued")

    event = QACopilotEvent.from_json(row["event_json"])
    # Reset retry_count to 0: a human-initiated requeue is a deliberate fresh start,
    # not an automatic retry. Without this reset, an event that already exhausted its
    # max_retries would be immediately re-DLQ'd on its very next poll by BaseWorker
    # (retry_count >= max_retries → DLQ), creating an infinite re-DLQ loop.
    event.retry_count = 0
    event.status = "ok"
    event.error = None

    stage = row["stage"] or event.stage
    topic_key = _STAGE_TOPIC_IN.get(stage, "workflow_requested")
    target_topic = get_topic(topic_key)

    producer = Producer({
        "bootstrap.servers": get_bootstrap_servers(),
        "broker.address.family": "v4",
    })
    producer.produce(target_topic, value=event.to_bytes(), key=event.run_id.encode())
    producer.flush()

    db.update_dlq_status(dlq_id, "requeued")
    logger.info("DLQ → requeued [%s] to %s", event.run_id[:8], target_topic)
    return target_topic


def start_dlq_consumer_if_enabled() -> Optional[DLQConsumer]:
    """Start DLQ consumer in background thread if Kafka is enabled. Returns the instance."""
    from ..core.kafka_config import is_kafka_enabled
    if not is_kafka_enabled():
        return None
    try:
        consumer = DLQConsumer()
        consumer.start_in_thread()
        return consumer
    except Exception as e:
        logger.warning("DLQ consumer failed to start (Kafka may not be reachable): %s", e)
        return None
