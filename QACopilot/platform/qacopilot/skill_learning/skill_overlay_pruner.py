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

    # One-time migration: backfill chunk_ids for legacy entries that pre-date this field
    backfilled = _backfill_chunk_ids(entries, service)

    kept: List[dict] = []
    pruned: List[str] = []
    pruned_chunk_ids: List[str] = []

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
            pruned_chunk_ids.extend(entry.get("chunk_ids") or [])
            logger.info(
                "[overlay_pruner:%s] pruning stale entry %s (conf=%.2f occ=%d uses=%d)",
                service, entry_path, conf, occ, uses,
            )
        else:
            kept.append(entry)

    if pruned or backfilled:
        import os
        data["learned_additions"] = kept
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            yaml.dump(data, default_flow_style=False, allow_unicode=True),
            encoding="utf-8",
        )
        os.replace(tmp, path)

    if pruned_chunk_ids:
        _delete_chunks_from_es(service, pruned_chunk_ids)

    return len(pruned), pruned


def _backfill_chunk_ids(entries: List[dict], service: str) -> bool:
    """Backfill chunk_ids for legacy overlay entries that pre-date chunk_id storage.

    Mutates entries in-place. Returns True if any entry was updated (triggers save).
    Runs once per entry — subsequent runs skip entries that already have chunk_ids.
    Non-raising.
    """
    try:
        from ..retrieval.chunk_builder import chunk_java_file
        from ..core.config import get_pgp_automation_root

        pgp_java_src = get_pgp_automation_root() / "src" / "main" / "java"
        updated = False
        for entry in entries:
            if entry.get("chunk_ids"):
                continue
            rel = entry.get("path", "")
            if not rel:
                continue
            file_path = pgp_java_src / rel
            if not file_path.exists():
                continue
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
                chunks = chunk_java_file(text, file_path=str(file_path),
                                        service=service, api_tier="full")
                ids = [c.chunk_id for c in chunks]
                if ids:
                    entry["chunk_ids"] = ids
                    updated = True
                    logger.debug("[overlay_pruner:%s] backfilled %d chunk_ids for %s",
                                 service, len(ids), rel)
            except Exception:
                continue
        return updated
    except Exception as exc:
        logger.debug("[overlay_pruner] chunk_ids backfill failed (non-fatal): %s", exc)
        return False


def _delete_chunks_from_es(service: str, chunk_ids: List[str]) -> None:
    """Delete pruned overlay chunks from ES java_api_chunks index.

    Uses stored chunk_ids — no Java file parsing needed.
    Non-canonical chunks only (canonical=False was set at index time).
    Non-raising.
    """
    if not chunk_ids:
        return
    try:
        from ..retrieval import es_client
        from ..retrieval.schemas import JAVA_API_CHUNKS_INDEX

        if not es_client.is_available():
            logger.warning(
                "[overlay_pruner:%s] ES unavailable — %d pruned chunks not removed from ES. "
                "Run `skill index %s` to sync.", service, len(chunk_ids), service,
            )
            return

        deleted = 0
        for cid in chunk_ids:
            if es_client.delete_doc(JAVA_API_CHUNKS_INDEX, cid):
                deleted += 1
        if deleted:
            logger.info("[overlay_pruner:%s] ES: deleted %d/%d pruned chunks",
                        service, deleted, len(chunk_ids))
    except Exception as exc:
        logger.debug("[overlay_pruner] ES cleanup failed (non-fatal): %s", exc)
