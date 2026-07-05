"""FastAPI orchestrator — manages workflow runs via REST API."""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from ..core.kafka_config import is_kafka_enabled
from ..core.run_logger import get_run_log_lines
from ..core.run_state import (
    create_run as create_fs_run,
    delete_run_directory,
    is_valid_run_id,
    load_artifact,
)
from . import state as db
from .dlq_consumer import requeue_event, start_dlq_consumer_if_enabled
from ..core.run_control import cancel_workflow_run
from .security import require_orchestrator_api_key, require_orchestrator_api_key_when_configured

logger = logging.getLogger(__name__)
from .publisher import WorkflowPublisher
from .runner import PipelineRunner

_STATIC_DIR = Path(__file__).parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    start_dlq_consumer_if_enabled()
    from ..core.housekeeping import start as _start_housekeeping
    _start_housekeeping()
    # Phase 1: ensure retrieval indices exist (no-op if ES unavailable)
    try:
        from ..retrieval.es_client import ensure_indices as _ensure_retrieval_indices
        _ensure_retrieval_indices()
    except Exception:
        pass
    yield


app = FastAPI(
    title="QACopilot Orchestrator",
    description="QA pipeline workflow management — Phase 2",
    version="2.0.0",
    lifespan=lifespan,
)


class DeleteWorkflowRequest(BaseModel):
    """Delete a single run: pass ``run_id``, **or** set ``delete_last`` to remove the most recent run."""

    run_id: Optional[str] = Field(
        default=None,
        description="UUID of the run to delete (same as returned from POST /workflow).",
    )
    delete_last: bool = Field(
        default=False,
        description="If true, delete the latest run by ``started_at`` (most recent row).",
    )


class WorkflowRequest(BaseModel):
    jira_id: str
    service: Optional[str] = None
    base: Optional[str] = None
    llm: Optional[str] = None
    full: bool = False
    skip_memory: bool = False
    # Passed through Kafka metadata to ScaffoldWorker → ScaffoldAgent
    max_repair_attempts: int = Field(default=1, ge=0, le=4)
    compile_gate_enabled: bool = True
    # Passed through Kafka metadata to JenkinsWorker → JenkinsAgent
    environment: Optional[str] = None


class BatchWorkflowRequest(BaseModel):
    jira_ids: list[str] = Field(..., min_length=2, max_length=20)
    service: Optional[str] = None          # override service for all Jiras (usually leave None)
    llm: Optional[str] = None
    full: bool = True                      # batch runs need context_test output for scaffold to proceed
    skip_memory: bool = False
    max_repair_attempts: int = Field(default=1, ge=0, le=4)
    compile_gate_enabled: bool = True
    environment: Optional[str] = None
    on_context_failure: str = Field(default="require_all")  # require_all | best_effort
    name: Optional[str] = None             # human label e.g. "Sprint-42 batch"

    @field_validator("jira_ids")
    @classmethod
    def unique_jira_ids(cls, v: list[str]) -> list[str]:
        seen, out = set(), []
        for j in v:
            j = j.strip().upper()
            if j and j not in seen:
                seen.add(j)
                out.append(j)
        if len(out) < 2:
            raise ValueError("batch requires at least 2 distinct jira_ids")
        return out

    @field_validator("on_context_failure")
    @classmethod
    def valid_failure_policy(cls, v: str) -> str:
        if v not in ("require_all", "best_effort"):
            raise ValueError("on_context_failure must be 'require_all' or 'best_effort'")
        return v


@app.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0"}


@app.post("/workflow", status_code=202)
def create_workflow(req: WorkflowRequest):
    """Trigger a new QA pipeline run.

    Routes through Kafka when enabled (configs/kafka.yaml enabled: true),
    falls back to direct PipelineRunner thread when Kafka is disabled.

    Returns 409 if the same Jira already has a queued or running workflow (dedup).
    """
    existing = db.find_active_workflow_run(req.jira_id)
    if existing:
        raise HTTPException(
            status_code=409,
            detail={
                "message": f"Active workflow already exists for {req.jira_id.upper()}",
                "run_id": existing["run_id"],
                "status": existing["status"],
                "current_stage": existing.get("current_stage"),
            },
        )

    run_id = create_fs_run(
        ticket_id=req.jira_id,
        llm=req.llm,
        options={
            "full": req.full,
            "skip_memory": req.skip_memory,
            "max_repair_attempts": req.max_repair_attempts,
            "compile_gate_enabled": req.compile_gate_enabled,
        },
    )
    db.create_run(
        run_id=run_id,
        jira_id=req.jira_id,
        service=req.service,
        config={
            "llm": req.llm,
            "full": req.full,
            "skip_memory": req.skip_memory,
            "max_repair_attempts": req.max_repair_attempts,
            "compile_gate_enabled": req.compile_gate_enabled,
            "base": req.base,
            "environment": req.environment,
        },
    )

    # ── Codion: push pipeline-start doc immediately so run appears on dashboard ─
    try:
        from ..integrations.codion_publisher import get_publisher as _codion_pub
        _cp = _codion_pub()
        _cp.sync_pending()          # drain any stale docs from prior network blips
        _cp.push_pipeline_start(
            run_id=run_id,
            jira_id=req.jira_id,
            service=req.service,
        )
    except Exception as _ce:
        logger.debug("[codion] pipeline_start suppressed in app.py: %s", _ce)

    publisher = WorkflowPublisher()
    if publisher.enabled:
        # Phase 3 — publish to Kafka; workers pick it up
        published = publisher.publish_workflow_requested(
            run_id=run_id,
            jira_id=req.jira_id,
            service=req.service or "",
            llm=req.llm,
            full=req.full,
            skip_memory=req.skip_memory,
            base=req.base,
            max_repair_attempts=req.max_repair_attempts,
            compile_gate_enabled=req.compile_gate_enabled,
            environment=req.environment,
        )
        mode = "kafka" if published else "direct"
    else:
        mode = "direct"

    if mode == "direct":
        # Phase 2 fallback — run agents in a background thread
        runner = PipelineRunner(
            run_id=run_id,
            jira_id=req.jira_id,
            service=req.service,
            base=req.base,
            llm=req.llm,
            full=req.full,
            skip_memory=req.skip_memory,
            max_repair_attempts=req.max_repair_attempts,
            compile_gate_enabled=req.compile_gate_enabled,
        )
        runner.run_in_thread()

    return {"run_id": run_id, "status": "queued", "mode": mode}


@app.get("/workflow")
def list_workflows(limit: int = 20):
    """List recent workflow runs."""
    return db.list_runs(limit=limit)


@app.get("/workflow/{run_id}")
def get_workflow(run_id: str):
    """Get current status of a workflow run."""
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return run


@app.get("/workflow/{run_id}/events")
def get_workflow_events(run_id: str):
    """Get all stage events for a workflow run."""
    if not db.get_run(run_id):
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return db.get_events(run_id)


@app.get("/workflow/{run_id}/logs")
def get_workflow_logs(run_id: str, offset: int = 0, limit: int = 500):
    """
    Get worker log lines for a run (incremental fetch).

    offset — line number to start from (0 = beginning)
    limit  — max lines to return (default 500)

    Returns: { lines, total, offset (next), has_more }
    Poll with the returned offset to get new lines while run is active.
    """
    if not db.get_run(run_id):
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return get_run_log_lines(run_id, offset=offset, limit=limit)


@app.get("/workflow/{run_id}/artifacts")
def get_workflow_artifacts(run_id: str):
    """Get all saved stage artifacts for a workflow run."""
    if not db.get_run(run_id):
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    artifacts = {}
    for stage in [
        "jira", "ta_doc", "diff", "qa_plan", "scaffold", "deployment",
        "verification", "regression", "memory", "post_execution",
    ]:
        data = load_artifact(run_id, stage)
        if data is not None:
            artifacts[stage] = data
    return artifacts


@app.get("/runs/{run_id}/verification")
def get_run_verification(run_id: str):
    """Get per-service ArgoCD verification results for a run.

    Returns a list of rows — one per service — with all four check results.
    Empty list if verification has not run yet.
    """
    if not db.get_run(run_id):
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return db.get_verification(run_id)


@app.get("/workflow/{run_id}/tokens")
def get_workflow_tokens(run_id: str):
    """Get LLM token usage breakdown by stage for a workflow run."""
    if not db.get_run(run_id):
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    stages = db.get_run_tokens(run_id)
    total_in = sum(s["input_tokens"] for s in stages)
    total_out = sum(s["output_tokens"] for s in stages)
    return {
        "run_id": run_id,
        "stages": stages,
        "total": {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "total_tokens": total_in + total_out,
        },
    }


@app.delete(
    "/workflow/{run_id}",
    status_code=200,
    dependencies=[Depends(require_orchestrator_api_key)],
)
def delete_workflow_by_id(run_id: str, request: Request, force: bool = False):
    """Delete one run by UUID: SQLite rows + ``outputs/runs/<run_id>/`` directory.

    Pass ``?force=true`` to bypass the "running" guard (use when a Kafka broker failure
    leaves a run permanently stuck in the running state).
    """
    rid = run_id.strip()
    if not is_valid_run_id(rid):
        raise HTTPException(status_code=400, detail="Invalid run_id (expected UUID)")
    run = db.get_run(rid)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run '{rid}' not found")
    if run["status"] == "running" and not force:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Run '{rid}' is currently executing. "
                "Wait for completion, let it fail first, or pass ?force=true to delete immediately."
            ),
        )
    logger.warning(
        "DELETE run=%s jira=%s status=%s by client=%s",
        rid, run.get("jira_id"), run.get("status"), request.client.host if request.client else "unknown",
    )
    db_ok = db.delete_run(rid)
    fs_removed = False
    try:
        fs_removed = delete_run_directory(rid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Failed to remove run directory: {e}") from e
    return {
        "deleted": True,
        "run_id": rid,
        "database": db_ok,
        "artifacts_dir_removed": fs_removed,
    }


@app.post(
    "/workflow/delete",
    status_code=200,
    dependencies=[Depends(require_orchestrator_api_key)],
)
def delete_workflow_by_body(req: DeleteWorkflowRequest, request: Request):
    """Delete a run using JSON body: ``{{ \"run_id\": \"...\" }}`` or ``{{ \"delete_last\": true }}``."""
    if req.delete_last and (req.run_id and req.run_id.strip()):
        raise HTTPException(
            status_code=400,
            detail="Use either run_id or delete_last, not both",
        )
    if req.delete_last:
        rows = db.list_runs(limit=1)
        if not rows:
            raise HTTPException(status_code=404, detail="No runs exist")
        rid = rows[0]["run_id"]
    elif req.run_id and req.run_id.strip():
        rid = req.run_id.strip()
        if not is_valid_run_id(rid):
            raise HTTPException(status_code=400, detail="Invalid run_id (expected UUID)")
    else:
        raise HTTPException(
            status_code=400,
            detail='Provide "run_id" or set "delete_last": true',
        )

    # Re-fetch after resolving rid (handles TOCTOU for delete_last and running guard for both paths)
    run = db.get_run(rid)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run '{rid}' not found")
    if run["status"] == "running":
        raise HTTPException(
            status_code=409,
            detail=f"Run '{rid}' is currently executing. Wait for completion or let it fail first.",
        )
    logger.warning(
        "DELETE run=%s jira=%s status=%s by client=%s",
        rid, run.get("jira_id"), run.get("status"), request.client.host if request.client else "unknown",
    )
    db_ok = db.delete_run(rid)
    fs_removed = False
    try:
        fs_removed = delete_run_directory(rid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Failed to remove run directory: {e}") from e
    return {
        "deleted": True,
        "run_id": rid,
        "database": db_ok,
        "artifacts_dir_removed": fs_removed,
    }


@app.post("/workflow/{run_id}/retry", status_code=202)
def retry_workflow(run_id: str):
    """Retry a failed workflow run from the beginning.

    When Kafka is enabled the run is re-published to the workflow.requested topic
    so it travels through the same worker pipeline as the original run (including
    deployment).  Falls back to PipelineRunner thread when Kafka is disabled.
    """
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    if run["status"] != "failed":
        raise HTTPException(
            status_code=400,
            detail=f"Run status is '{run['status']}', can only retry failed runs",
        )
    config = json.loads(run["config"] or "{}")
    # Atomic CAS: only transition if status is still 'failed'. Prevents two concurrent
    # retry requests from both succeeding and publishing duplicate Kafka events.
    updated = db.update_run_if_status(
        run_id, "failed", status="queued", error=None, current_stage=None, pr_url=None
    )
    if not updated:
        raise HTTPException(
            status_code=409,
            detail="Run was already retried by a concurrent request — check current status.",
        )

    publisher = WorkflowPublisher()
    if publisher.enabled:
        published = publisher.publish_workflow_requested(
            run_id=run_id,
            jira_id=run["jira_id"],
            service=run.get("service") or "",
            llm=config.get("llm"),
            full=config.get("full", False),
            skip_memory=config.get("skip_memory", False),
            base=config.get("base"),
            max_repair_attempts=config.get("max_repair_attempts", 1),
            compile_gate_enabled=config.get("compile_gate_enabled", True),
            environment=config.get("environment"),
        )
        if published:
            return {"run_id": run_id, "status": "queued", "mode": "kafka"}

    # Kafka disabled or publish failed — fall back to direct mode.
    runner = PipelineRunner(
        run_id=run_id,
        jira_id=run["jira_id"],
        service=run.get("service"),
        base=config.get("base"),
        llm=config.get("llm"),
        full=config.get("full", False),
        skip_memory=config.get("skip_memory", False),
        max_repair_attempts=config.get("max_repair_attempts", 1),
        compile_gate_enabled=config.get("compile_gate_enabled", True),
    )
    runner.run_in_thread()
    return {"run_id": run_id, "status": "queued", "mode": "direct"}


@app.post("/workflow/{run_id}/cancel")
def cancel_workflow(
    run_id: str,
    _: None = Depends(require_orchestrator_api_key_when_configured),
):
    """Cooperatively cancel an in-flight or queued workflow run.

    Workers observe ``error`` containing ``cancel`` and stop without deleting artifacts.
    """
    if not is_valid_run_id(run_id):
        raise HTTPException(status_code=400, detail="Invalid run_id format")
    try:
        result = cancel_workflow_run(run_id)
    except LookupError:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


# ── Batch endpoints ────────────────────────────────────────────────────────────

@app.post("/batch", status_code=202)
def create_batch(req: BatchWorkflowRequest):
    """Trigger a multi-Jira batch run.

    All Jira tickets execute context preparation (Jira → Repo → Diff → QA) in parallel.
    Phase B will add a barrier so test generation only starts after all contexts are ready.
    """
    import uuid as _uuid
    batch_id = str(_uuid.uuid4())

    batch_config = {
        "llm": req.llm,
        "full": req.full,
        "skip_memory": req.skip_memory,
        "max_repair_attempts": req.max_repair_attempts,
        "compile_gate_enabled": req.compile_gate_enabled,
        "environment": req.environment,
        "on_context_failure": req.on_context_failure,
    }
    db.create_batch(
        batch_id=batch_id,
        name=req.name,
        total_count=len(req.jira_ids),
        on_context_failure=req.on_context_failure,
        config=batch_config,
    )

    publisher = WorkflowPublisher()
    if not publisher.enabled:
        raise HTTPException(
            status_code=503,
            detail=(
                "Batch runs require Kafka. "
                "Set enabled: true in configs/kafka.yaml and ensure the broker is reachable."
            ),
        )

    run_ids = []

    for jira_id in req.jira_ids:
        run_id = create_fs_run(
            ticket_id=jira_id,
            llm=req.llm,
            options={
                "full": req.full,
                "skip_memory": req.skip_memory,
                "max_repair_attempts": req.max_repair_attempts,
                "compile_gate_enabled": req.compile_gate_enabled,
                "batch_id": batch_id,
            },
        )
        db.create_run(
            run_id=run_id,
            jira_id=jira_id,
            service=req.service,
            config={
                "llm": req.llm,
                "skip_memory": req.skip_memory,
                "max_repair_attempts": req.max_repair_attempts,
                "compile_gate_enabled": req.compile_gate_enabled,
                "environment": req.environment,
                "batch_id": batch_id,
            },
        )
        db.add_batch_member(
            batch_id=batch_id,
            run_id=run_id,
            jira_id=jira_id,
            service=req.service,
        )

        published = publisher.publish_workflow_requested(
            run_id=run_id,
            jira_id=jira_id,
            service=req.service or "",
            llm=req.llm,
            full=req.full,
            skip_memory=req.skip_memory,
            max_repair_attempts=req.max_repair_attempts,
            compile_gate_enabled=req.compile_gate_enabled,
            environment=req.environment,
            batch_id=batch_id,
        )
        if not published:
            # Kafka produce failed — fail already-queued runs and the batch so the DB
            # reflects the abort immediately instead of waiting 2h for barrier timeout.
            for already_queued_id in run_ids:
                db.update_run(
                    already_queued_id,
                    status="failed",
                    error="batch creation aborted — Kafka publish failed before all members were queued",
                )
                try:
                    delete_run_directory(already_queued_id)
                except Exception:
                    pass
            # Also fail and clean up the current run_id (not yet in run_ids at this point).
            db.update_run(
                run_id,
                status="failed",
                error="batch creation aborted — Kafka publish failed for this Jira",
            )
            try:
                delete_run_directory(run_id)
            except Exception:
                pass
            db.update_batch(batch_id, status="failed", error=f"Kafka publish failed for {jira_id}")
            raise HTTPException(
                status_code=503,
                detail=f"Failed to publish workflow.requested for {jira_id} — Kafka produce error. "
                       "Batch aborted; retry after confirming broker health.",
            )

        run_ids.append(run_id)

    logger.info("BATCH %s created: %d Jiras (kafka)", batch_id[:8], len(run_ids))
    return {
        "batch_id": batch_id,
        "status": "context_building",
        "mode": "kafka",
        "jira_count": len(run_ids),
        "run_ids": run_ids,
    }


@app.get("/batch")
def list_batches(limit: int = 20):
    """List recent batch runs."""
    return db.list_batches(limit=limit)


@app.get("/batch/{batch_id}")
def get_batch(batch_id: str):
    """Get batch status and all child run statuses."""
    batch = db.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found")
    return batch


@app.post("/batch/{batch_id}/retry", status_code=202)
def retry_batch(batch_id: str):
    """Retry a failed batch run from the beginning.

    Resets batch status to context_building, resets all member context_status to pending,
    resets all member runs to queued, and re-publishes Kafka events for every member.
    Only allowed when batch.status == 'failed'.
    """
    batch = db.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found")
    if batch["status"] != "failed":
        raise HTTPException(
            status_code=400,
            detail=f"Batch status is '{batch['status']}', can only retry failed batches",
        )

    members = db.reset_batch_for_retry(batch_id)
    if members is None:
        raise HTTPException(status_code=409, detail="Batch reset failed — concurrent modification")

    batch_config = json.loads(batch.get("config") or "{}")
    publisher = WorkflowPublisher()
    run_ids = []

    for m in members:
        run_ids.append(m["run_id"])
        if publisher.enabled:
            publisher.publish_workflow_requested(
                run_id=m["run_id"],
                jira_id=m["jira_id"],
                service=m.get("service") or "",
                llm=batch_config.get("llm"),
                full=batch_config.get("full", True),
                skip_memory=batch_config.get("skip_memory", False),
                max_repair_attempts=batch_config.get("max_repair_attempts", 1),
                compile_gate_enabled=batch_config.get("compile_gate_enabled", True),
                environment=batch_config.get("environment"),
                batch_id=batch_id,
            )
        else:
            run = db.get_run(m["run_id"])
            if run:
                runner = PipelineRunner(
                    run_id=m["run_id"],
                    jira_id=m["jira_id"],
                    service=m.get("service"),
                    base=None,
                    llm=batch_config.get("llm"),
                    full=batch_config.get("full", True),
                    skip_memory=batch_config.get("skip_memory", False),
                    max_repair_attempts=batch_config.get("max_repair_attempts", 1),
                    compile_gate_enabled=batch_config.get("compile_gate_enabled", True),
                )
                runner.run_in_thread()

    logger.info("BATCH %s retried: %d member(s) re-queued", batch_id[:8], len(run_ids))
    return {"batch_id": batch_id, "status": "context_building", "run_ids": run_ids}


# ── DLQ endpoints ──────────────────────────────────────────────────────────────

@app.get("/dlq")
def list_dlq(limit: int = 50):
    """List dead-letter events (requires Kafka enabled)."""
    return db.list_dlq_events(limit=limit)


@app.post("/dlq/{dlq_id}/requeue", status_code=202)
def requeue_dlq_event(dlq_id: str):
    """Republish a dead-letter event back to its original input topic."""
    row = db.get_dlq_event(dlq_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"DLQ event '{dlq_id}' not found")
    if row["status"] == "requeued":
        raise HTTPException(status_code=400, detail="Event already requeued")
    if not is_kafka_enabled():
        raise HTTPException(status_code=503, detail="Kafka is not enabled")
    try:
        target_topic = requeue_event(dlq_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"dlq_id": dlq_id, "status": "requeued", "topic": target_topic}


# ── Phase 1: Retrieval observability endpoints ─────────────────────────────────

@app.get("/retrieval/stats", tags=["retrieval"])
def retrieval_stats():
    """Return Elasticsearch index sizes, compile failure baseline, and token composition summary."""
    from ..retrieval.es_client import is_available, count as es_count
    from ..retrieval.schemas import (
        SKILL_CHUNKS_INDEX, JAVA_API_CHUNKS_INDEX,
        EXAMPLE_TESTCASES_INDEX, REPAIR_PATTERNS_INDEX,
    )

    stats: dict = {
        "es_available": is_available(),
        "index_sizes": {},
        "compile_failure_top_types": [],
        "token_composition": {},
    }

    if is_available():
        from ..retrieval.schemas import COVERAGE_GRAPH_INDEX
        stats["index_sizes"] = {
            "skill_chunks":      es_count(SKILL_CHUNKS_INDEX),
            "java_api_chunks":   es_count(JAVA_API_CHUNKS_INDEX),
            "example_testcases": es_count(EXAMPLE_TESTCASES_INDEX),
            "repair_patterns":   es_count(REPAIR_PATTERNS_INDEX),
            "coverage_graph":    es_count(COVERAGE_GRAPH_INDEX),
        }

    # Phase 4: sparse retrieval tracker (in-process session stats)
    try:
        from ..retrieval.retriever import get_sparse_services
        stats["sparse_services"] = get_sparse_services(threshold=2)
    except Exception:
        pass

    # Phase 5: prefetch cache stats
    try:
        from ..retrieval.prefetch_cache import stats as _prefetch_stats
        stats["prefetch_cache"] = _prefetch_stats()
    except Exception:
        pass

    # Aggregate compile failure top types across all services
    try:
        with db._db() as conn:
            rows = conn.execute(
                """SELECT error_type, COUNT(*) AS total, SUM(resolved) AS resolved_count
                   FROM compile_failure_patterns
                   GROUP BY error_type ORDER BY total DESC LIMIT 10"""
            ).fetchall()
        stats["compile_failure_top_types"] = [dict(r) for r in rows]
    except Exception:
        pass

    # Average context token composition across recent runs
    try:
        with db._db() as conn:
            row = conn.execute(
                """SELECT
                   AVG(context_tokens_total) AS avg_total,
                   AVG(framework_tokens)     AS avg_framework,
                   AVG(cookbook_tokens)      AS avg_cookbook,
                   AVG(java_api_tokens)      AS avg_java_api,
                   AVG(example_tokens)       AS avg_examples,
                   AVG(diff_tokens)          AS avg_diff,
                   AVG(provider_pack_tokens) AS avg_provider,
                   AVG(CAST(first_compile_success AS REAL)) AS first_compile_rate,
                   AVG(repair_passes)        AS avg_repair_passes
                   FROM retrieval_readiness_metrics
                   WHERE recorded_at > datetime('now', '-7 days')"""
            ).fetchone()
        if row:
            stats["token_composition"] = {
                k: round(v, 1) if v is not None else 0
                for k, v in dict(row).items()
            }
    except Exception:
        pass

    return stats


@app.get("/retrieval/baseline", tags=["retrieval"])
def retrieval_baseline(service: Optional[str] = None):
    """Return compile failure baseline KPIs for a service (Phase 0 baseline metrics)."""
    from ..orchestrator.state import get_compile_failure_summary
    if not service:
        raise HTTPException(status_code=400, detail="service query param required")
    rows = get_compile_failure_summary(service, limit=20)
    return {"service": service, "error_types": rows}


# ── UI ─────────────────────────────────────────────────────────────────────────

# Mount /ui/assets so the React build's JS/CSS chunks are served correctly.
# The SPA's index.html references assets as /assets/...; this mount makes them
# available at /ui/assets/... without needing a CDN or separate static server.
_ASSETS_DIR = _STATIC_DIR / "assets"
if _ASSETS_DIR.exists():
    app.mount("/ui/assets", StaticFiles(directory=str(_ASSETS_DIR)), name="ui-assets")


# ── Knowledge Intelligence Layer — Golden Test Review API ─────────────────────

def _candidates_path() -> Path:
    """Resolve path to candidates_top50.yaml — relative to QACopilot root."""
    from ..core.config import get_platform_root
    return get_platform_root() / "knowledge" / "golden_tests" / "candidates_top50.yaml"


def _load_candidates() -> dict:
    """Load candidates YAML. Returns empty dict if file missing."""
    import yaml
    p = _candidates_path()
    if not p.exists():
        return {"candidates": []}
    try:
        return yaml.safe_load(p.read_text(encoding="utf-8")) or {"candidates": []}
    except Exception as e:
        logger.warning("Failed to load candidates_top50.yaml: %s", e)
        return {"candidates": []}


def _save_candidates(data: dict) -> None:
    """Atomically write candidates YAML (tmp + rename)."""
    import yaml
    p = _candidates_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(
        yaml.dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False, width=120),
        encoding="utf-8",
    )
    tmp.replace(p)


def _review_log_path() -> Path:
    """Resolve path to review_log.yaml — audit trail of approve/reject/skip actions."""
    from ..core.config import get_platform_root
    return get_platform_root() / "knowledge" / "golden_tests" / "review_log.yaml"


def _append_review_log(entry: dict) -> None:
    """Append one audit entry to review_log.yaml. Atomic (tmp + rename), never raises —
    a logging failure here must not block the actual review action from saving."""
    import yaml
    try:
        p = _review_log_path()
        existing: list = []
        if p.exists():
            existing = yaml.safe_load(p.read_text(encoding="utf-8")) or []
        existing.append(entry)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(
            yaml.dump(existing, allow_unicode=True, default_flow_style=False, sort_keys=False, width=120),
            encoding="utf-8",
        )
        tmp.replace(p)
    except Exception as exc:
        logger.warning("Failed to append review_log.yaml entry: %s", exc)


class CandidateReviewRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected|skipped)$")
    notes: str = ""
    reviewer: str = ""


@app.get("/knowledge/candidates", tags=["knowledge"])
def list_candidates():
    """List all Golden Test candidates with their current review status."""
    data = _load_candidates()
    return {"candidates": data.get("candidates", [])}


@app.post("/knowledge/candidates/{rank}/review", tags=["knowledge"])
def review_candidate(rank: int, body: CandidateReviewRequest):
    """Approve, reject, or skip a Golden Test candidate by rank."""
    from datetime import datetime, timezone

    data = _load_candidates()
    candidates = data.get("candidates", [])
    entry = next((c for c in candidates if c.get("rank") == rank), None)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Candidate rank {rank} not found")

    reviewed_at = datetime.now(timezone.utc).isoformat()

    entry["review_status"] = body.decision
    entry["reviewer_notes"] = body.notes
    entry["approved"] = body.decision == "approved"
    entry["reviewed_by"] = body.reviewer
    entry["reviewed_at"] = reviewed_at

    _save_candidates(data)
    _append_review_log({
        "action": body.decision,
        "golden_id": f"GT-{rank:03d}",
        "rank": rank,
        "class": entry.get("class", ""),
        "method": entry.get("method", ""),
        "notes": body.notes,
        "reviewed_by": body.reviewer,
        "reviewed_at": reviewed_at,
    })
    logger.info("knowledge.review rank=%d decision=%s reviewer=%s", rank, body.decision, body.reviewer)
    return entry


@app.get("/knowledge/summary", tags=["knowledge"])
def knowledge_summary():
    """Return progress summary for the Golden Test review session."""
    data = _load_candidates()
    candidates = data.get("candidates", [])
    total = len(candidates)
    approved = sum(1 for c in candidates if c.get("review_status") == "approved")
    rejected = sum(1 for c in candidates if c.get("review_status") == "rejected")
    skipped  = sum(1 for c in candidates if c.get("review_status") == "skipped")
    pending  = total - approved - rejected - skipped
    goal = 20
    return {
        "total":    total,
        "pending":  pending,
        "approved": approved,
        "rejected": rejected,
        "skipped":  skipped,
        "goal":     goal,
        "ready":    approved >= goal,
    }


@app.get("/ui", response_class=HTMLResponse, include_in_schema=False)
@app.get("/ui/{path:path}", response_class=HTMLResponse, include_in_schema=False)
def ui(path: str = ""):
    """Serve the React SPA — all /ui/* routes return index.html (client-side routing)."""
    html_path = _STATIC_DIR / "index.html"
    if not html_path.exists():
        return HTMLResponse(
            content="<h1>UI not found</h1><p>Run: cd frontend && npm run build</p>",
            status_code=404,
        )
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))
