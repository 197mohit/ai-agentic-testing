"""Kafka publisher — sends workflow events when Kafka is enabled, no-op otherwise."""
from __future__ import annotations

import logging
from typing import Any, Dict

from ..core.kafka_config import get_bootstrap_servers, get_topic, is_kafka_enabled
from ..events.schema import QACopilotEvent

logger = logging.getLogger(__name__)


class WorkflowPublisher:
    """Publishes to Kafka when enabled. Falls back to no-op (Phase 2 mode) when disabled."""

    def __init__(self) -> None:
        self._enabled = is_kafka_enabled()
        self._producer = None
        if self._enabled:
            try:
                from confluent_kafka import Producer
                self._producer = Producer({
                    "bootstrap.servers": get_bootstrap_servers(),
                    "broker.address.family": "v4",
                })
            except Exception as e:
                logger.warning("Kafka producer init failed (%s) — falling back to direct mode", e)
                self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    def publish_workflow_requested(
        self,
        run_id: str,
        jira_id: str,
        service: str = "",
        llm: str = None,
        full: bool = False,
        skip_memory: bool = False,
        base: str = None,
        max_repair_attempts: int = 1,
        compile_gate_enabled: bool = True,
        environment: str = None,
        batch_id: str = None,
    ) -> bool:
        """Publish a workflow.requested event. Returns True if published, False if skipped."""
        if not self._enabled:
            return False

        from ..llm.routing_config import get_chain_name

        event = QACopilotEvent(
            event_type="workflow.requested",
            jira_id=jira_id,
            run_id=run_id,
            service=service or "",
            stage="",
            metadata={
                "llm": llm,
                "llm_chain": get_chain_name(),
                "full": full,
                "skip_memory": skip_memory,
                "base": base,
                "service": service,
                "max_repair_attempts": max_repair_attempts,
                "compile_gate_enabled": compile_gate_enabled,
                "environment": environment,
            },
            batch_id=batch_id,
        )
        try:
            self._producer.produce(
                get_topic("workflow_requested"),
                value=event.to_bytes(),
                key=run_id.encode(),
            )
            self._producer.flush()
            logger.info("[%s] published → %s", run_id[:8], get_topic("workflow_requested"))
            return True
        except Exception as e:
            logger.error("Failed to publish event: %s", e)
            return False
