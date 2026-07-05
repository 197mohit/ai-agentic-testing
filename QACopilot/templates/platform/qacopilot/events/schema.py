"""QACopilotEvent — canonical event schema flowing through all Kafka topics."""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any, Dict, Optional


@dataclass
class QACopilotEvent:
    event_type: str                                  # e.g. "workflow.requested"
    jira_id: str                                     # e.g. "PG-4737"
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    service: str = ""                                # e.g. "upi-psp-processor"
    stage: str = ""                                  # current pipeline stage
    status: str = "ok"                               # ok | failed | skipped
    payload: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)  # llm, full, skip_memory, base
    error: Optional[str] = None
    retry_count: int = 0
    batch_id: Optional[str] = None                  # set for multi-Jira batch runs; None = single-Jira

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    def to_bytes(self) -> bytes:
        return self.to_json().encode("utf-8")

    @classmethod
    def from_json(cls, data: str | bytes) -> "QACopilotEvent":
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        d = json.loads(data)
        for required in ("run_id", "jira_id", "event_type"):
            if not d.get(required):
                raise ValueError(f"QACopilotEvent.from_json: missing required field '{required}'")
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})

    def next(self, event_type: str, stage: str, payload: Dict[str, Any]) -> "QACopilotEvent":
        """Create a successor event carrying the same run context."""
        return QACopilotEvent(
            event_type=event_type,
            jira_id=self.jira_id,
            run_id=self.run_id,
            service=self.service,
            stage=stage,
            payload=payload,
            metadata=self.metadata,
            batch_id=self.batch_id,
        )
