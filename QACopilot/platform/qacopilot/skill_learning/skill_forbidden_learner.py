"""
P8 — Forbidden token candidate tracker.

Scans skill_feedback.json run history for a service and tracks which
test method + class patterns repeatedly trigger forbidden-token violations
(failure_category == "forbidden").

When a (method_name, class_name) pattern appears in ≥ _RECURRENCE_THRESHOLD
runs, it is written to learned/forbidden-tokens-candidates.yaml.

These candidates surface in `skill review <service>` and tell the human:
  "This method type keeps hitting a forbidden token — identify the token in
   generated code and add it to forbidden-tokens.yaml."

Never auto-modifies forbidden-tokens.yaml. Non-raising.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

logger = logging.getLogger(__name__)

_RECURRENCE_THRESHOLD = 3      # runs with forbidden violation before becoming a candidate
_CANDIDATES_FILE      = "forbidden-tokens-candidates.yaml"
_SCAN_LIMIT           = 30     # max feedback files to scan


def _platform_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[2]


def _runs_dir() -> Path:
    return _platform_root().parent / "outputs" / "runs"


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


def _candidates_path(service: str) -> Path:
    return _skills_root() / service / "learned" / _CANDIDATES_FILE


def _load_candidates(service: str) -> dict:
    path = _candidates_path(service)
    if not path.exists():
        return {"candidates": []}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {"candidates": []}
    except Exception as exc:
        logger.warning("[forbidden_learner:%s] failed to load candidates: %s", service, exc)
        return {"candidates": []}


def _save_candidates(service: str, data: dict) -> None:
    path = _candidates_path(service)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(data, default_flow_style=False, allow_unicode=True), encoding="utf-8")


def _load_recent_feedback(service: str) -> List[dict]:
    runs_dir = _runs_dir()
    if not runs_dir.exists():
        return []
    candidates: List[Tuple[float, Path]] = []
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
    for _, fb_path in candidates[:_SCAN_LIMIT * 3]:
        try:
            data = json.loads(fb_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("service") != service:
            continue
        results.append(data)
        if len(results) >= _SCAN_LIMIT:
            break
    return results


def update_forbidden_candidates(service: str) -> int:
    """
    Scan run history and update forbidden-tokens-candidates.yaml.
    Returns count of new candidates written. Never raises.
    """
    try:
        return _update_inner(service)
    except Exception as exc:
        logger.warning("[forbidden_learner:%s] update failed (non-fatal): %s", service, exc, exc_info=True)
        return 0


def _update_inner(service: str) -> int:
    feedbacks = _load_recent_feedback(service)
    if not feedbacks:
        return 0

    # Count how many runs each (method_name, class_name) pair hit forbidden
    violation_runs: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for fb in feedbacks:
        run_id = fb.get("run_id", "?")
        for stub in (fb.get("stub_methods") or []):
            if stub.get("failure_category") == "forbidden":
                key = (stub.get("method_name", "?"), stub.get("class_name", "?"))
                violation_runs[key].append(run_id)

    if not violation_runs:
        return 0

    data = _load_candidates(service)
    existing = data.get("candidates") or []
    # Index by (method_name, class_name) for dedup
    existing_index = {(c["method_name"], c["class_name"]): i for i, c in enumerate(existing)}

    now = datetime.now(timezone.utc).isoformat()
    new_count = 0

    for (method_name, class_name), run_ids in violation_runs.items():
        count = len(set(run_ids))  # unique runs
        key = (method_name, class_name)

        if key in existing_index:
            # Update existing candidate
            idx = existing_index[key]
            existing[idx]["occurrence_count"] = count
            existing[idx]["last_seen"] = now
            existing[idx]["run_ids"] = sorted(set(run_ids))[-10:]  # keep last 10
        elif count >= _RECURRENCE_THRESHOLD:
            # New candidate crossed threshold
            existing.append({
                "method_name": method_name,
                "class_name": class_name,
                "occurrence_count": count,
                "first_seen": now,
                "last_seen": now,
                "run_ids": sorted(set(run_ids))[-10:],
                "suggestion": (
                    f"Method `{method_name}` in `{class_name}` triggered a forbidden-token violation "
                    f"in {count} scaffold run(s). Inspect generated code for this method to identify "
                    f"the specific forbidden token and add it to forbidden-tokens.yaml."
                ),
            })
            new_count += 1
            logger.info(
                "[forbidden_learner:%s] new forbidden candidate: %s.%s (×%d runs)",
                service, class_name, method_name, count,
            )

    data["candidates"] = existing
    if new_count or violation_runs:
        _save_candidates(service, data)

    # Phase 4: async-index newly promoted candidates into ES as non-canonical chunks
    if new_count:
        try:
            from ..retrieval.learned_indexer import index_forbidden_candidate_async
            for cand in (data.get("candidates") or []):
                if cand.get("occurrence_count", 0) >= _RECURRENCE_THRESHOLD:
                    index_forbidden_candidate_async(
                        service=service,
                        method_name=cand.get("method_name", ""),
                        class_name=cand.get("class_name", ""),
                        suggestion=cand.get("suggestion", ""),
                    )
        except Exception:
            pass

    return new_count


def load_candidates(service: str) -> List[dict]:
    """Return current forbidden-token candidates for a service."""
    return _load_candidates(service).get("candidates") or []


def dismiss_candidate(service: str, method_name: str, class_name: str) -> bool:
    """Remove a candidate entry (after human has acted on it). Returns True if found."""
    data = _load_candidates(service)
    before = len(data.get("candidates") or [])
    data["candidates"] = [
        c for c in (data.get("candidates") or [])
        if not (c["method_name"] == method_name and c["class_name"] == class_name)
    ]
    after = len(data["candidates"])
    if before != after:
        _save_candidates(service, data)
        return True
    return False
