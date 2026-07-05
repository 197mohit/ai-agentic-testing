"""BaseWorker — Kafka consumer/producer loop with retry, DLQ, and idempotency."""
from __future__ import annotations

import json
import logging
import time
from typing import List, Optional, Union

from ..core.run_logger import run_log_context

_SEP = "─" * 60

from ..core.kafka_config import (
    get_bootstrap_servers,
    get_consumer_extra_config,
    get_consumer_group,
    get_retry_config,
    get_topic,
)
from ..core.run_control import RunCancelled, is_run_cancelled
from ..core.run_state import fail_run, load_artifact, save_artifact
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db

logger = logging.getLogger(__name__)


class TransientError(Exception):
    """Raise inside process() for retriable failures (network blip, rate limit)."""


class BaseWorker:
    # Kafka topic(s) to consume — str or non-empty list/tuple (multi-topic subscribe).
    topic_in: Union[str, List[str]]
    topic_out: str  # override in subclass — Kafka topic to publish on success
    stage_name: str  # artifact key for idempotency check (e.g. "jira", "diff")
    group_key: str   # key into consumer_groups in kafka.yaml

    def __init__(self) -> None:
        from confluent_kafka import Consumer, Producer

        servers = get_bootstrap_servers()
        retry_cfg = get_retry_config()
        self._max_retries: int = retry_cfg.get("max_retries", 3)
        self._backoff: list = retry_cfg.get("backoff_seconds", [10, 30, 60])

        consumer_cfg = {
            "bootstrap.servers": servers,
            "group.id": get_consumer_group(self.group_key),
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "broker.address.family": "v4",
        }
        consumer_cfg.update(get_consumer_extra_config(self.group_key))
        self._consumer = Consumer(consumer_cfg)
        self._producer = Producer({
            "bootstrap.servers": servers,
            "broker.address.family": "v4",
        })

    def process(self, event: QACopilotEvent) -> dict:
        """Override in each worker. Return payload dict for the next event."""
        raise NotImplementedError

    def _on_stage_done(self, event: QACopilotEvent, payload: dict) -> None:
        """Called after a stage completes — both normal and idempotent paths. Override in terminal stages."""

    def subscription_topics(self) -> List[str]:
        ti = self.topic_in
        if isinstance(ti, (list, tuple)):
            return list(ti)
        return [ti]

    def run(self) -> None:
        topics = self.subscription_topics()
        logger.info("%s listening on %s", self.__class__.__name__, topics)
        backoff = 5
        # Orphan watchdog: if consumer has empty partition assignment for this
        # long after subscribe, treat as a silent group-membership loss (e.g.
        # librdkafka SESSTMOUT after a broker restart that never managed to
        # rejoin) and force the outer restart. 90s is generous enough to absorb
        # normal rebalance + post-broker-restart join storms but still catches
        # permanent orphan within ~1.5min.
        ORPHAN_TIMEOUT_S = 90
        while True:
            try:
                self._consumer.subscribe(topics)
                last_assigned_at = time.monotonic()
                while True:
                    msg = self._consumer.poll(timeout=1.0)
                    # Watchdog — local call, no broker round-trip.
                    try:
                        assigned = self._consumer.assignment()
                    except Exception:
                        assigned = []
                    if assigned:
                        last_assigned_at = time.monotonic()
                    elif time.monotonic() - last_assigned_at > ORPHAN_TIMEOUT_S:
                        raise RuntimeError(
                            f"Consumer orphaned: no partition assignment for "
                            f"{ORPHAN_TIMEOUT_S}s on topics={topics} — forcing restart"
                        )
                    if msg is None:
                        continue
                    if msg.error():
                        logger.error("Consumer error: %s", msg.error())
                        continue
                    self._handle(msg)
                    # Long-running handlers (e.g. 15-min scaffold) may have spanned a
                    # broker blip — give natural rejoin a fresh 90s window before the
                    # watchdog declares the consumer orphaned.
                    last_assigned_at = time.monotonic()
            except Exception as e:
                logger.error(
                    "%s crashed — restarting in %ds: %s",
                    self.__class__.__name__, backoff, e,
                )
                try:
                    self._consumer.close()
                except Exception:
                    pass
                time.sleep(backoff)
                backoff = min(backoff * 2, 120)  # cap at 2 min
                from confluent_kafka import Consumer
                from ..core.kafka_config import get_bootstrap_servers, get_consumer_group, get_consumer_extra_config
                cfg = {
                    "bootstrap.servers": get_bootstrap_servers(),
                    "group.id": get_consumer_group(self.group_key),
                    "auto.offset.reset": "earliest",
                    "enable.auto.commit": False,
                    "broker.address.family": "v4",
                    **get_consumer_extra_config(self.group_key),
                }
                self._consumer = Consumer(cfg)
            else:
                break  # clean exit (only reachable if while True is broken externally)

    def _handle(self, msg) -> None:
        try:
            event = QACopilotEvent.from_json(msg.value())
        except Exception as e:
            logger.error("Failed to deserialize message: %s", e)
            self._consumer.commit(message=msg)
            return

        self._ingest_topic = msg.topic()

        logger.info(_SEP)
        logger.info("► [%s] STAGE: %-12s  ticket: %s", event.run_id[:8], self.stage_name.upper(), event.jira_id)

        try:
            # ── Idempotency: artifact already exists → re-emit and skip ──────
            existing = load_artifact(event.run_id, self.stage_name)
            if existing is not None:
                logger.info("[%s] %s already processed — re-emitting (idempotent)", event.run_id[:8], self.stage_name)
                if self.stage_name == "scaffold" and not existing.get("skipped"):
                    url = (existing.get("pr_url") or "").strip()
                    if url:
                        db.update_run(event.run_id, pr_url=url)
                    else:
                        db.update_run(event.run_id, pr_url=None)
                self._emit(event, existing)
                try:
                    self._on_stage_done(event, existing)
                except Exception as hook_err:
                    logger.warning("[%s] _on_stage_done raised (non-fatal): %s", event.run_id[:8], hook_err)
                self._consumer.commit(message=msg)
                return

            # ── User cancelled — drop message, do not advance pipeline ───────────
            if is_run_cancelled(event.run_id):
                logger.info(
                    "[%s] Run cancelled — skipping %s (no artifact, no emit)",
                    event.run_id[:8],
                    self.stage_name,
                )
                self._consumer.commit(message=msg)
                return

            # ── Max retries exceeded → DLQ ────────────────────────────────────
            if event.retry_count >= self._max_retries:
                try:
                    self._to_dlq(event, "max retries exceeded")
                except Exception as dlq_err:
                    logger.error("[%s] _to_dlq failed (max retries path): %s — forcing DB failure", event.run_id[:8], dlq_err)
                    try:
                        db.update_run(event.run_id, status="failed", error=f"{self.stage_name}: max retries exceeded")
                    except Exception:
                        pass
                self._consumer.commit(message=msg)
                return

            # ── Process ───────────────────────────────────────────────────────
            # Guard against duplicate stage.started on TransientError retries.
            if not db.has_event(event.run_id, "stage.started", self.stage_name):
                db.add_event(event.run_id, "stage.started", self.stage_name, "started")
            # Parallel side-effect workers (e.g. design_doc) set updates_run_status=False
            # so they do not overwrite the main pipeline's current_stage / status in the DB.
            if getattr(self, "updates_run_status", True):
                db.update_run(event.run_id, status="running", current_stage=self.stage_name)
            from ..core.token_tracker import start as _tok_start, flush as _tok_flush
            _tok_start(event.run_id, self.stage_name)
            t0 = time.monotonic()
            try:
                with run_log_context(event.run_id):
                    payload = self.process(event)
            finally:
                toks = _tok_flush()
                if toks["input_tokens"] or toks["output_tokens"]:
                    db.record_stage_tokens(
                        toks["run_id"], toks["stage"],
                        toks["input_tokens"], toks["output_tokens"],
                    )
            elapsed = time.monotonic() - t0
            save_artifact(event.run_id, self.stage_name, payload)
            # Persist automation PR URL for the runs UI — only from scaffold (pgp_automation Bitbucket PR).
            # Jira stage also carries issue.pr_url (service repo / "create PR" links); that must NOT
            # populate workflow_runs.pr_url or the list shows the wrong link during repo/diff/qa.
            if self.stage_name == "scaffold":
                if payload.get("skipped"):
                    pass
                else:
                    url = (payload.get("pr_url") or "").strip()
                    if url:
                        db.update_run(event.run_id, pr_url=url)
                    else:
                        db.update_run(event.run_id, pr_url=None)
            term = (
                "skipped"
                if isinstance(payload, dict) and payload.get("skipped") is True
                else "completed"
            )
            db.add_event(event.run_id, f"stage.{term}", self.stage_name, term, payload)
            logger.info("✓ [%s] %s completed in %.1fs → emitting to %s",
                        event.run_id[:8], self.stage_name, elapsed, self.topic_out)
            self._emit(event, payload)
            try:
                self._on_stage_done(event, payload)
            except Exception as hook_err:
                # Hook failure must not corrupt pipeline state — stage already succeeded.
                logger.warning("[%s] _on_stage_done raised (non-fatal): %s", event.run_id[:8], hook_err)
            # ── Codion phase push (non-fatal) ─────────────────────────────────
            try:
                from ..integrations.codion_publisher import get_publisher as _codion
                _cp = _codion()
                # Soft failure: process() returned payload with success=False
                # (e.g. DeploymentWorker — doesn't raise, but marks deploy as failed).
                # Push phase_failed so dashboard shows "failed" not "done".
                _soft_failed = isinstance(payload, dict) and payload.get("success") is False
                if _soft_failed:
                    _cp.push_phase_failed(
                        run_id=event.run_id,
                        jira_id=event.jira_id,
                        stage_name=self.stage_name,
                        elapsed_sec=elapsed,
                    )
                else:
                    _pr_url = (payload.get("pr_url") or None) if isinstance(payload, dict) else None
                    _cp.push_phase_update(
                        run_id=event.run_id,
                        jira_id=event.jira_id,
                        stage_name=self.stage_name,
                        term=term,
                        elapsed_sec=elapsed,
                        pr_url=_pr_url,
                    )
            except Exception as _codion_err:
                logger.debug("[codion] phase_update suppressed: %s", _codion_err)

        except RunCancelled as e:
            logger.info(
                "[%s] %s aborted — %s",
                event.run_id[:8],
                self.stage_name,
                e.reason,
            )
            try:
                db.update_run(
                    event.run_id,
                    status="failed",
                    error=e.reason,
                    current_stage=self.stage_name,
                )
            except Exception:
                pass
            # ── Codion cancellation push (non-fatal) ──────────────────────────
            try:
                from ..integrations.codion_publisher import get_publisher as _codion
                _codion().push_pipeline_cancelled(
                    run_id=event.run_id,
                    jira_id=event.jira_id,
                    cancelled_at_stage=self.stage_name,
                )
            except Exception as _codion_err:
                logger.debug("[codion] cancelled push suppressed: %s", _codion_err)
            self._consumer.commit(message=msg)
            return

        except TransientError as e:
            if is_run_cancelled(event.run_id):
                logger.info(
                    "[%s] Run cancelled — not retrying %s",
                    event.run_id[:8],
                    self.stage_name,
                )
                self._consumer.commit(message=msg)
                return
            event.retry_count += 1
            delay = self._backoff[min(event.retry_count - 1, len(self._backoff) - 1)]
            logger.warning("↺ [%s] %s transient error (retry %d/%d in %ds): %s",
                           event.run_id[:8], self.stage_name, event.retry_count, self._max_retries, delay, e)
            # Sleep in 1-second ticks while polling to keep max.poll.interval.ms timer alive.
            # A bare time.sleep(delay) blocks the consumer thread and risks Kafka rebalance
            # for workers without an explicit max.poll.interval.ms override.
            _deadline = time.monotonic() + delay
            while time.monotonic() < _deadline:
                self._consumer.poll(0)  # non-blocking — resets broker's poll interval timer
                _remaining = _deadline - time.monotonic()
                if _remaining > 0:
                    time.sleep(min(1.0, _remaining))
            self._republish(event)

        except Exception as e:
            logger.error("✗ [%s] %s fatal error: %s", event.run_id[:8], self.stage_name, e)
            try:
                self._to_dlq(event, str(e))
            except Exception as dlq_err:
                logger.error("✗ [%s] _to_dlq also failed: %s — forcing DB failure", event.run_id[:8], dlq_err)
                try:
                    db.update_run(event.run_id, status="failed", error=f"{self.stage_name}: {e}")
                except Exception:
                    pass

        finally:
            self._consumer.commit(message=msg)

    def _emit(self, event: QACopilotEvent, payload: dict) -> None:
        # Strip the "qacopilot." namespace prefix to get e.g. "diff.done", "jira.fetched"
        parts = self.topic_out.split(".", 1)
        event_type = parts[1] if len(parts) > 1 else self.topic_out
        out = event.next(
            event_type=event_type,
            stage=self.stage_name,
            payload=payload,
        )
        self._produce(self.topic_out, out)

    def _to_dlq(self, event: QACopilotEvent, error: str) -> None:
        event.status = "failed"
        event.error = error
        try:
            self._produce(get_topic("dlq"), event)
        except Exception as produce_err:
            # Kafka blip — DLQ event lost but DB update below is still authoritative.
            logger.error("[%s] Failed to produce to DLQ topic: %s", event.run_id[:8], produce_err)
        try:
            fail_run(event.run_id, self.stage_name, error)
        except Exception as fs_err:
            # Run directory may have been deleted (DELETE endpoint) while event was in-flight.
            # SQLite update below is still authoritative — log and continue.
            logger.warning("[%s] fail_run raised (run dir missing?): %s", event.run_id[:8], fs_err)
        db.update_run(event.run_id, status="failed", error=f"{self.stage_name}: {error}")
        db.add_event(event.run_id, "stage.failed", self.stage_name, "failed", error=error)
        logger.error("[%s] → DLQ: %s", event.run_id[:8], error)

        # ── Codion failure push (non-fatal) ───────────────────────────────────
        try:
            from ..integrations.codion_publisher import get_publisher as _codion
            _codion().push_pipeline_failed(
                run_id=event.run_id,
                jira_id=event.jira_id,
                failed_stage=self.stage_name,
                error=error,
            )
        except Exception as _codion_err:
            logger.debug("[codion] failed push suppressed: %s", _codion_err)

        if event.batch_id:
            _GENERATION_STAGES = {
                "scaffold", "deployment", "memory",
                "verification", "regression", "jira_completion",
            }
            if self.stage_name in _GENERATION_STAGES:
                # Generation-phase failure: surface in batch member row.
                try:
                    db.update_batch_member(event.run_id, generation_status="failed")
                except Exception as bm_err:
                    logger.warning("[%s] batch_member generation_status update failed: %s", event.run_id[:8], bm_err)
            else:
                # Context-phase failure: apply require_all / best_effort policy.
                self._handle_batch_context_failure(event)

    def _handle_batch_context_failure(self, event: QACopilotEvent) -> None:
        """Notify batch state machine that this run's context prep failed."""
        try:
            ready_run_ids = db.try_handle_batch_member_failure(event.batch_id, event.run_id)
            if not ready_run_ids:
                return
            # best_effort policy — fire generation for whoever succeeded
            logger.info(
                "[BATCH %s] best_effort: %d run(s) succeeded — firing generation",
                event.batch_id[:8], len(ready_run_ids),
            )
            gen_topic = get_topic("generation_requested")
            for run_id in ready_run_ids:
                run = db.get_run(run_id)
                if not run:
                    continue
                qa_artifact = load_artifact(run_id, "qa_plan")
                if not qa_artifact:
                    logger.warning("[BATCH %s] qa_plan missing for run %s — skipping", event.batch_id[:8], run_id[:8])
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
                    batch_id=event.batch_id,
                )
                self._produce(gen_topic, out)
        except Exception as e:
            logger.warning("[%s] batch failure handler raised: %s", event.run_id[:8], e)

    def _republish(self, event: QACopilotEvent) -> None:
        src = getattr(self, "_ingest_topic", None)
        if src:
            self._produce(src, event)
            return
        ti = self.topic_in
        if isinstance(ti, (list, tuple)) and ti:
            self._produce(ti[0], event)
        else:
            self._produce(ti, event)

    def _produce(self, topic: str, event: QACopilotEvent) -> None:
        self._producer.produce(topic, value=event.to_bytes(), key=event.run_id.encode())
        self._producer.flush()
