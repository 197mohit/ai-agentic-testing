"""
run_logger.py — Per-run worker log capture.

Captures Python logging output for a specific run_id and writes it to
outputs/runs/{run_id}/worker.log so the UI can fetch/stream it.

Usage:
    # In base_worker.py before calling process():
    with run_log_context(run_id):
        payload = self.process(event)

    # API reads the log file:
    get_run_log_lines(run_id, offset=0, limit=500)
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import List, Optional

from .config import get_platform_root

# ── Thread-local storage for current run_id ────────────────────────────────────
_local = threading.local()

RUNS_DIR = get_platform_root() / "outputs" / "runs"

LOG_FILENAME = "worker.log"

# Log format written to per-run files
_FILE_FMT = "%(asctime)s [%(levelname)s] %(name)s — %(message)s"
_DATE_FMT = "%H:%M:%S"


def current_run_id() -> Optional[str]:
    """Return the run_id being processed on this thread, or None."""
    return getattr(_local, "run_id", None)


class _RunFileHandler(logging.Handler):
    """
    Logging handler that writes records to outputs/runs/{run_id}/worker.log.
    Only fires when a run_id is active on the current thread.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(logging.Formatter(_FILE_FMT, datefmt=_DATE_FMT))
        self._lock = threading.Lock()
        self._handles: dict[str, "logging.FileHandler"] = {}

    def _get_handle(self, run_id: str) -> "logging.FileHandler":
        with self._lock:
            if run_id not in self._handles:
                log_path = RUNS_DIR / run_id / LOG_FILENAME
                log_path.parent.mkdir(parents=True, exist_ok=True)
                fh = logging.FileHandler(str(log_path), mode="a", encoding="utf-8")
                fh.setFormatter(self.formatter)
                self._handles[run_id] = fh
            return self._handles[run_id]

    def _close_handle(self, run_id: str) -> None:
        with self._lock:
            fh = self._handles.pop(run_id, None)
            if fh:
                fh.close()

    def emit(self, record: logging.LogRecord) -> None:
        run_id = current_run_id()
        if not run_id:
            return
        try:
            fh = self._get_handle(run_id)
            fh.emit(record)
            fh.flush()
        except Exception:
            self.handleError(record)


# Singleton handler — installed once on the root logger
_handler = _RunFileHandler()
_handler.setLevel(logging.INFO)
_installed = False


def _ensure_installed() -> None:
    global _installed
    if _installed:
        return
    logging.getLogger().addHandler(_handler)
    _installed = True


@contextmanager
def run_log_context(run_id: str):
    """
    Context manager: sets run_id on the current thread so _RunFileHandler
    routes log lines to outputs/runs/{run_id}/worker.log.
    """
    _ensure_installed()
    _local.run_id = run_id
    try:
        yield
    finally:
        _local.run_id = None
        _handler._close_handle(run_id)


# ── Log file reader ────────────────────────────────────────────────────────────

def get_run_log_path(run_id: str) -> Path:
    return RUNS_DIR / run_id / LOG_FILENAME


def get_run_log_lines(
    run_id: str,
    offset: int = 0,
    limit: int = 500,
) -> dict:
    """
    Read lines from the run's worker.log starting at *offset* (line number).

    Returns:
        {
          "lines": ["09:12:01 [INFO] ...", ...],
          "total": 142,        # total lines in file so far
          "offset": 50,        # next offset to pass for incremental fetch
          "has_more": False,
        }
    """
    log_path = get_run_log_path(run_id)
    if not log_path.exists():
        return {"lines": [], "total": 0, "offset": 0, "has_more": False}

    try:
        all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"lines": [], "total": 0, "offset": 0, "has_more": False}

    total = len(all_lines)
    sliced = all_lines[offset: offset + limit]
    next_offset = offset + len(sliced)

    return {
        "lines": sliced,
        "total": total,
        "offset": next_offset,
        "has_more": next_offset < total,
    }
