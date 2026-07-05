"""Assemble provider YAML packs + per-directory _base.yaml overlays."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from ..core.config import get_platform_root

logger = logging.getLogger(__name__)

providers_root = get_platform_root() / "skills" / "providers"

_spec_cache: Dict[str, Dict[str, Any]] | None = None


def _all_specs_by_id() -> Dict[str, Dict[str, Any]]:
    global _spec_cache
    if _spec_cache is not None:
        return _spec_cache
    idx: Dict[str, Dict[str, Any]] = {}
    if not providers_root.is_dir():
        _spec_cache = idx
        return idx
    for path in providers_root.rglob("*.yaml"):
        if path.name.startswith("_"):
            continue  # base overlays are loaded per-directory, not indexed by id
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        except Exception as exc:
            logger.warning("skill_loader: skip %s (%s)", path, exc)
            continue
        pid = data.get("id")
        if not pid:
            continue
        data["_path"] = path
        idx[str(pid)] = data
    _spec_cache = idx
    return idx


def load_provider_spec_by_id(provider_id: str) -> Optional[Dict[str, Any]]:
    return _all_specs_by_id().get(provider_id)


def _base_overlay_path(provider_path: Path) -> Path | None:
    base = provider_path.parent / "_base.yaml"
    return base if base.exists() else None


def assemble_provider_context(provider_ids: List[str]) -> str:
    """
    Concatenate prompt_body sections for each id, plus sibling _base.yaml once per directory.

    Order: providers sorted by descending priority (from YAML), then alphabetically by id;
    each provider preceded by its directory's _base overlay if present (once per dir).
    """
    if not provider_ids:
        return ""

    by_id = _all_specs_by_id()
    enriched: List[tuple[int, str, Dict[str, Any]]] = []
    for pid in provider_ids:
        spec = by_id.get(pid)
        if not spec:
            logger.debug("unknown provider id %r — skipped", pid)
            continue
        enriched.append((int(spec.get("priority") or 0), pid, spec))
    enriched.sort(key=lambda t: (-t[0], t[1]))

    parts: List[str] = []
    bases_emitted: set[str] = set()

    for _, pid, spec in enriched:
        path: Path = spec["_path"]
        parent_key = str(path.parent.resolve())
        base_path = _base_overlay_path(path)
        if base_path and parent_key not in bases_emitted:
            try:
                base_data = yaml.safe_load(base_path.read_text(encoding="utf-8", errors="ignore")) or {}
                body = (base_data.get("prompt_body") or "").strip()
                if body:
                    parts.append(body)
            except Exception as exc:
                logger.warning("failed to read base overlay %s: %s", base_path, exc)
            bases_emitted.add(parent_key)

        body = (spec.get("prompt_body") or "").strip()
        if body:
            parts.append(body)

    if not parts:
        return ""
    return "\n\n---\n\n".join(parts)


def invalidate_provider_cache() -> None:
    """Tests / skill CLI may mutate YAML on disk."""
    global _spec_cache
    _spec_cache = None
