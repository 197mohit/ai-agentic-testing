"""
P6 — Stale overlay entry pruner.

Removes overlay entries that have proven definitively unhelpful so the overlay
doesn't accumulate dead weight across many runs.

Pruning conditions (any one triggers removal):
  - confidence < _HARD_PRUNE_THRESHOLD (0.10) — entry has decayed to near-zero
  - occurrence_count >= _MAX_OCCURRENCES and successful_uses == 0
    (appeared many times but never helped compile succeed)

Only writes to skills/services/<service>/learned/minimal-api-overrides.yaml.
Never touches canonical files. Never raises.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Tuple

import yaml

logger = logging.getLogger(__name__)

_HARD_PRUNE_THRESHOLD = 0.10   # confidence below this → definitively stale
_MAX_OCCURRENCES_NO_USE = 6    # occ >= this AND uses == 0 → never helped
_OVERLAY_FILE_NAME = "minimal-api-overrides.yaml"


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


def _overlay_path(service: str) -> Path:
    return _skills_root() / service / "learned" / _OVERLAY_FILE_NAME


def prune_stale_entries(service: str) -> Tuple[int, List[str]]:
    """
    Remove definitively stale entries from the overlay.

    Returns (removed_count, list_of_pruned_paths). Never raises.
    """
    try:
        return _prune_inner(service)
    except Exception as exc:
        logger.warning("[overlay_pruner:%s] prune failed (non-fatal): %s", service, exc)
        return 0, []


def _prune_inner(service: str) -> Tuple[int, List[str]]:
    path = _overlay_path(service)
    if not path.exists():
        return 0, []

    data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    entries = data.get("learned_additions") or []
    if not entries:
        return 0, []

    kept: List[dict] = []
    pruned: List[str] = []

    for entry in entries:
        conf = float(entry.get("confidence", 0.75))
        uses = int(entry.get("successful_uses", 0))
        occ  = int(entry.get("occurrence_count", 1))
        entry_path = entry.get("path", "?")

        stale = (
            conf < _HARD_PRUNE_THRESHOLD
            or (occ >= _MAX_OCCURRENCES_NO_USE and uses == 0)
        )

        if stale:
            pruned.append(entry_path)
            logger.info(
                "[overlay_pruner:%s] pruning stale entry %s (conf=%.2f occ=%d uses=%d)",
                service, entry_path, conf, occ, uses,
            )
        else:
            kept.append(entry)

    if pruned:
        import os
        data["learned_additions"] = kept
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            yaml.dump(data, default_flow_style=False, allow_unicode=True),
            encoding="utf-8",
        )
        os.replace(tmp, path)

    return len(pruned), pruned
