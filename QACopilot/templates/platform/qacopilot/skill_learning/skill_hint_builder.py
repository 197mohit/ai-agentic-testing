"""
P5 — Dynamic learned-hints block for impl prompt injection.

Reads active overlay entries and recent skill_feedback.json files for a service,
then produces a compact "RECENTLY LEARNED" markdown block injected into the
TestImplAgent prompt alongside the cookbook.

The LLM receives live feedback on:
  - Which classes are confirmed real (overlay entries with confidence ≥ 0.60)
  - Which symbols recurred as compile-missing (high-risk, warn the LLM)
  - Which forbidden patterns were recently violated (extra deterrent)

Returns empty string when there is nothing material to say — no prompt bloat
for services with no learning history yet.

Never raises.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path
from typing import List, Optional

import yaml

logger = logging.getLogger(__name__)

_MIN_CONFIDENCE_TO_HINT  = 0.60   # same threshold as overlay loader
_MAX_CONFIRMED_HINTS     = 8      # cap confirmed class hints
_MAX_SYMBOL_HINTS        = 5      # cap recurring-symbol warnings
_MAX_FORBIDDEN_HINTS     = 3      # cap forbidden token warnings
_RECENT_FEEDBACK_RUNS    = 10     # how many feedback files to scan


def _platform_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[2]


def _runs_dir() -> Path:
    return _platform_root().parent / "outputs" / "runs"


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


# ── data loading ──────────────────────────────────────────────────────────────

def _load_active_overlay(service: str) -> List[dict]:
    path = _skills_root() / service / "learned" / "minimal-api-overrides.yaml"
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        return [
            e for e in (data.get("learned_additions") or [])
            if e.get("confidence", 0) >= _MIN_CONFIDENCE_TO_HINT
        ]
    except Exception as exc:
        logger.debug("[hint_builder:%s] overlay load failed: %s", service, exc)
        return []


def _load_recent_feedback(service: str) -> List[dict]:
    runs_dir = _runs_dir()
    if not runs_dir.exists():
        return []
    candidates: List[tuple] = []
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

    candidates.sort(key=lambda t: t[0], reverse=True)
    results: List[dict] = []
    for _, fb_path in candidates[:_RECENT_FEEDBACK_RUNS * 3]:
        try:
            data = json.loads(fb_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("service") != service:
            continue
        results.append(data)
        if len(results) >= _RECENT_FEEDBACK_RUNS:
            break
    return results


# ── hint assembly ─────────────────────────────────────────────────────────────

def build_learned_hints(service: str) -> str:
    """
    Build a compact RECENTLY LEARNED markdown block.
    Returns empty string when there is nothing material to say.
    Never raises.
    """
    try:
        return _build_inner(service)
    except Exception as exc:
        logger.debug("[hint_builder:%s] hint build failed (non-fatal): %s", service, exc)
        return ""


def _build_inner(service: str) -> str:
    overlay_entries = _load_active_overlay(service)
    feedbacks = _load_recent_feedback(service)

    parts: List[str] = []
    n_feedback = len(feedbacks)

    # ── 1. Confirmed API classes from overlay ─────────────────────────────────
    if overlay_entries:
        # Sort by confidence desc, then successful_uses desc
        sorted_entries = sorted(
            overlay_entries,
            key=lambda e: (e.get("confidence", 0), e.get("successful_uses", 0)),
            reverse=True,
        )[:_MAX_CONFIRMED_HINTS]

        lines = []
        for e in sorted_entries:
            p = e.get("path", "")
            stem = Path(p).stem
            conf = e.get("confidence", 0)
            uses = e.get("successful_uses", 0)
            qualifier = "confirmed" if uses >= 2 else "newly learned"
            lines.append(f"- `{stem}` ({qualifier}, conf={conf:.2f}) — path: `{p}`")

        parts.append(
            "**Confirmed API classes (add correct imports — these paths are verified):**\n"
            + "\n".join(lines)
        )

    # ── 2. Recurring missing symbols from feedback ────────────────────────────
    if feedbacks:
        symbol_counter: Counter = Counter()
        for f in feedbacks:
            for sym in (f.get("missing_symbols") or []):
                symbol_counter[sym] += 1

        # Only warn about symbols that appear in 2+ runs (single-run noise excluded)
        recurring = [(s, c) for s, c in symbol_counter.most_common(_MAX_SYMBOL_HINTS * 2) if c >= 2]
        if recurring:
            lines = [
                f"- `{s}` — failed to resolve in {c} run(s); confirm class exists and import is correct"
                for s, c in recurring[:_MAX_SYMBOL_HINTS]
            ]
            parts.append(
                f"**Symbols that recurred as compile-missing in last {n_feedback} run(s) "
                f"(HIGH RISK — do not use unless you are certain they exist):**\n"
                + "\n".join(lines)
            )

    # ── 3. Recent forbidden token violations ─────────────────────────────────
    if feedbacks:
        forbidden_methods: Counter = Counter()
        for f in feedbacks:
            if f.get("forbidden_hits", 0) > 0:
                for sm in (f.get("stub_methods") or []):
                    if sm.get("failure_category") == "forbidden":
                        forbidden_methods[sm.get("method_name", "?")] += 1

        if forbidden_methods:
            lines = [
                f"- Method `{m}` used a forbidden token ×{c} — this caused stubbing; avoid repeating"
                for m, c in forbidden_methods.most_common(_MAX_FORBIDDEN_HINTS)
            ]
            parts.append(
                "**Recent forbidden token violations (these patterns blocked PR creation):**\n"
                + "\n".join(lines)
            )

    if not parts:
        return ""

    header = f"## RECENTLY LEARNED — Dynamic feedback from last {n_feedback} scaffold run(s)\n"
    return header + "\n\n".join(parts)
