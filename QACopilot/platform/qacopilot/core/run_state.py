"""Run state management — correlates all artifacts from a single pipeline execution."""
from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .config import get_platform_root

RUNS_DIR = get_platform_root() / "outputs" / "runs"

_RUN_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def is_valid_run_id(run_id: str) -> bool:
    """Reject path traversal / garbage; run IDs are UUIDs."""
    return bool(run_id and _RUN_ID_RE.match(run_id.strip()))


def delete_run_directory(run_id: str) -> bool:
    """Remove ``outputs/runs/<run_id>/`` if it exists. Returns True if a directory was removed."""
    if not is_valid_run_id(run_id):
        raise ValueError(f"Invalid run_id: {run_id!r}")
    d = RUNS_DIR / run_id.strip()
    if not d.is_dir():
        return False
    shutil.rmtree(d, ignore_errors=False)
    return True


def create_run(ticket_id: str, llm: Optional[str] = None, options: Optional[Dict] = None) -> str:
    """Create a new run directory and write run_meta.json. Returns run_id."""
    run_id = str(uuid.uuid4())
    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    meta = {
        "run_id": run_id,
        "ticket_id": ticket_id,
        "llm": llm or "default",
        "options": options or {},
        "status": "queued",
        "started_at": _now(),
        "completed_at": None,
        "stages": {},
    }
    _write_json(run_dir / "run_meta.json", meta)
    return run_id


def save_artifact(run_id: str, stage: str, data: Any) -> Path:
    """Persist a stage artifact as JSON inside the run directory."""
    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)  # recover if dir was deleted mid-run (e.g. after DELETE endpoint)
    path = run_dir / f"{stage}.json"
    _write_json(path, data)
    if isinstance(data, dict) and data.get("skipped") is True:
        reason = data.get("reason")
        _update_stage(
            run_id, stage, "skipped", reason=str(reason) if reason is not None else None
        )
    else:
        _update_stage(run_id, stage, "completed")
    return path


def load_artifact(run_id: str, stage: str) -> Optional[Dict]:
    """Load a previously saved stage artifact. Returns None if not found."""
    try:
        path = _run_dir(run_id) / f"{stage}.json"
    except FileNotFoundError:
        return None
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def complete_run(run_id: str, status: str = "completed") -> None:
    """Mark run as completed (or failed). Updates run_meta.json.

    No-ops if the run directory was deleted (e.g. after DELETE endpoint) —
    SQLite is the authoritative source of truth for run status.

    Never downgrades a terminal state: if the run is already 'failed' and caller
    passes status='completed' (e.g. MemoryWorker replaying a deployment.completed
    event), the write is skipped so the filesystem reflects the correct outcome.
    """
    run_dir = RUNS_DIR / run_id
    meta_path = run_dir / "run_meta.json"
    if not meta_path.exists():
        return
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    current = meta.get("status", "")
    # Terminal states must not be overwritten with a less-severe status.
    if current == "failed" and status != "failed":
        return
    meta["status"] = status
    meta["completed_at"] = _now()
    _write_json(meta_path, meta)


def fail_run(run_id: str, stage: str, error: str) -> None:
    """Mark a stage as failed and mark the overall run as failed."""
    _update_stage(run_id, stage, "failed", error=error)
    complete_run(run_id, status="failed")


def run_dir(run_id: str) -> Path:
    return _run_dir(run_id)


def _run_dir(run_id: str) -> Path:
    d = RUNS_DIR / run_id
    if not d.exists():
        raise FileNotFoundError(f"Run '{run_id}' not found in {RUNS_DIR}")
    return d


def _update_stage(
    run_id: str,
    stage: str,
    status: str,
    error: Optional[str] = None,
    reason: Optional[str] = None,
) -> None:
    run_dir = RUNS_DIR / run_id
    meta_path = run_dir / "run_meta.json"
    if not meta_path.exists():
        return
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    entry: Dict[str, Any] = {"status": status, "at": _now()}
    if error:
        entry["error"] = error
    if reason:
        entry["reason"] = reason
    meta["stages"][stage] = entry
    _write_json(meta_path, meta)


def _write_json(path: Path, data: Any) -> None:
    # Atomic write: write to a temp file then rename so a crash mid-write never leaves a partial file.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
