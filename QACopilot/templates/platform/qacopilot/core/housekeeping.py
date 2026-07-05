"""Periodic housekeeping tasks — barrier timeout enforcement and worktree cleanup.

Started as a daemon thread by the FastAPI lifespan.  All tasks are non-fatal:
exceptions are logged and the loop continues on the next tick.
"""
from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

# Tunable via env vars
import os
_BARRIER_TIMEOUT_HOURS: float = float(os.environ.get("BATCH_BARRIER_TIMEOUT_HOURS", "2"))
_GENERATING_TIMEOUT_HOURS: float = float(os.environ.get("BATCH_GENERATING_TIMEOUT_HOURS", "4"))
_WORKTREE_MAX_AGE_HOURS: float = float(os.environ.get("WORKTREE_MAX_AGE_HOURS", "6"))
_TICK_SECONDS: int = int(os.environ.get("HOUSEKEEPING_TICK_SECONDS", "300"))  # 5 min


def _run_barrier_timeout() -> None:
    from ..orchestrator import state as db
    timeout_secs = int(_BARRIER_TIMEOUT_HOURS * 3600)
    try:
        failed = db.fail_stale_batches(timeout_seconds=timeout_secs)
        if failed:
            logger.warning(
                "housekeeping: barrier timeout — failed %d stale batch(es): %s",
                len(failed),
                [b[:8] for b in failed],
            )
    except Exception as e:
        logger.warning("housekeeping: barrier timeout check failed: %s", e)


def _run_generating_timeout() -> None:
    """B5: Fail batches stuck in 'generating' past _GENERATING_TIMEOUT_HOURS."""
    from ..orchestrator import state as db
    timeout_secs = int(_GENERATING_TIMEOUT_HOURS * 3600)
    try:
        failed = db.fail_stale_generating_batches(timeout_seconds=timeout_secs)
        if failed:
            logger.warning(
                "housekeeping: generating timeout — failed %d stale batch(es): %s",
                len(failed),
                [b[:8] for b in failed],
            )
    except Exception as e:
        logger.warning("housekeeping: generating timeout check failed: %s", e)


def _run_worktree_cleanup() -> None:
    try:
        from pathlib import Path
        from ..core.config import get_checkout_root, get_service_repo_path
        from ..core.git_client import GitClient
        from ..orchestrator import state as db

        worktrees_root = get_checkout_root() / ".worktrees"
        if not worktrees_root.exists():
            return

        for run_dir in worktrees_root.iterdir():
            if not run_dir.is_dir():
                continue
            run_id = run_dir.name
            run = db.get_run(run_id)
            run_status = (run or {}).get("status")
            # Keep worktrees for genuinely active runs
            if run_status == "queued":
                continue
            if run_status == "running":
                # Allow cleanup if the run has been "running" longer than _WORKTREE_MAX_AGE_HOURS —
                # indicates a dead worker that never updated its status.
                import os as _os
                try:
                    age_hours = (time.time() - _os.path.getmtime(run_dir)) / 3600
                    if age_hours < _WORKTREE_MAX_AGE_HOURS:
                        continue
                    logger.info(
                        "housekeeping: run %s stuck in 'running' for %.1fh — cleaning worktree",
                        run_id[:8], age_hours,
                    )
                except OSError:
                    continue
            # Remove all service worktrees under this run_id dir
            for svc_dir in list(run_dir.iterdir()):
                if not svc_dir.is_dir():
                    continue
                svc_name = svc_dir.name
                try:
                    main_path = get_service_repo_path(svc_name)
                    if main_path.exists():
                        GitClient.remove_worktree(main_path, svc_dir)
                    else:
                        import shutil
                        shutil.rmtree(svc_dir, ignore_errors=True)
                except Exception as e:
                    logger.warning(
                        "housekeeping: worktree cleanup failed for %s/%s: %s",
                        run_id[:8], svc_name, e,
                    )
            # Remove the run_id dir if now empty
            try:
                if run_dir.exists() and not any(run_dir.iterdir()):
                    run_dir.rmdir()
            except Exception:
                pass
    except Exception as e:
        logger.warning("housekeeping: worktree cleanup task failed: %s", e)


_DIFF_RETENTION_DAYS: int = int(os.environ.get("DIFF_RETENTION_DAYS", "7"))


def _run_diff_cleanup() -> None:
    """Remove full-diff files older than _DIFF_RETENTION_DAYS to prevent disk exhaustion."""
    try:
        from pathlib import Path
        from ..core.config import get_platform_root
        diffs_dir = get_platform_root() / "outputs" / "diffs"
        if not diffs_dir.exists():
            return
        cutoff = time.time() - _DIFF_RETENTION_DAYS * 86400
        removed = 0
        for f in diffs_dir.glob("full_diff_*.txt"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                pass
        if removed:
            logger.info("housekeeping: removed %d stale diff file(s) older than %dd", removed, _DIFF_RETENTION_DAYS)
    except Exception as e:
        logger.warning("housekeeping: diff cleanup failed: %s", e)


def _loop() -> None:
    tick = 0
    while True:
        time.sleep(_TICK_SECONDS)
        tick += 1
        _run_barrier_timeout()
        _run_generating_timeout()   # B5: also expire batches stuck in 'generating'
        # Worktree + diff cleanup runs every 12 ticks (≈1 hour at default 5-min tick)
        if tick % 12 == 0:
            _run_worktree_cleanup()
            _run_diff_cleanup()


_started = False
_started_lock = threading.Lock()


def start() -> threading.Thread:
    """Start the housekeeping daemon thread. Safe to call multiple times — only starts once."""
    global _started
    with _started_lock:
        if _started:
            logger.debug("housekeeping already running — skipping duplicate start")
            return None
        _started = True
    t = threading.Thread(target=_loop, daemon=True, name="housekeeping")
    t.start()
    logger.info(
        "housekeeping started — tick=%ds barrier_timeout=%.1fh generating_timeout=%.1fh worktree_max_age=%.1fh",
        _TICK_SECONDS, _BARRIER_TIMEOUT_HOURS, _GENERATING_TIMEOUT_HOURS, _WORKTREE_MAX_AGE_HOURS,
    )
    return t
