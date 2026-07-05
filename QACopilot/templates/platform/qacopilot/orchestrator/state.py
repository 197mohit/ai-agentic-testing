"""SQLite state management for workflow runs and events."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import get_platform_root

_db_path_env = os.environ.get("QACOPILOT_DB_PATH", "").strip()
DB_PATH = Path(_db_path_env).expanduser() if _db_path_env else get_platform_root() / "outputs" / "qacopilot.db"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns/tables that may be missing in older DBs (idempotent)."""
    for stmt in [
        "ALTER TABLE workflow_runs ADD COLUMN pr_url TEXT",
        # B4: track whether generation.requested events were published for a batch
        "ALTER TABLE batch_runs ADD COLUMN generation_events_published INTEGER DEFAULT 0",
        "ALTER TABLE batch_runs ADD COLUMN regression_events_published INTEGER DEFAULT 0",
        "ALTER TABLE batch_run_members ADD COLUMN deploy_status TEXT DEFAULT 'pending'",
        "ALTER TABLE batch_run_members ADD COLUMN verify_status TEXT DEFAULT 'pending'",
    ]:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass  # column already exists

    # Phase 0 — retrieval observability (additive, safe to run on existing DBs)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS retrieval_readiness_metrics (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id                TEXT,
            stage                 TEXT,
            context_tokens_total  INTEGER DEFAULT 0,
            framework_tokens      INTEGER DEFAULT 0,
            cookbook_tokens       INTEGER DEFAULT 0,
            java_api_tokens       INTEGER DEFAULT 0,
            example_tokens        INTEGER DEFAULT 0,
            memory_tokens         INTEGER DEFAULT 0,
            diff_tokens           INTEGER DEFAULT 0,
            provider_pack_tokens  INTEGER DEFAULT 0,
            compile_attempts      INTEGER DEFAULT 0,
            compile_success       INTEGER DEFAULT 0,
            repair_passes         INTEGER DEFAULT 0,
            first_compile_success INTEGER DEFAULT 0,
            hallucination_flags   TEXT DEFAULT '[]',
            recorded_at           TEXT
        );

        CREATE TABLE IF NOT EXISTS compile_failure_patterns (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id          TEXT,
            service         TEXT,
            method_name     TEXT,
            error_type      TEXT,
            error_message   TEXT,
            repair_attempt  INTEGER DEFAULT 0,
            resolved        INTEGER DEFAULT 0,
            recorded_at     TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_retrieval_run
            ON retrieval_readiness_metrics(run_id);
        CREATE INDEX IF NOT EXISTS idx_compile_run
            ON compile_failure_patterns(run_id, service);
        CREATE INDEX IF NOT EXISTS idx_compile_error_type
            ON compile_failure_patterns(error_type, resolved);
    """)

    # Deployment verification gate — one row per service per run
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS deployment_verification_state (
            run_id          TEXT NOT NULL,
            service         TEXT NOT NULL,
            argocd_app      TEXT,
            expected_tag    TEXT,
            check_healthy   INTEGER DEFAULT 0,
            check_synced    INTEGER DEFAULT 0,
            check_tag       INTEGER DEFAULT 0,
            check_pods      INTEGER DEFAULT 0,
            passed          INTEGER DEFAULT 0,
            failure_reasons TEXT DEFAULT '[]',
            verified_at     TEXT,
            PRIMARY KEY (run_id, service)
        );

        CREATE INDEX IF NOT EXISTS idx_dv_run
            ON deployment_verification_state(run_id);
    """)


def init_db() -> None:
    with _db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS workflow_runs (
                run_id        TEXT PRIMARY KEY,
                jira_id       TEXT NOT NULL,
                service       TEXT,
                status        TEXT DEFAULT 'queued',
                current_stage TEXT,
                started_at    TEXT,
                updated_at    TEXT,
                error         TEXT,
                config        TEXT,
                pr_url        TEXT
            );

            CREATE TABLE IF NOT EXISTS workflow_events (
                event_id    TEXT PRIMARY KEY,
                run_id      TEXT NOT NULL,
                event_type  TEXT,
                stage       TEXT,
                status      TEXT,
                timestamp   TEXT,
                payload     TEXT,
                error       TEXT
            );

            CREATE TABLE IF NOT EXISTS dlq_events (
                dlq_id      TEXT PRIMARY KEY,
                event_id    TEXT,
                run_id      TEXT NOT NULL,
                jira_id     TEXT,
                stage       TEXT,
                error       TEXT,
                status      TEXT DEFAULT 'dead',
                received_at TEXT,
                event_json  TEXT
            );

            CREATE TABLE IF NOT EXISTS run_tokens (
                run_id        TEXT NOT NULL,
                stage         TEXT NOT NULL,
                input_tokens  INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                PRIMARY KEY (run_id, stage)
            );

            CREATE TABLE IF NOT EXISTS batch_runs (
                batch_id                    TEXT PRIMARY KEY,
                name                        TEXT,
                status                      TEXT DEFAULT 'context_building',
                total_count                 INTEGER NOT NULL,
                context_ready_count         INTEGER DEFAULT 0,
                on_context_failure          TEXT DEFAULT 'require_all',
                config                      TEXT,
                started_at                  TEXT,
                updated_at                  TEXT,
                error                       TEXT,
                generation_events_published INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS batch_run_members (
                batch_id          TEXT NOT NULL,
                run_id            TEXT NOT NULL,
                jira_id           TEXT NOT NULL,
                service           TEXT,
                context_status    TEXT DEFAULT 'pending',
                generation_status TEXT DEFAULT 'pending',
                deploy_status     TEXT DEFAULT 'pending',
                verify_status     TEXT DEFAULT 'pending',
                PRIMARY KEY (batch_id, run_id)
            );
        """)
        _migrate(conn)


def create_run(run_id: str, jira_id: str, service: Optional[str], config: Dict) -> None:
    with _db() as conn:
        conn.execute(
            """INSERT INTO workflow_runs
               (run_id, jira_id, service, status, current_stage, started_at, updated_at, config)
               VALUES (?, ?, ?, 'queued', null, ?, ?, ?)""",
            (run_id, jira_id, service, _now(), _now(), json.dumps(config)),
        )


def update_run(run_id: str, **kwargs) -> None:
    kwargs["updated_at"] = _now()
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [run_id]
    with _db() as conn:
        conn.execute(f"UPDATE workflow_runs SET {sets} WHERE run_id = ?", vals)


def update_run_if_status(run_id: str, expected_status: str, **kwargs) -> bool:
    """Atomic compare-and-swap: update only when current status matches expected_status.

    Returns True if the row was updated (status matched), False if another concurrent
    caller already changed the status. Prevents TOCTOU races on retry/cancel transitions.
    """
    kwargs["updated_at"] = _now()
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [run_id, expected_status]
    with _db() as conn:
        cur = conn.execute(
            f"UPDATE workflow_runs SET {sets} WHERE run_id = ? AND status = ?",
            vals,
        )
        return cur.rowcount > 0


def get_run(run_id: str) -> Optional[Dict]:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return dict(row) if row else None


def find_active_workflow_run(jira_id: str) -> Optional[Dict]:
    """Return the newest queued/running run for this Jira, if any (POST dedup)."""
    jid = (jira_id or "").strip().upper()
    if not jid:
        return None
    with _db() as conn:
        row = conn.execute(
            """SELECT * FROM workflow_runs
               WHERE UPPER(jira_id) = ? AND status IN ('running', 'queued')
               ORDER BY started_at DESC LIMIT 1""",
            (jid,),
        ).fetchone()
        return dict(row) if row else None


def list_runs(limit: int = 50) -> List[Dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM workflow_runs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def add_event(
    run_id: str,
    event_type: str,
    stage: str,
    status: str,
    payload: Optional[Dict] = None,
    error: Optional[str] = None,
) -> str:
    event_id = str(uuid.uuid4())
    with _db() as conn:
        conn.execute(
            """INSERT INTO workflow_events
               (event_id, run_id, event_type, stage, status, timestamp, payload, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event_id, run_id, event_type, stage, status,
                _now(), json.dumps(payload or {}), error,
            ),
        )
    return event_id


def has_event(run_id: str, event_type: str, stage: str) -> bool:
    with _db() as conn:
        row = conn.execute(
            "SELECT 1 FROM workflow_events WHERE run_id = ? AND event_type = ? AND stage = ? LIMIT 1",
            (run_id, event_type, stage),
        ).fetchone()
        return row is not None


def get_events(run_id: str) -> List[Dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM workflow_events WHERE run_id = ? ORDER BY timestamp",
            (run_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# ── DLQ CRUD ──────────────────────────────────────────────────────────────────

def add_dlq_event(
    dlq_id: str,
    event_id: str,
    run_id: str,
    jira_id: str,
    stage: str,
    error: str,
    received_at: str,
    event_json: str,
) -> None:
    with _db() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO dlq_events
               (dlq_id, event_id, run_id, jira_id, stage, error, status, received_at, event_json)
               VALUES (?, ?, ?, ?, ?, ?, 'dead', ?, ?)""",
            (dlq_id, event_id, run_id, jira_id, stage, error, received_at, event_json),
        )


def list_dlq_events(limit: int = 50) -> List[Dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM dlq_events ORDER BY received_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_dlq_event(dlq_id: str) -> Optional[Dict]:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM dlq_events WHERE dlq_id = ?", (dlq_id,)
        ).fetchone()
        return dict(row) if row else None


def update_dlq_status(dlq_id: str, status: str) -> None:
    with _db() as conn:
        conn.execute(
            "UPDATE dlq_events SET status = ? WHERE dlq_id = ?", (status, dlq_id)
        )


# ── Token tracking ─────────────────────────────────────────────────────────────

def record_stage_tokens(run_id: str, stage: str, input_tokens: int, output_tokens: int) -> None:
    """Upsert token counts for a stage — accumulates across retries."""
    if not run_id or (input_tokens == 0 and output_tokens == 0):
        return
    with _db() as conn:
        conn.execute(
            """INSERT INTO run_tokens (run_id, stage, input_tokens, output_tokens)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(run_id, stage) DO UPDATE SET
                 input_tokens  = input_tokens  + excluded.input_tokens,
                 output_tokens = output_tokens + excluded.output_tokens""",
            (run_id, stage, input_tokens, output_tokens),
        )


def get_run_tokens(run_id: str) -> List[Dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT stage, input_tokens, output_tokens FROM run_tokens WHERE run_id = ? ORDER BY stage",
            (run_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def try_complete_run(run_id: str) -> bool:
    """Set status='completed', current_stage='done' — only if not already failed or completed.

    Used by terminal parallel workers (memory, deployment) so neither can overwrite the
    other's failure: whichever finishes first wins, but a 'failed' state is never clobbered.
    If the run belongs to a batch and all sibling runs are now in terminal state, the batch
    itself is also transitioned to 'completed'.
    Returns True if the row was updated.
    """
    with _db() as conn:
        cur = conn.execute(
            "UPDATE workflow_runs SET status = 'completed', current_stage = 'done', updated_at = ? "
            "WHERE run_id = ? AND status NOT IN ('failed', 'completed')",
            (_now(), run_id),
        )
        if cur.rowcount == 0:
            return False

        # Batch completion: if this run belongs to a batch, check if all siblings are done.
        member_row = conn.execute(
            "SELECT batch_id FROM batch_run_members WHERE run_id = ?", (run_id,)
        ).fetchone()
        if member_row:
            batch_id = member_row["batch_id"]
            still_running = conn.execute(
                """SELECT COUNT(*) FROM batch_run_members brm
                   JOIN workflow_runs wr ON wr.run_id = brm.run_id
                   WHERE brm.batch_id = ? AND wr.status NOT IN ('completed', 'failed')""",
                (batch_id,),
            ).fetchone()[0]
            if still_running == 0:
                conn.execute(
                    "UPDATE batch_runs SET status = 'completed', updated_at = ? "
                    "WHERE batch_id = ? AND status = 'generating'",
                    (_now(), batch_id),
                )
        return True


def delete_run(run_id: str) -> bool:
    """Remove a workflow run and all SQLite rows that reference it.

    Deletes: run_tokens, workflow_events, dlq_events, workflow_runs (in that order).
    Returns True if a workflow_runs row existed and was deleted, False otherwise.
    """
    with _db() as conn:
        conn.execute("DELETE FROM run_tokens WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM workflow_events WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM dlq_events WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM deployment_verification_state WHERE run_id = ?", (run_id,))
        cur = conn.execute("DELETE FROM workflow_runs WHERE run_id = ?", (run_id,))
        return cur.rowcount > 0


# ── Batch runs ─────────────────────────────────────────────────────────────────

def create_batch(
    batch_id: str,
    name: Optional[str],
    total_count: int,
    on_context_failure: str,
    config: Dict,
) -> None:
    with _db() as conn:
        conn.execute(
            """INSERT INTO batch_runs
               (batch_id, name, status, total_count, on_context_failure, config, started_at, updated_at)
               VALUES (?, ?, 'context_building', ?, ?, ?, ?, ?)""",
            (batch_id, name, total_count, on_context_failure, json.dumps(config), _now(), _now()),
        )


def add_batch_member(
    batch_id: str, run_id: str, jira_id: str, service: Optional[str]
) -> None:
    with _db() as conn:
        conn.execute(
            """INSERT INTO batch_run_members (batch_id, run_id, jira_id, service)
               VALUES (?, ?, ?, ?)""",
            (batch_id, run_id, jira_id, service),
        )


def get_ready_run_ids_for_batch(batch_id: str) -> List[str]:
    """Return run_ids with context_status='ready' for a batch.

    Used by ContextBarrierWorker crash-recovery: when a batch is already in
    'generating' status but generation_events_published=0 (worker crashed between
    the DB transition and the Kafka publish), this re-fetches the ready run_ids
    so generation events can be re-published.
    """
    with _db() as conn:
        rows = conn.execute(
            "SELECT run_id FROM batch_run_members WHERE batch_id = ? AND context_status = 'ready'",
            (batch_id,),
        ).fetchall()
        return [r[0] for r in rows]


def get_batch(batch_id: str) -> Optional[Dict]:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM batch_runs WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if not row:
            return None
        batch = dict(row)
        members = conn.execute(
            "SELECT brm.batch_id, brm.run_id, brm.jira_id, "
            "COALESCE(wr.service, brm.service) AS service, "
            "brm.context_status, brm.generation_status, "
            "brm.deploy_status, brm.verify_status, "
            "wr.status AS run_status, wr.current_stage, wr.error, wr.pr_url "
            "FROM batch_run_members brm "
            "LEFT JOIN workflow_runs wr ON brm.run_id = wr.run_id "
            "WHERE brm.batch_id = ? ORDER BY brm.jira_id",
            (batch_id,),
        ).fetchall()
        batch["members"] = [dict(m) for m in members]
        return batch


def list_batches(limit: int = 20) -> List[Dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM batch_runs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def update_batch(batch_id: str, **kwargs) -> None:
    kwargs["updated_at"] = _now()
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [batch_id]
    with _db() as conn:
        conn.execute(f"UPDATE batch_runs SET {sets} WHERE batch_id = ?", vals)


def update_batch_member(run_id: str, **kwargs) -> None:
    """Update columns on a batch_run_members row identified by run_id."""
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [run_id]
    with _db() as conn:
        conn.execute(f"UPDATE batch_run_members SET {sets} WHERE run_id = ?", vals)


def try_advance_batch_to_generation(batch_id: str, run_id: str) -> List[str]:
    """Mark run_id context as ready.

    If all batch members are now resolved (none pending):
      - Atomically transitions batch status → 'generating'
      - Returns list of run_ids with context_status='ready' to fire generation for.
    Returns [] while siblings are still pending, or if another thread already fired.
    """
    with _db() as conn:
        # Idempotent: only transition pending → ready once
        cur = conn.execute(
            "UPDATE batch_run_members SET context_status = 'ready' "
            "WHERE batch_id = ? AND run_id = ? AND context_status = 'pending'",
            (batch_id, run_id),
        )
        if cur.rowcount > 0:
            conn.execute(
                "UPDATE batch_runs SET context_ready_count = context_ready_count + 1, updated_at = ? "
                "WHERE batch_id = ?",
                (_now(), batch_id),
            )

        batch_row = conn.execute(
            "SELECT status, on_context_failure FROM batch_runs WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if not batch_row or batch_row["status"] != "context_building":
            return []

        pending = conn.execute(
            "SELECT COUNT(*) FROM batch_run_members WHERE batch_id = ? AND context_status = 'pending'",
            (batch_id,),
        ).fetchone()[0]
        if pending > 0:
            return []

        # All members resolved — collect ready run_ids
        ready_rows = conn.execute(
            "SELECT run_id FROM batch_run_members WHERE batch_id = ? AND context_status = 'ready'",
            (batch_id,),
        ).fetchall()
        ready_run_ids = [r[0] for r in ready_rows]

        if not ready_run_ids:
            conn.execute(
                "UPDATE batch_runs SET status = 'failed', updated_at = ?, "
                "error = 'all Jiras failed context preparation' "
                "WHERE batch_id = ? AND status = 'context_building'",
                (_now(), batch_id),
            )
            return []

        # Atomic fire — rowcount=0 means another thread already fired
        cur2 = conn.execute(
            "UPDATE batch_runs SET status = 'generating', updated_at = ? "
            "WHERE batch_id = ? AND status = 'context_building'",
            (_now(), batch_id),
        )
        if cur2.rowcount == 0:
            return []
        return ready_run_ids


def try_handle_batch_member_failure(batch_id: str, run_id: str) -> List[str]:
    """Mark a batch member as context_failed and apply the batch failure policy.

    require_all: fails the entire batch immediately → returns [].
    best_effort: if all members now resolved, advances to generating → returns ready run_ids.
    Returns [] in all other cases (already handled, sibling still pending, all failed).
    """
    with _db() as conn:
        cur = conn.execute(
            "UPDATE batch_run_members SET context_status = 'failed' "
            "WHERE batch_id = ? AND run_id = ? AND context_status = 'pending'",
            (batch_id, run_id),
        )
        if cur.rowcount == 0:
            return []  # already handled

        batch_row = conn.execute(
            "SELECT status, on_context_failure FROM batch_runs WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if not batch_row or batch_row["status"] != "context_building":
            return []

        policy = batch_row["on_context_failure"]

        if policy == "require_all":
            conn.execute(
                "UPDATE batch_runs SET status = 'failed', updated_at = ?, "
                "error = 'Jira context prep failed (require_all policy)' "
                "WHERE batch_id = ? AND status = 'context_building'",
                (_now(), batch_id),
            )
            return []

        # best_effort — check if all siblings resolved
        pending = conn.execute(
            "SELECT COUNT(*) FROM batch_run_members WHERE batch_id = ? AND context_status = 'pending'",
            (batch_id,),
        ).fetchone()[0]
        if pending > 0:
            return []

        ready_rows = conn.execute(
            "SELECT run_id FROM batch_run_members WHERE batch_id = ? AND context_status = 'ready'",
            (batch_id,),
        ).fetchall()
        ready_run_ids = [r[0] for r in ready_rows]

        if not ready_run_ids:
            conn.execute(
                "UPDATE batch_runs SET status = 'failed', updated_at = ?, "
                "error = 'all Jiras failed context preparation' "
                "WHERE batch_id = ? AND status = 'context_building'",
                (_now(), batch_id),
            )
            return []

        cur2 = conn.execute(
            "UPDATE batch_runs SET status = 'generating', updated_at = ? "
            "WHERE batch_id = ? AND status = 'context_building'",
            (_now(), batch_id),
        )
        if cur2.rowcount == 0:
            return []
        return ready_run_ids


def fail_batch_member_for_run(run_id: str) -> None:
    """G3: Mark a batch member's context as failed and apply the batch failure policy.

    Called by the DLQ consumer when a context-stage event is dead-lettered, so the
    context barrier can unblock for any remaining ready members (best_effort) or fail
    the whole batch (require_all) without waiting for the 2-hour housekeeping timeout.

    No-op if the run is not part of a batch or the member is already in a terminal state.
    """
    with _db() as conn:
        row = conn.execute(
            "SELECT batch_id FROM batch_run_members WHERE run_id = ?", (run_id,)
        ).fetchone()
    if not row:
        return
    try_handle_batch_member_failure(row["batch_id"], run_id)


def fail_stale_batches(timeout_seconds: int = 7200) -> List[str]:
    """Fail batches stuck in context_building past timeout_seconds.

    Called periodically by the housekeeping thread. Returns list of batch_ids transitioned.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=timeout_seconds)).isoformat()
    with _db() as conn:
        stale = conn.execute(
            "SELECT batch_id FROM batch_runs WHERE status = 'context_building' AND updated_at < ?",
            (cutoff,),
        ).fetchall()
        failed_ids: List[str] = []
        for row in stale:
            bid = row[0]
            conn.execute(
                "UPDATE batch_run_members SET context_status = 'failed' "
                "WHERE batch_id = ? AND context_status = 'pending'",
                (bid,),
            )
            conn.execute(
                "UPDATE workflow_runs SET status = 'failed', current_stage = 'failed', "
                "error = 'barrier timeout: context not ready within 2h', updated_at = ? "
                "WHERE run_id IN (SELECT run_id FROM batch_run_members WHERE batch_id = ?) "
                "AND status NOT IN ('completed', 'failed')",
                (_now(), bid),
            )
            cur = conn.execute(
                "UPDATE batch_runs SET status = 'failed', updated_at = ?, "
                "error = 'barrier timeout: context not ready within 2h' "
                "WHERE batch_id = ? AND status = 'context_building'",
                (_now(), bid),
            )
            if cur.rowcount > 0:
                failed_ids.append(bid)
        return failed_ids


# ── Phase 0: Retrieval observability ──────────────────────────────────────────

def record_context_composition(
    run_id: str,
    stage: str,
    sections: dict,
    compile_attempts: int = 0,
    compile_success: int = 0,
    repair_passes: int = 0,
    first_compile_success: bool = False,
    hallucination_flags: Optional[List[str]] = None,
) -> None:
    """Upsert a retrieval-readiness snapshot for a run/stage. All args are optional."""
    total = sum(sections.values()) if sections else 0
    with _db() as conn:
        conn.execute(
            """INSERT INTO retrieval_readiness_metrics
               (run_id, stage, context_tokens_total,
                framework_tokens, cookbook_tokens, java_api_tokens,
                example_tokens, memory_tokens, diff_tokens, provider_pack_tokens,
                compile_attempts, compile_success, repair_passes,
                first_compile_success, hallucination_flags, recorded_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, stage, total,
                sections.get("framework", 0),
                sections.get("cookbook", 0),
                sections.get("java_api", 0),
                sections.get("examples", 0),
                sections.get("memory", 0),
                sections.get("diff", 0),
                sections.get("provider", 0),
                compile_attempts, compile_success, repair_passes,
                1 if first_compile_success else 0,
                json.dumps(hallucination_flags or []),
                _now(),
            ),
        )


def record_compile_failure(
    run_id: str,
    service: str,
    method_name: str,
    error_type: str,
    error_message: str,
    repair_attempt: int = 0,
    resolved: bool = False,
) -> None:
    """Record one compile failure pattern for baseline analysis."""
    with _db() as conn:
        conn.execute(
            """INSERT INTO compile_failure_patterns
               (run_id, service, method_name, error_type, error_message,
                repair_attempt, resolved, recorded_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (run_id, service, method_name, error_type, error_message[:500],
             repair_attempt, 1 if resolved else 0, _now()),
        )


def resolve_compile_failure(run_id: str, method_name: str, repair_attempt: int) -> None:
    """Mark the most-recent unresolved failure for method_name in this run as resolved."""
    with _db() as conn:
        conn.execute(
            """UPDATE compile_failure_patterns
               SET resolved = 1, repair_attempt = ?
               WHERE run_id = ? AND method_name = ? AND resolved = 0
               ORDER BY id DESC LIMIT 1""",
            (repair_attempt, run_id, method_name),
        )


def get_compile_failure_summary(service: str, limit: int = 100) -> List[Dict]:
    """Return top error types and counts for a service (for Phase 0 baseline KPIs)."""
    with _db() as conn:
        rows = conn.execute(
            """SELECT error_type,
                      COUNT(*) AS total,
                      SUM(resolved) AS resolved_count,
                      AVG(repair_attempt) AS avg_repair_attempt
               FROM compile_failure_patterns
               WHERE service = ?
               GROUP BY error_type
               ORDER BY total DESC
               LIMIT ?""",
            (service, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def get_context_composition_summary(run_id: str) -> List[Dict]:
    """Return all context composition snapshots for a run (debugging / dashboard)."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM retrieval_readiness_metrics WHERE run_id = ? ORDER BY recorded_at",
            (run_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_generation_published(batch_id: str) -> None:
    """B4: Set generation_events_published=1 after all generation.requested events are sent.

    Idempotent — safe to call more than once. Used by ContextBarrierWorker to prevent
    re-emission of generation events on Kafka re-delivery after a mid-publish crash.
    """
    with _db() as conn:
        conn.execute(
            "UPDATE batch_runs SET generation_events_published = 1, updated_at = ? WHERE batch_id = ?",
            (_now(), batch_id),
        )


def fail_stale_generating_batches(timeout_seconds: int = 14400) -> List[str]:
    """B5: Fail batches stuck in 'generating' status past timeout_seconds (default 4h).

    Parallel to fail_stale_batches() which handles 'context_building'. Called periodically
    by the housekeeping thread. Returns list of batch_ids transitioned to 'failed'.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=timeout_seconds)).isoformat()
    with _db() as conn:
        stale = conn.execute(
            "SELECT batch_id FROM batch_runs WHERE status = 'generating' AND updated_at < ?",
            (cutoff,),
        ).fetchall()
        failed_ids: List[str] = []
        for row in stale:
            bid = row[0]
            conn.execute(
                "UPDATE batch_run_members SET generation_status = 'failed' "
                "WHERE batch_id = ? AND generation_status = 'pending'",
                (bid,),
            )
            conn.execute(
                "UPDATE workflow_runs SET status = 'failed', current_stage = 'failed', "
                "error = 'generating phase timeout: not completed within 4h', updated_at = ? "
                "WHERE run_id IN (SELECT run_id FROM batch_run_members WHERE batch_id = ?) "
                "AND status NOT IN ('completed', 'failed')",
                (_now(), bid),
            )
            cur = conn.execute(
                "UPDATE batch_runs SET status = 'failed', updated_at = ?, "
                "error = 'generating phase timeout: not completed within 4h' "
                "WHERE batch_id = ? AND status = 'generating'",
                (_now(), bid),
            )
            if cur.rowcount > 0:
                failed_ids.append(bid)
        return failed_ids


def get_auto_retry_candidates(cutoff_iso: str, stages: tuple) -> List[Dict]:
    """B6: Return DLQ events eligible for auto-retry.

    Criteria: status='dead', stage in the given tuple, received_at before cutoff_iso.
    Only events that have never been requeued are returned (status stays 'dead' until
    requeue_event() is called, which sets it to 'requeued' — natural 1-retry cap).
    """
    placeholders = ",".join("?" * len(stages))
    with _db() as conn:
        rows = conn.execute(
            f"SELECT dlq_id, stage, run_id, jira_id FROM dlq_events "
            f"WHERE status = 'dead' AND stage IN ({placeholders}) AND received_at < ?",
            (*stages, cutoff_iso),
        ).fetchall()
        return [dict(r) for r in rows]


def reset_batch_for_retry(batch_id: str) -> Optional[List[Dict]]:
    """Reset a failed batch and all its members for a fresh retry.

    Returns list of {run_id, jira_id, service} dicts for re-publishing, or None if batch
    is not in 'failed' state.
    """
    with _db() as conn:
        batch_row = conn.execute(
            "SELECT status, config FROM batch_runs WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if not batch_row or batch_row["status"] != "failed":
            return None
        conn.execute(
            "UPDATE batch_runs SET status = 'context_building', context_ready_count = 0, "
            "generation_events_published = 0, regression_events_published = 0, "
            "error = NULL, updated_at = ? WHERE batch_id = ?",
            (_now(), batch_id),
        )
        conn.execute(
            "UPDATE batch_run_members "
            "SET context_status = 'pending', generation_status = 'pending', "
            "deploy_status = 'pending', verify_status = 'pending' "
            "WHERE batch_id = ?",
            (batch_id,),
        )
        members = conn.execute(
            "SELECT run_id, jira_id, service FROM batch_run_members WHERE batch_id = ?",
            (batch_id,),
        ).fetchall()
        for m in members:
            conn.execute(
                "UPDATE workflow_runs SET status = 'queued', error = NULL, "
                "current_stage = NULL, pr_url = NULL, updated_at = ? WHERE run_id = ?",
                (_now(), m["run_id"]),
            )
        result = [dict(m) for m in members]

    # Delete stale context_barrier artifacts so ContextBarrierWorker re-evaluates fresh on retry.
    # Must run outside the DB transaction to avoid holding the write lock during filesystem I/O.
    from ..core.run_state import RUNS_DIR
    for m in result:
        artifact = RUNS_DIR / m["run_id"] / "context_barrier.json"
        try:
            artifact.unlink(missing_ok=True)
        except Exception:
            pass

    return result


# ── Batch deploy / regression barriers ────────────────────────────────────────

def get_batch_id_for_run(run_id: str) -> Optional[str]:
    with _db() as conn:
        row = conn.execute(
            "SELECT batch_id FROM batch_run_members WHERE run_id = ?", (run_id,)
        ).fetchone()
        return row["batch_id"] if row else None


def mark_batch_member_deploy_ready(run_id: str) -> None:
    """Mark a batch member's Jenkins deploy as complete (success)."""
    update_batch_member(run_id, deploy_status="ready")


def mark_batch_member_deploy_skipped(run_id: str) -> None:
    """Deploy not run (e.g. scaffold skipped) — does not block batch barriers."""
    update_batch_member(run_id, deploy_status="skipped", verify_status="skipped")


def mark_batch_member_deploy_failed(run_id: str) -> None:
    """Mark deploy failed; fails the whole batch (require_all)."""
    batch_id = get_batch_id_for_run(run_id)
    update_batch_member(run_id, deploy_status="failed", verify_status="failed")
    if batch_id:
        fail_batch_for_deploy_or_verify(batch_id, "batch deploy failed for one or more Jiras")


def mark_batch_member_verify_failed(run_id: str) -> None:
    """Mark Argo verification failed; fails the whole batch."""
    batch_id = get_batch_id_for_run(run_id)
    update_batch_member(run_id, verify_status="failed")
    if batch_id:
        fail_batch_for_deploy_or_verify(batch_id, "batch ArgoCD verification failed for one or more Jiras")


def fail_batch_for_deploy_or_verify(batch_id: str, error: str) -> None:
    with _db() as conn:
        conn.execute(
            "UPDATE batch_runs SET status = 'failed', error = ?, updated_at = ? "
            "WHERE batch_id = ? AND status NOT IN ('failed', 'completed')",
            (error, _now(), batch_id),
        )


def batch_has_deploy_failures(batch_id: str) -> bool:
    with _db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM batch_run_members "
            "WHERE batch_id = ? AND deploy_status = 'failed'",
            (batch_id,),
        ).fetchone()
        return bool(row and row["cnt"] > 0)


def all_batch_deploys_ready(batch_id: str) -> bool:
    """True when no member is still pending deploy (ready/skipped/failed are terminal)."""
    with _db() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) AS cnt FROM batch_run_members "
            "WHERE batch_id = ? AND deploy_status = 'pending'",
            (batch_id,),
        ).fetchone()
        return pending["cnt"] == 0 if pending else False


def try_advance_batch_to_regression(batch_id: str, run_id: str) -> List[str]:
    """Mark run_id verified; when all batch members are verified, return all run_ids.

    Returns [] while siblings still pending. Returns [] if batch already fired or
    any member failed deploy/verify. Caller publishes deployment_verified for returned ids.
    """
    with _db() as conn:
        conn.execute(
            "UPDATE batch_run_members SET verify_status = 'ready' "
            "WHERE batch_id = ? AND run_id = ? AND verify_status = 'pending'",
            (batch_id, run_id),
        )

        failed = conn.execute(
            "SELECT COUNT(*) AS cnt FROM batch_run_members "
            "WHERE batch_id = ? AND verify_status = 'failed'",
            (batch_id,),
        ).fetchone()
        if failed and failed["cnt"] > 0:
            return []

        pending = conn.execute(
            "SELECT COUNT(*) AS cnt FROM batch_run_members "
            "WHERE batch_id = ? AND verify_status = 'pending'",
            (batch_id,),
        ).fetchone()
        if pending and pending["cnt"] > 0:
            return []

        cur = conn.execute(
            "UPDATE batch_runs SET regression_events_published = 1, updated_at = ? "
            "WHERE batch_id = ? AND regression_events_published = 0",
            (_now(), batch_id),
        )
        if cur.rowcount == 0:
            return []

        rows = conn.execute(
            "SELECT run_id FROM batch_run_members "
            "WHERE batch_id = ? AND verify_status = 'ready'",
            (batch_id,),
        ).fetchall()
        return [r["run_id"] for r in rows]


def get_run_ids_for_batch_regression_replay(batch_id: str) -> List[str]:
    """Return verified run_ids when regression events were not fully published (crash recovery)."""
    with _db() as conn:
        batch = conn.execute(
            "SELECT regression_events_published FROM batch_runs WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if not batch or not batch["regression_events_published"]:
            return []
        rows = conn.execute(
            "SELECT run_id FROM batch_run_members "
            "WHERE batch_id = ? AND verify_status = 'ready'",
            (batch_id,),
        ).fetchall()
        return [r["run_id"] for r in rows]


# ── Deployment verification state ─────────────────────────────────────────────

def upsert_verification(run_id: str, service: str, result: dict) -> None:
    """Write (or overwrite) a per-service ArgoCD verification result."""
    import json as _json
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO deployment_verification_state
                (run_id, service, argocd_app, expected_tag,
                 check_healthy, check_synced, check_tag, check_pods,
                 passed, failure_reasons, verified_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, service) DO UPDATE SET
                argocd_app      = excluded.argocd_app,
                expected_tag    = excluded.expected_tag,
                check_healthy   = excluded.check_healthy,
                check_synced    = excluded.check_synced,
                check_tag       = excluded.check_tag,
                check_pods      = excluded.check_pods,
                passed          = excluded.passed,
                failure_reasons = excluded.failure_reasons,
                verified_at     = excluded.verified_at
            """,
            (
                run_id,
                service,
                result.get("argocd_app", ""),
                result.get("expected_tag", ""),
                int(result.get("check_healthy", False)),
                int(result.get("check_synced", False)),
                int(result.get("check_tag", False)),
                int(result.get("check_pods", False)),
                int(result.get("passed", False)),
                _json.dumps(result.get("failure_reasons", [])),
                _now(),
            ),
        )


def get_verification(run_id: str) -> List[Dict]:
    """Return all per-service verification rows for a run."""
    import json as _json
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM deployment_verification_state WHERE run_id = ?",
            (run_id,),
        ).fetchall()
    result = []
    for row in rows:
        d = dict(row)
        try:
            d["failure_reasons"] = _json.loads(d.get("failure_reasons") or "[]")
        except Exception:
            d["failure_reasons"] = []
        result.append(d)
    return result


def all_services_verified(run_id: str, expected_count: int) -> bool:
    """Return True when all expected services have passed verification."""
    with _db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM deployment_verification_state "
            "WHERE run_id = ? AND passed = 1",
            (run_id,),
        ).fetchone()
    return (row["cnt"] if row else 0) >= expected_count
