"""ScaffoldWorker — consumes qa.plan.done, sets up pgp_automation branch, writes full Java impl."""
from __future__ import annotations

import logging

from ..core.kafka_config import get_topic
from ..events.schema import QACopilotEvent
from .base_worker import BaseWorker
from .scaffold_helpers import run_scaffold_stage_from_qa_payload

logger = logging.getLogger(__name__)


class ScaffoldWorker(BaseWorker):
    # Phase B: also consumes generation.requested (batch barrier output)
    topic_in = [get_topic("qa_plan_done"), get_topic("generation_requested")]
    topic_out = get_topic("scaffold_done")
    stage_name = "scaffold"
    group_key = "scaffold"

    def process(self, event: QACopilotEvent) -> dict:
        payload = event.payload
        try:
            max_rep = min(max(0, int(event.metadata.get("max_repair_attempts", 1))), 4)
        except (TypeError, ValueError):
            max_rep = 1
        compile_gate = bool(event.metadata.get("compile_gate_enabled", True))

        return run_scaffold_stage_from_qa_payload(
            jira_id=event.jira_id,
            service=event.service or "",
            qa_plan_artifact=payload,
            llm_override=event.metadata.get("llm"),
            max_repair_attempts=max_rep,
            compile_gate_enabled=compile_gate,
            log_run_id=event.run_id[:8],
            batch_id=event.batch_id,
            run_id=event.run_id,
        )


if __name__ == "__main__":
    import logging as _logging

    _logging.basicConfig(level=_logging.INFO)
    ScaffoldWorker().run()
