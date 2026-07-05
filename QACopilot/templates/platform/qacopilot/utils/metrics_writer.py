"""Append-only CSV metrics for PR-First decision tracking.

Each DiffWorker run appends one row to outputs/metrics.csv so operators can
observe source distribution over time and tune pr_first thresholds accordingly.

CSV columns:
  ts            ISO-8601 UTC timestamp
  run_id        first 8 chars of run_id
  jira_id       e.g. PG-5851
  service       e.g. instaproxy
  source        pr_analysis | hybrid | git_diff | jira_only
  confidence    0.00–1.00
  changed_files count of changed files in ChangeContext
  pr_url        PR URL if resolved, else empty
  fallback_reason  if git_diff chosen, why; else empty
"""
from __future__ import annotations

import csv
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .file_utils import OUTPUTS_DIR

logger = logging.getLogger(__name__)

_METRICS_FILE = OUTPUTS_DIR / "metrics.csv"
_COLUMNS = [
    "ts", "run_id", "jira_id", "service",
    "source", "confidence", "changed_files",
    "pr_url", "fallback_reason",
]
_lock = threading.Lock()


def record_diff_decision(
    *,
    run_id: str,
    jira_id: str,
    service: str,
    source: str,
    confidence: float,
    changed_files_count: int,
    pr_url: Optional[str] = None,
    fallback_reason: Optional[str] = None,
) -> None:
    """Append one row to outputs/metrics.csv. Non-fatal on any error."""
    try:
        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        write_header = not _METRICS_FILE.exists() or _METRICS_FILE.stat().st_size == 0
        row = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "run_id": run_id[:8],
            "jira_id": jira_id,
            "service": service,
            "source": source,
            "confidence": f"{confidence:.2f}",
            "changed_files": changed_files_count,
            "pr_url": pr_url or "",
            "fallback_reason": fallback_reason or "",
        }
        with _lock:
            with _METRICS_FILE.open("a", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=_COLUMNS)
                if write_header:
                    writer.writeheader()
                writer.writerow(row)
        logger.debug("metrics recorded: %s source=%s confidence=%.2f", jira_id, source, confidence)
    except Exception as e:
        logger.warning("metrics_writer failed (non-fatal): %s", e)
