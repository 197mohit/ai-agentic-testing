"""
Persistent run state store — SQLite-backed.

Both RegressionManager and CodeCoverageManager write here so run state
survives server restarts.  Each run's full status snapshot is stored as
a JSON blob; the table columns are only for fast filtering.

On startup, any run that was RUNNING when the server died is automatically
marked ERROR so callers never see a permanently-stuck RUNNING state.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

_DEFAULT_DB = Path(__file__).resolve().parent / "runs.db"


class RunStore:
    """Thread-safe SQLite store for regression and codecoverage run state."""

    def __init__(self, db_path: Path = _DEFAULT_DB):
        self._db_path = db_path
        self._local = threading.local()
        self._init_db()
        self._mark_interrupted_runs()

    # ── connection (one per thread) ──────────────────────────────

    def _conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn"):
            conn = sqlite3.connect(str(self._db_path))
            conn.row_factory = sqlite3.Row
            self._local.conn = conn
        return self._local.conn

    # ── schema ────────────────────────────────────────────────────

    def _init_db(self) -> None:
        with sqlite3.connect(str(self._db_path)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id      TEXT PRIMARY KEY,
                    type        TEXT NOT NULL,
                    status      TEXT NOT NULL,
                    started_at  REAL,
                    finished_at REAL,
                    snapshot    TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_type   ON runs(type)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status)")
            conn.commit()

    def _mark_interrupted_runs(self) -> None:
        """On startup, runs still marked RUNNING were killed mid-flight — mark ERROR."""
        with sqlite3.connect(str(self._db_path)) as conn:
            rows = conn.execute(
                "SELECT run_id, snapshot FROM runs WHERE status = 'RUNNING'"
            ).fetchall()
            for run_id, snapshot_str in rows:
                try:
                    snap = json.loads(snapshot_str)
                    snap["status"] = "ERROR"
                    snap["error"] = "Server restarted while run was in progress"
                    conn.execute(
                        "UPDATE runs SET status='ERROR', snapshot=? WHERE run_id=?",
                        (json.dumps(snap, default=str), run_id),
                    )
                    logger.warning("Marked interrupted run '%s' as ERROR", run_id)
                except Exception as exc:
                    logger.error("Failed to mark run '%s' interrupted: %s", run_id, exc)
            conn.commit()

    # ── public API ────────────────────────────────────────────────

    def save(self, run_id: str, run_type: str, snapshot: dict) -> None:
        """Insert or update a run's full state snapshot."""
        try:
            conn = self._conn()
            conn.execute(
                """
                INSERT INTO runs (run_id, type, status, started_at, finished_at, snapshot)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status      = excluded.status,
                    finished_at = excluded.finished_at,
                    snapshot    = excluded.snapshot
                """,
                (
                    run_id,
                    run_type,
                    snapshot.get("status", "UNKNOWN"),
                    snapshot.get("started_at"),
                    snapshot.get("finished_at"),
                    json.dumps(snapshot, default=str),
                ),
            )
            conn.commit()
        except Exception as exc:
            logger.error("RunStore.save failed for '%s': %s", run_id, exc)

    def get(self, run_id: str) -> dict | None:
        """Load a run snapshot by run_id. Returns None if not found."""
        try:
            row = self._conn().execute(
                "SELECT snapshot FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            return json.loads(row[0]) if row else None
        except Exception as exc:
            logger.error("RunStore.get failed for '%s': %s", run_id, exc)
            return None

    def list_recent(self, run_type: str | None = None, limit: int = 50) -> list[dict]:
        """List recent runs ordered by start time, optionally filtered by type."""
        try:
            if run_type:
                rows = self._conn().execute(
                    "SELECT snapshot FROM runs WHERE type=? ORDER BY started_at DESC LIMIT ?",
                    (run_type, limit),
                ).fetchall()
            else:
                rows = self._conn().execute(
                    "SELECT snapshot FROM runs ORDER BY started_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [json.loads(r[0]) for r in rows]
        except Exception as exc:
            logger.error("RunStore.list_recent failed: %s", exc)
            return []
