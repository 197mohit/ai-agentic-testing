"""
P4 — Aggregate run statistics for skill health visibility.

Scans outputs/runs/*/skill_feedback.json across all runs for a service
and produces aggregated metrics: compile success rate trend, stub rate trend,
top recurring missing symbols, overlay health, and pending review count.

Intended for `skill stats <service>` CLI and CI health dashboards.
Never raises — all errors are logged and swallowed.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

_DEFAULT_LIMIT = 50   # max runs to scan (most recent first)
_TREND_WINDOW  = 10   # runs used for "recent" trend metrics


def _platform_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[2]   # platform/


def _runs_dir() -> Path:
    return _platform_root().parent / "outputs" / "runs"


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


# ── feedback scanning ─────────────────────────────────────────────────────────

def _load_feedback_files(service: str, limit: int) -> List[dict]:
    """Return feedback bundles for this service, newest-first, up to limit."""
    runs_dir = _runs_dir()
    if not runs_dir.exists():
        return []

    candidates: List[tuple] = []  # (mtime, path)
    for run_dir in runs_dir.iterdir():
        if not run_dir.is_dir():
            continue
        fb = run_dir / "skill_feedback.json"
        if not fb.exists():
            continue
        try:
            candidates.append((fb.stat().st_mtime, fb))
        except OSError:
            continue

    candidates.sort(key=lambda t: t[0], reverse=True)  # newest first

    results: List[dict] = []
    for _, fb_path in candidates[:limit * 3]:  # over-scan to filter by service
        try:
            data = json.loads(fb_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("service") != service:
            continue
        results.append(data)
        if len(results) >= limit:
            break

    return results


# ── overlay / review inspection ───────────────────────────────────────────────

def _overlay_summary(service: str) -> dict:
    path = _skills_root() / service / "learned" / "minimal-api-overrides.yaml"
    if not path.exists():
        return {"total": 0, "ready_to_promote": 0, "stale": 0, "entries": []}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    except Exception:
        return {"total": 0, "ready_to_promote": 0, "stale": 0, "entries": []}

    entries = data.get("learned_additions") or []
    ready = sum(
        1 for e in entries
        if e.get("confidence", 0) >= 0.85 and e.get("successful_uses", 0) >= 3
    )
    stale = sum(1 for e in entries if e.get("confidence", 0) < 0.60)
    return {
        "total": len(entries),
        "ready_to_promote": ready,
        "stale": stale,
        "entries": [
            {
                "path": e.get("path", "?"),
                "confidence": round(e.get("confidence", 0), 3),
                "successful_uses": e.get("successful_uses", 0),
                "occurrence_count": e.get("occurrence_count", 1),
            }
            for e in entries
        ],
    }


def _review_pending(service: str) -> int:
    review_dir = _skills_root() / service / "learned" / "review"
    if not review_dir.exists():
        return 0
    return sum(1 for f in review_dir.glob("*.md"))


# ── aggregation ───────────────────────────────────────────────────────────────

def collect_service_stats(service: str, limit: int = _DEFAULT_LIMIT) -> dict:
    """
    Aggregate skill_feedback.json files for a service.
    Returns a stats dict — never raises.
    """
    try:
        return _collect_inner(service, limit)
    except Exception as exc:
        logger.warning("[skill_stats:%s] stats collection failed: %s", service, exc, exc_info=True)
        return {"service": service, "error": str(exc), "runs_analyzed": 0}


def _collect_inner(service: str, limit: int) -> dict:
    feedbacks = _load_feedback_files(service, limit)
    n = len(feedbacks)

    if n == 0:
        return {
            "service": service,
            "runs_analyzed": 0,
            "overlay": _overlay_summary(service),
            "review_suggestions_pending": _review_pending(service),
        }

    # ── compile metrics ───────────────────────────────────────────────────────
    compile_oks = [bool(f.get("compile_ok")) for f in feedbacks]
    success_rate_all  = round(sum(compile_oks) / n, 3)
    trend_window = feedbacks[:_TREND_WINDOW]
    trend_oks = [bool(f.get("compile_ok")) for f in trend_window]
    success_rate_recent = round(sum(trend_oks) / len(trend_oks), 3) if trend_oks else 0.0

    # ── stub metrics ──────────────────────────────────────────────────────────
    stub_counts   = [int(f.get("stub_count", 0)) for f in feedbacks]
    impl_counts   = [int(f.get("implemented_count", 0)) for f in feedbacks]
    total_methods = [s + i for s, i in zip(stub_counts, impl_counts)]

    def _rate(stubs, totals):
        pairs = [(s, t) for s, t in zip(stubs, totals) if t > 0]
        if not pairs:
            return 0.0
        return round(sum(s / t for s, t in pairs) / len(pairs), 3)

    stub_rate_all    = _rate(stub_counts, total_methods)
    trend_stubs      = stub_counts[:_TREND_WINDOW]
    trend_totals     = total_methods[:_TREND_WINDOW]
    stub_rate_recent = _rate(trend_stubs, trend_totals)

    # ── symbol frequency ──────────────────────────────────────────────────────
    symbol_counter: Counter = Counter()
    for f in feedbacks:
        for sym in (f.get("missing_symbols") or []):
            symbol_counter[sym] += 1

    # ── forbidden token frequency ─────────────────────────────────────────────
    forbidden_counter: Counter = Counter()
    for f in feedbacks:
        if f.get("forbidden_hits", 0) > 0:
            for sm in (f.get("stub_methods") or []):
                if sm.get("failure_category") == "forbidden":
                    forbidden_counter[sm.get("method_name", "?")] += 1

    # ── timestamps ───────────────────────────────────────────────────────────
    timestamps = [f.get("generated_at") for f in feedbacks if f.get("generated_at")]
    first_run_at = timestamps[-1] if timestamps else None
    last_run_at  = timestamps[0]  if timestamps else None

    return {
        "service": service,
        "runs_analyzed": n,
        "compile_success_rate_all": success_rate_all,
        f"compile_success_rate_last{_TREND_WINDOW}": success_rate_recent,
        "stub_rate_all": stub_rate_all,
        f"stub_rate_last{_TREND_WINDOW}": stub_rate_recent,
        "top_missing_symbols": [
            {"symbol": s, "count": c}
            for s, c in symbol_counter.most_common(10)
        ],
        "top_forbidden_methods": [
            {"method": m, "count": c}
            for m, c in forbidden_counter.most_common(5)
        ],
        "overlay": _overlay_summary(service),
        "review_suggestions_pending": _review_pending(service),
        "first_run_at": first_run_at,
        "last_run_at":  last_run_at,
    }


def collect_all_services_stats(limit: int = _DEFAULT_LIMIT) -> List[dict]:
    """Return a summary row per service that has any skill_feedback.json on record."""
    runs_dir = _runs_dir()
    if not runs_dir.exists():
        return []

    seen_services: set = set()
    for run_dir in runs_dir.iterdir():
        fb = run_dir / "skill_feedback.json"
        if not fb.exists():
            continue
        try:
            svc = json.loads(fb.read_text(encoding="utf-8")).get("service")
            if svc:
                seen_services.add(svc)
        except Exception:
            continue

    # Also include services that have overlays/review files even without feedback
    skills_root = _skills_root()
    if skills_root.exists():
        for d in skills_root.iterdir():
            if d.is_dir() and not d.name.startswith("_"):
                learned = d / "learned"
                if learned.exists():
                    seen_services.add(d.name)

    rows = []
    for svc in sorted(seen_services):
        stats = collect_service_stats(svc, limit)
        rows.append({
            "service": svc,
            "runs": stats.get("runs_analyzed", 0),
            "compile_ok_recent": stats.get(f"compile_success_rate_last{_TREND_WINDOW}", "-"),
            "stub_rate_recent": stats.get(f"stub_rate_last{_TREND_WINDOW}", "-"),
            "overlay_entries": stats.get("overlay", {}).get("total", 0),
            "ready_to_promote": stats.get("overlay", {}).get("ready_to_promote", 0),
            "review_pending": stats.get("review_suggestions_pending", 0),
        })
    return rows
