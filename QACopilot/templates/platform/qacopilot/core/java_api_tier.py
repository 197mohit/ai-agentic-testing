"""Tiered Java API index resolution for token-efficient impl prompts."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Literal, Optional, Set

ApiTier = Literal["minimal", "full", "repair"]

_SECTIONS = (
    "api_classes",
    "dto_classes",
    "helper_classes",
    "shared_classes",
    "autumn_classes",
)

# Auto-thin fallback when ``minimal:`` block is absent in java-api-index.yaml
_AUTO_MINIMAL_API_MAX = 6
_AUTO_MINIMAL_DTO_MAX = 3
_AUTO_MINIMAL_HELPER_MAX = 2


def _section_lists(index_data: dict, section: str) -> List[str]:
    val = index_data.get(section)
    return list(val) if val else []


def _all_index_paths(index_data: dict) -> List[str]:
    paths: List[str] = []
    for section in _SECTIONS:
        paths.extend(_section_lists(index_data, section))
    return paths


def _minimal_from_yaml(index_data: dict) -> Optional[Dict[str, List[str]]]:
    block = index_data.get("minimal")
    if not isinstance(block, dict) or not block:
        return None
    return {s: list(block.get(s) or []) for s in _SECTIONS}


def _auto_minimal_index(index_data: dict) -> Dict[str, List[str]]:
    """Shared + capped service sections; skip autumn (covered by cheat sheet / examples)."""
    return {
        "api_classes": _section_lists(index_data, "api_classes")[:_AUTO_MINIMAL_API_MAX],
        "dto_classes": _section_lists(index_data, "dto_classes")[:_AUTO_MINIMAL_DTO_MAX],
        "helper_classes": _section_lists(index_data, "helper_classes")[:_AUTO_MINIMAL_HELPER_MAX],
        "shared_classes": _section_lists(index_data, "shared_classes"),
        "autumn_classes": [],
    }


def _paths_from_index_map(index_map: Dict[str, List[str]]) -> List[str]:
    seen: Set[str] = set()
    ordered: List[str] = []
    for section in _SECTIONS:
        for rel in index_map.get(section, []):
            if rel and rel not in seen:
                seen.add(rel)
                ordered.append(rel)
    return ordered


def _stems_from_corpus(corpus: str) -> Set[str]:
    if not corpus:
        return set()
    stems: Set[str] = set()
    for m in re.finditer(r"([A-Z][A-Za-z0-9_]{2,})", corpus):
        stems.add(m.group(1))
    for m in re.finditer(r"([\w/\\.-]+\.java)", corpus):
        stems.add(Path(m.group(1)).stem)
    return stems


def _extra_paths_from_corpus(corpus: str, all_paths: List[str]) -> List[str]:
    if not corpus.strip():
        return []
    stems = _stems_from_corpus(corpus)
    extras: List[str] = []
    for rel in all_paths:
        stem = Path(rel).stem
        if stem in stems or stem in corpus:
            extras.append(rel)
    return extras


def resolve_java_api_paths(
    index_data: dict,
    tier: ApiTier = "full",
    *,
    compile_error: str = "",
    diff_text: str = "",
    changed_files: Optional[List[str]] = None,
) -> List[str]:
    """
    Resolve ordered Java source paths for the requested tier.

    - **minimal**: ``minimal:`` block in YAML, else auto-thin index
    - **full**: all sections from top-level index keys
    - **repair**: minimal base + any full-index files referenced in compile output or diff
    """
    full_map = {s: _section_lists(index_data, s) for s in _SECTIONS}
    all_paths = _all_index_paths(index_data)

    if tier == "full":
        return _paths_from_index_map(full_map)

    minimal_map = _minimal_from_yaml(index_data) or _auto_minimal_index(index_data)
    base_paths = _paths_from_index_map(minimal_map)

    if tier == "minimal":
        return base_paths

    # repair: union minimal + error/diff-linked files from full index
    corpus_parts = [compile_error or "", diff_text or ""]
    if changed_files:
        corpus_parts.append("\n".join(changed_files))
    corpus = "\n".join(corpus_parts)
    extras = _extra_paths_from_corpus(corpus, all_paths)

    seen = set(base_paths)
    merged = list(base_paths)
    for rel in extras:
        if rel not in seen:
            seen.add(rel)
            merged.append(rel)
    return merged


def max_lines_for_tier(tier: ApiTier) -> int:
    if tier == "full":
        return 300
    return 150
