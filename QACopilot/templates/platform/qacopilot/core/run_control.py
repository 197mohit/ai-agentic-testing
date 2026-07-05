"""Cooperative cancellation — workers and agents stop when a run is marked cancelled."""
from __future__ import annotations

import json
from typing import Optional

from ..orchestrator import state as db
from .run_state import RUNS_DIR, is_valid_run_id


class RunCancelled(Exception):
    """Raised when work must stop because the run was cancelled."""

    def __init__(self, reason: str = "cancelled by user") -> None:
        self.reason = reason
        super().__init__(reason)


def _error_indicates_cancel(error: Optional[str]) -> bool:
    if not error:
        return False
    return "cancel" in str(error).strip().lower()


def is_run_cancelled(run_id: Optional[str]) -> bool:
    """
    True when the run should not continue (manual cancel, API, or CLI).

    Checks SQLite ``workflow_runs.error`` first (persists even if status was set
    back to ``running`` by a worker), then ``run_meta.json``.
    """
    if not run_id or not is_valid_run_id(run_id):
        return False

    rid = run_id.strip()
    row = db.get_run(rid)
    if row and _error_indicates_cancel(row.get("error")):
        return True

    meta_path = RUNS_DIR / rid / "run_meta.json"
    if not meta_path.is_file():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False

    if _error_indicates_cancel(meta.get("error")):
        return True

    stages = meta.get("stages") or {}
    for stage_data in stages.values():
        if isinstance(stage_data, dict) and _error_indicates_cancel(stage_data.get("error")):
            return True
    return False


def cancellation_reason(run_id: Optional[str]) -> Optional[str]:
    """Human-readable cancel reason when :func:`is_run_cancelled` is true."""
    if not is_run_cancelled(run_id):
        return None
    if not run_id or not is_valid_run_id(run_id):
        return None

    rid = run_id.strip()
    row = db.get_run(rid)
    if row and _error_indicates_cancel(row.get("error")):
        return str(row.get("error") or "").strip() or "cancelled by user"

    meta_path = RUNS_DIR / rid / "run_meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            err = meta.get("error")
            if _error_indicates_cancel(err):
                return str(err).strip() or "cancelled by user"
            for stage_data in (meta.get("stages") or {}).values():
                if isinstance(stage_data, dict):
                    err = stage_data.get("error")
                    if _error_indicates_cancel(err):
                        return str(err).strip() or "cancelled by user"
        except (OSError, json.JSONDecodeError):
            pass
    return "cancelled by user"


def assert_run_not_cancelled(run_id: Optional[str]) -> None:
    """Raise :class:`RunCancelled` if the run was cancelled."""
    if is_run_cancelled(run_id):
        raise RunCancelled(cancellation_reason(run_id) or "cancelled by user")


def cancel_workflow_run(run_id: str, *, reason: str = "cancelled by user") -> dict:
    """Mark a workflow run as cancelled so workers stop cooperatively.

    Updates SQLite first (workers check ``error`` for ``cancel``), then ``run_meta.json``
    when the run directory exists.

    Returns a result dict with ``cancelled`` (bool). Does not kill in-flight OS processes.
    """
    from .run_state import fail_run

    if not is_valid_run_id(run_id):
        raise ValueError(f"Invalid run_id: {run_id!r}")

    rid = run_id.strip()
    run = db.get_run(rid)
    if not run:
        raise LookupError(f"Run '{rid}' not found")

    if is_run_cancelled(rid):
        return {
            "run_id": rid,
            "status": run.get("status") or "failed",
            "cancelled": True,
            "already_cancelled": True,
            "error": cancellation_reason(rid) or reason,
        }

    status = (run.get("status") or "").strip()
    if status == "completed":
        return {
            "run_id": rid,
            "status": status,
            "cancelled": False,
            "message": "Run already completed",
        }

    if status == "failed":
        return {
            "run_id": rid,
            "status": status,
            "cancelled": False,
            "message": "Run already failed",
        }

    stage = (run.get("current_stage") or "cancelled").strip() or "cancelled"
    db.update_run(rid, status="failed", error=reason, current_stage=stage)
    try:
        fail_run(rid, stage, reason)
    except FileNotFoundError:
        pass

    return {"run_id": rid, "status": "failed", "cancelled": True, "error": reason}
