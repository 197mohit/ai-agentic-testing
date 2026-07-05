"""
P1 — Runtime overlay merge.

Loads learned minimal-api-overrides.yaml and merges it into the canonical
java-api-index data BEFORE resolve_java_api_paths() is called.

Canonical ALWAYS wins — learned entries are appended only if not already present.

Usage (called by ServiceSkill.load_java_api_sources):
    merged = merge_learned_into_index(index_data, service, tier)
    paths = resolve_java_api_paths(merged, tier, ...)
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

_OVERLAY_FILE_NAME = "minimal-api-overrides.yaml"
_MIN_CONFIDENCE_TO_LOAD = 0.60


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


def _load_overlay_entries(service: str) -> List[dict]:
    """Return learned_additions list from overlay file. Empty list on any error."""
    path = _skills_root() / service / "learned" / _OVERLAY_FILE_NAME
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        entries = data.get("learned_additions") or []
        # Filter by confidence threshold
        active = [e for e in entries if e.get("confidence", 0) >= _MIN_CONFIDENCE_TO_LOAD]
        if len(active) < len(entries):
            logger.debug(
                "[overlay_loader:%s] %d/%d entries active (confidence >= %.2f)",
                service, len(active), len(entries), _MIN_CONFIDENCE_TO_LOAD,
            )
        return active
    except Exception as exc:
        logger.warning("[overlay_loader:%s] failed to load overlay: %s", service, exc)
        return []


def get_active_overlay_paths(service: str, tier: str = "minimal") -> List[str]:
    """Return overlay entry paths that would be loaded for this service+tier.

    Used by scaffold_agent to tell P3 which entries were actually active during
    a run, so only those entries get credited on compile success.
    Returns empty list for full tier (full index already contains everything).
    """
    if tier == "full":
        return []
    entries = _load_overlay_entries(service)
    return [e.get("path", "").replace("\\", "/") for e in entries if e.get("path")]


def merge_learned_into_index(
    index_data: dict,
    service: str,
    tier: str = "minimal",
) -> dict:
    """
    Return a copy of index_data with learned overlay entries appended.

    Only applies to tier='minimal' and tier='repair' (overlay entries are
    minimal-tier additions; full tier already contains everything).
    Canonical entries are never removed or overwritten.
    """
    if tier == "full":
        return index_data

    entries = _load_overlay_entries(service)
    if not entries:
        return index_data

    import copy
    merged = copy.deepcopy(index_data)

    # Collect all existing paths across all sections (canonical + minimal block)
    existing: set = set()
    for section in ("api_classes", "dto_classes", "helper_classes", "shared_classes", "autumn_classes"):
        for p in (merged.get(section) or []):
            existing.add(str(p).replace("\\", "/"))
    minimal_block = merged.get("minimal") or {}
    for sec_list in minimal_block.values():
        if isinstance(sec_list, list):
            for p in sec_list:
                existing.add(str(p).replace("\\", "/"))

    added_count = 0
    for entry in entries:
        rel = entry.get("path", "").replace("\\", "/")
        if not rel or rel in existing:
            continue
        section = entry.get("section", "api_classes")

        # Append to full section list (so repair tier can also pick it up)
        if section not in merged:
            merged[section] = []
        if not isinstance(merged[section], list):
            merged[section] = list(merged[section])
        merged[section].append(rel)

        # Also append to minimal block so minimal tier sees it
        if "minimal" not in merged or not isinstance(merged.get("minimal"), dict):
            merged["minimal"] = {}
        if section not in merged["minimal"]:
            merged["minimal"][section] = []
        if not isinstance(merged["minimal"][section], list):
            merged["minimal"][section] = list(merged["minimal"][section])
        merged["minimal"][section].append(rel)

        existing.add(rel)
        added_count += 1
        logger.debug(
            "[overlay_loader:%s] merged learned entry %s (section=%s confidence=%.2f)",
            service, rel, section, entry.get("confidence", 0),
        )

    if added_count:
        logger.info("[overlay_loader:%s] merged %d learned entries into index (tier=%s)", service, added_count, tier)

    return merged
