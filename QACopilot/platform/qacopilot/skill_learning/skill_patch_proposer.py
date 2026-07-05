"""
P1 — Safe learned overlay proposer.

Reads skill_feedback.json, resolves missing symbols to exact Java source paths,
and writes learned additions to:
  skills/services/<service>/learned/minimal-api-overrides.yaml

GOVERNANCE:
  - NEVER writes to canonical skill files
  - Max 3 new additions per run (safety limiter)
  - Only exact single-match resolution (ambiguous → skipped with log)
  - No LLM calls — purely deterministic file-system scan
  - Idempotent — re-running with same symbols updates occurrence_count only
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

_MAX_ADDITIONS_PER_RUN = 3
# Minimum confidence for first occurrence
_INITIAL_CONFIDENCE = 0.75
_CONFIDENCE_INCREMENT = 0.05
_MAX_CONFIDENCE = 0.95

_LEARNED_DIR_NAME = "learned"
_OVERLAY_FILE_NAME = "minimal-api-overrides.yaml"


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    # platform/qacopilot/skill_learning/ → QACopilot/
    return here.parents[3] / "skills" / "services"


def _learned_overlay_path(service: str) -> Path:
    return _skills_root() / service / _LEARNED_DIR_NAME / _OVERLAY_FILE_NAME


def _resolve_symbol_to_path(symbol: str, pgp_java_src: Path) -> Optional[str]:
    """
    Scan pgp_automation src/main/java for a Java file matching <Symbol>.java.

    Returns relative path (from src/main/java) if exactly one match, else None.
    Ambiguous (multiple matches) and not-found both return None with a log.
    """
    # Strip package prefix if passed (e.g. "com.paytm.foo" → search for "foo.java" won't work;
    # those are package-not-found errors, not class-not-found — skip them)
    if "." in symbol:
        logger.debug("[skill_patch] skipping package symbol: %s", symbol)
        return None

    matches = list(pgp_java_src.rglob(f"{symbol}.java"))
    if not matches:
        logger.debug("[skill_patch] symbol not found on disk: %s", symbol)
        return None
    if len(matches) > 1:
        logger.info(
            "[skill_patch] ambiguous symbol %s — %d matches, skipping (requires manual resolution): %s",
            symbol,
            len(matches),
            [str(m.relative_to(pgp_java_src)) for m in matches],
        )
        return None
    rel = str(matches[0].relative_to(pgp_java_src))
    return rel.replace("\\", "/")


def _load_overlay(path: Path) -> dict:
    if not path.exists():
        return {"schema_version": "1", "learned_additions": []}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        if "learned_additions" not in data:
            data["learned_additions"] = []
        return data
    except Exception as exc:
        logger.warning("[skill_patch] failed to read overlay %s: %s — starting fresh", path, exc)
        return {"schema_version": "1", "learned_additions": []}


def _save_overlay(path: Path, data: dict) -> None:
    """Atomically write overlay YAML using write-to-tmp + os.replace pattern.

    Concurrent writers on the same file cannot produce a partially-written read
    because os.replace is atomic on POSIX. The last writer wins on concurrent
    writes, which is acceptable — the overlay is an append-only accumulation.
    """
    import os
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        yaml.dump(data, default_flow_style=False, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _is_in_canonical(rel_path: str, service: str) -> bool:
    """Return True if rel_path is already in the canonical java-api-index.yaml."""
    try:
        from ..core.service_skill import get_skill, skill_exists
        if not skill_exists(service):
            return False
        index = get_skill(service).java_api_index_raw()
        for section in ("api_classes", "dto_classes", "helper_classes", "shared_classes", "autumn_classes"):
            for existing in (index.get(section) or []):
                if existing.replace("\\", "/") == rel_path:
                    return True
            # Also check minimal block
            minimal = index.get("minimal") or {}
            for sec_list in minimal.values():
                if isinstance(sec_list, list):
                    for existing in sec_list:
                        if str(existing).replace("\\", "/") == rel_path:
                            return True
    except Exception as exc:
        logger.debug("[skill_patch] canonical check failed: %s", exc)
    return False


def propose_and_save(
    feedback_path: Path,
    service: str,
    pgp_java_src: Optional[Path] = None,
    dry_run: bool = False,
) -> List[str]:
    """
    Read skill_feedback.json, resolve missing symbols, write learned overlay.

    Returns list of relative paths added (empty if nothing new).
    dry_run=True logs proposals without writing.
    """
    if not feedback_path.exists():
        logger.debug("[skill_patch] no skill_feedback.json at %s", feedback_path)
        return []

    try:
        import json
        bundle = json.loads(feedback_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("[skill_patch] failed to read feedback bundle: %s", exc)
        return []

    missing_symbols: List[str] = bundle.get("missing_symbols") or []
    if not missing_symbols:
        return []

    if pgp_java_src is None:
        try:
            from ..core.config import get_pgp_automation_java_main_root
            root = get_pgp_automation_java_main_root(service)
            pgp_java_src = root
        except Exception as exc:
            logger.warning("[skill_patch] cannot resolve pgp_java_src: %s", exc)
            return []

    if not pgp_java_src.exists():
        logger.warning("[skill_patch] pgp_java_src not found: %s", pgp_java_src)
        return []

    ticket_id = bundle.get("ticket_id", "unknown")
    run_id = bundle.get("run_id", "unknown")
    now_iso = datetime.now(timezone.utc).isoformat()

    overlay_path = _learned_overlay_path(service)
    overlay = _load_overlay(overlay_path)
    existing_paths = {e["path"] for e in overlay["learned_additions"]}

    added: List[str] = []
    additions_this_run = 0

    for symbol in missing_symbols:
        if additions_this_run >= _MAX_ADDITIONS_PER_RUN:
            logger.info(
                "[skill_patch] hit max_additions_per_run=%d — stopping (remaining symbols: %s)",
                _MAX_ADDITIONS_PER_RUN,
                missing_symbols[missing_symbols.index(symbol):],
            )
            break

        rel = _resolve_symbol_to_path(symbol, pgp_java_src)
        if not rel:
            continue

        if _is_in_canonical(rel, service):
            logger.debug("[skill_patch] %s already in canonical index — skipping", rel)
            continue

        if rel in existing_paths:
            # Update occurrence_count + confidence
            for entry in overlay["learned_additions"]:
                if entry["path"] == rel:
                    entry["occurrence_count"] = entry.get("occurrence_count", 1) + 1
                    entry["last_seen_ticket"] = ticket_id
                    entry["last_seen_run_id"] = run_id
                    entry["confidence"] = min(
                        _MAX_CONFIDENCE,
                        entry.get("confidence", _INITIAL_CONFIDENCE) + _CONFIDENCE_INCREMENT,
                    )
                    logger.info(
                        "[skill_patch] updated overlay entry %s confidence=%.2f occurrences=%d",
                        rel,
                        entry["confidence"],
                        entry["occurrence_count"],
                    )
            added.append(rel)
            additions_this_run += 1
            continue

        if not dry_run:
            chunk_ids = _compute_chunk_ids(rel, service, pgp_java_src)
            overlay["learned_additions"].append({
                "path": rel,
                "symbol": symbol,
                "section": _infer_section(rel),
                "learned_from_ticket": ticket_id,
                "learned_from_run_id": run_id,
                "last_seen_ticket": ticket_id,
                "last_seen_run_id": run_id,
                "first_seen": now_iso,
                "confidence": _INITIAL_CONFIDENCE,
                "occurrence_count": 1,
                "successful_uses": 0,
                "failed_uses": 0,
                "chunk_ids": chunk_ids,
            })
            existing_paths.add(rel)
            added.append(rel)
            additions_this_run += 1
            logger.info("[skill_patch] NEW overlay entry: %s (symbol=%s)", rel, symbol)
        else:
            logger.info("[skill_patch] DRY RUN — would add: %s (symbol=%s)", rel, symbol)
            added.append(rel)
            additions_this_run += 1

    if added and not dry_run:
        _save_overlay(overlay_path, overlay)
        logger.info("[skill_patch] overlay written: %s (%d entries)", overlay_path, len(overlay["learned_additions"]))
        # Phase 4: async-index newly added Java API files into ES as non-canonical java_api chunks
        try:
            from ..retrieval.learned_indexer import index_overlay_additions_async
            index_overlay_additions_async(service=service, rel_paths=added)
        except Exception:
            pass

    return added


def _compute_chunk_ids(rel: str, service: str, pgp_java_src: Path) -> List[str]:
    """Return ES chunk_ids for all methods in rel_path's Java file.

    chunk_id is deterministic: sha256(service|file_path|method_name)[:20].
    Computed at write-time so pruner/promoter can update ES without re-parsing.
    Returns [] on any error (non-raising).
    """
    try:
        from ..retrieval.chunk_builder import chunk_java_file
        file_path = pgp_java_src / rel
        if not file_path.exists():
            return []
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        chunks = chunk_java_file(text, file_path=str(file_path), service=service, api_tier="full")
        return [c.chunk_id for c in chunks]
    except Exception as exc:
        logger.debug("[skill_patch] chunk_id computation failed for %s: %s", rel, exc)
        return []


def _infer_section(rel_path: str) -> str:
    """Heuristic: classify path into api_classes / dto_classes / helper_classes."""
    lower = rel_path.lower()
    if "/api/" in lower:
        return "api_classes"
    if "/dto/" in lower or lower.endswith("dto.java") or lower.endswith("request.java") or lower.endswith("response.java"):
        return "dto_classes"
    if "/apphelpers/" in lower or "helper" in lower:
        return "helper_classes"
    return "api_classes"
