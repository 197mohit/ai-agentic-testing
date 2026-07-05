"""Lightweight metrics logger for scaffold runs.

Appends one CSV row per `--write` scaffold invocation to
``QACopilot/outputs/metrics.csv``. The schema is preserved (and rewritten with
new columns) when fields evolve, so existing rows stay readable.

This is intentionally tiny: no external deps, all writes are best-effort and
silent on failure (metrics must never break a real run).
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import get_platform_root

METRICS_FILENAME = "metrics.csv"

# Canonical column order — new fields can be appended at the end.
COLUMNS: List[str] = [
    "timestamp_utc",
    "ticket_id",
    "service",
    "mode",                 # stubs | implement
    "llm_provider",
    "cases_total",
    "files_new",
    "files_appended",
    "methods_added",
    "compile_ok",           # true | false | skipped
    "compile_attempts",
    "repair_attempts_used",
    "forbidden_hits",
    "code_validation_failures",
    "llm_failures",
    "duration_seconds",
    "pr_url",
    "pr_error",
    "compile_skipped_reason",
    "repair_fallback",
    "repair_methods_regenerated",
    "llm_calls",
    "llm_input_tokens",
    "llm_output_tokens",
    "static_prefix_chars",
]


def metrics_path() -> Path:
    return get_platform_root() / "outputs" / METRICS_FILENAME


def _coerce(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def record_run(row: Dict[str, Any]) -> Optional[Path]:
    """Append a single row to the metrics CSV. Best-effort, never raises."""
    try:
        path = metrics_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not path.exists() or path.stat().st_size == 0

        full_row = {col: _coerce(row.get(col)) for col in COLUMNS}
        full_row["timestamp_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

        with path.open("a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            if is_new:
                writer.writeheader()
            writer.writerow(full_row)
        return path
    except Exception:
        return None


def read_recent(limit: int = 20) -> List[Dict[str, str]]:
    """Return up to ``limit`` most-recent rows (chronological tail), or []."""
    path = metrics_path()
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
    except Exception:
        return []
    return rows[-limit:]


def summary() -> Dict[str, Any]:
    """Aggregate stats across the entire log."""
    rows = read_recent(limit=10_000)
    if not rows:
        return {
            "total_runs": 0,
            "compile_pass": 0,
            "compile_fail": 0,
            "compile_skipped": 0,
            "first_run_compile_pass": 0,
            "repair_recoveries": 0,
            "forbidden_hits_total": 0,
            "llm_failures_total": 0,
        }

    total = len(rows)
    pass_count = sum(1 for r in rows if r.get("compile_ok") == "true")
    fail_count = sum(1 for r in rows if r.get("compile_ok") == "false")
    skipped = sum(1 for r in rows if r.get("compile_ok") == "skipped")
    first_run_pass = sum(
        1
        for r in rows
        if r.get("compile_ok") == "true" and (r.get("compile_attempts") in ("", "0", "1"))
    )
    repair_recoveries = sum(
        1
        for r in rows
        if r.get("compile_ok") == "true"
        and r.get("compile_attempts") not in ("", "0", "1")
    )
    forbidden_total = sum(int(r.get("forbidden_hits") or 0) for r in rows)
    llm_failures_total = sum(int(r.get("llm_failures") or 0) for r in rows)
    llm_calls_total = sum(int(r.get("llm_calls") or 0) for r in rows)
    llm_input_total = sum(int(r.get("llm_input_tokens") or 0) for r in rows)
    llm_output_total = sum(int(r.get("llm_output_tokens") or 0) for r in rows)

    return {
        "total_runs": total,
        "compile_pass": pass_count,
        "compile_fail": fail_count,
        "compile_skipped": skipped,
        "first_run_compile_pass": first_run_pass,
        "repair_recoveries": repair_recoveries,
        "forbidden_hits_total": forbidden_total,
        "llm_failures_total": llm_failures_total,
        "llm_calls_total": llm_calls_total,
        "llm_input_tokens_total": llm_input_total,
        "llm_output_tokens_total": llm_output_total,
    }
