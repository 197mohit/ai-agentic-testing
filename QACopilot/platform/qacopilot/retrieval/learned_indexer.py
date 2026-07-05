"""Phase 4: Learned indexer — routes skill_learning outputs into ES as non-canonical chunks.

When skill_learning modules (forbidden_learner, cookbook_patcher, patch_proposer)
produce new learning signals, this module indexes them into Elasticsearch so they
become retrievable alongside canonical chunks at lower priority.

Non-canonical chunks use compile_success_weight=0.3 (vs canonical ≥ 0.5) so
canonical chunks rank first, but learned patterns surface for highly relevant queries.

All public functions are async (daemon threads) — they never block the learning flow.
Silently swallows all exceptions.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from . import es_client, embedder as emb
from .chunk_builder import Chunk, JavaApiChunk, chunk_java_file
from .schemas import SKILL_CHUNKS_INDEX, JAVA_API_CHUNKS_INDEX

logger = logging.getLogger(__name__)

_LEARNED_COMPILE_WEIGHT = 0.30   # below canonical (0.50 default)
_LEARNED_API_WEIGHT     = 0.40   # slightly higher — API contracts are more objective


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _chunk_id(service: str, content: str) -> str:
    key = f"learned|{service}|{content[:200]}"
    return hashlib.md5(key.encode()).hexdigest()


# ── Forbidden candidate indexing ───────────────────────────────────────────────

def index_forbidden_candidate(
    service: str,
    method_name: str,
    class_name: str,
    suggestion: str,
) -> None:
    """Index a forbidden-token candidate as a non-canonical forbidden_pattern chunk.

    Candidates come from skill_forbidden_learner when a (method, class) pair
    triggers forbidden-token violations in ≥ 3 scaffold runs.
    """
    if not es_client.is_available():
        return

    content = suggestion or (
        f"Method `{method_name}` in class `{class_name}` repeatedly triggers "
        "forbidden-token violations. Do not use this method signature pattern."
    )
    title = f"Learned forbidden: {method_name} ({class_name})"
    cid = _chunk_id(service, f"forbidden|{method_name}|{class_name}")

    doc = {
        "chunk_id":               cid,
        "service":                service,
        "provider":               "",
        "source_file":            "learned/forbidden-tokens-candidates.yaml",
        "chunk_type":             "forbidden_pattern",
        "section_title":          title,
        "content":                content,
        "embedding":              emb.embed(f"{title}\n{content}"),
        "java_symbols":           [method_name, class_name],
        "compile_success_weight": _LEARNED_COMPILE_WEIGHT,
        "usage_count":            0,
        "canonical":              False,
        "negative":               True,
        "tags":                   ["learned", "forbidden"],
        "indexed_at":             _now(),
    }
    if es_client.index_doc(SKILL_CHUNKS_INDEX, cid, doc):
        logger.debug("[learned_indexer] indexed forbidden candidate: %s.%s", class_name, method_name)


def index_forbidden_candidate_async(
    service: str,
    method_name: str,
    class_name: str,
    suggestion: str,
) -> None:
    """Fire-and-forget version."""
    threading.Thread(
        target=index_forbidden_candidate,
        args=(service, method_name, class_name, suggestion),
        daemon=True,
        name="learned-forbidden-indexer",
    ).start()


# ── Cookbook patch chunk indexing ──────────────────────────────────────────────

_PATCH_SECTION_RE = re.compile(
    r"####\s*CHUNK_TYPE:\s*(\w+)\s*\n(.*?)(?=####\s*CHUNK_TYPE:|$)",
    re.DOTALL,
)

_VALID_CHUNK_TYPES = frozenset({
    "compile_safe_template", "forbidden_pattern", "assertion_pattern",
    "utility_pattern", "cookbook_pattern", "framework_usage",
})


def index_cookbook_patch(service: str, patch_text: str) -> int:
    """Parse and index patch sections from a cookbook_patch file.

    Returns count of chunks indexed.
    """
    if not es_client.is_available() or not patch_text.strip():
        return 0

    # Extract the ## Suggested Patch section
    suggested_start = patch_text.find("## Suggested Patch")
    if suggested_start >= 0:
        patch_body = patch_text[suggested_start + len("## Suggested Patch"):]
    else:
        patch_body = patch_text

    indexed = 0
    for match in _PATCH_SECTION_RE.finditer(patch_body):
        chunk_type = match.group(1).strip().lower()
        content = match.group(2).strip().rstrip("-").strip()
        if not content or len(content) < 20:
            continue
        if chunk_type not in _VALID_CHUNK_TYPES:
            chunk_type = "cookbook_pattern"

        title = f"Learned patch [{chunk_type}] for {service}"
        cid = _chunk_id(service, f"patch|{chunk_type}|{content[:150]}")

        doc = {
            "chunk_id":               cid,
            "service":                service,
            "provider":               "",
            "source_file":            "learned/review/cookbook_patch.md",
            "chunk_type":             chunk_type,
            "section_title":          title,
            "content":                content,
            "embedding":              emb.embed(f"{title}\n{content}"),
            "java_symbols":           [],
            "compile_success_weight": _LEARNED_COMPILE_WEIGHT,
            "usage_count":            0,
            "canonical":              False,
            "negative":               (chunk_type == "forbidden_pattern"),
            "tags":                   ["learned", "patch"],
            "indexed_at":             _now(),
        }
        if es_client.index_doc(SKILL_CHUNKS_INDEX, cid, doc):
            indexed += 1

    if indexed:
        logger.debug("[learned_indexer] indexed %d cookbook patch chunks for %s", indexed, service)
    return indexed


def index_cookbook_patch_async(service: str, patch_text: str) -> None:
    """Fire-and-forget version."""
    threading.Thread(
        target=index_cookbook_patch,
        args=(service, patch_text),
        daemon=True,
        name="learned-patch-indexer",
    ).start()


# ── Overlay Java API file indexing ─────────────────────────────────────────────

def index_overlay_additions(
    service: str,
    rel_paths: List[str],
    pgp_java_src: Optional[Path] = None,
) -> int:
    """Index Java API files from a learned overlay into java_api_chunks.

    rel_paths are relative to pgp_automation/src/main/java (e.g. com/paytm/api/Foo.java).
    Returns count of method-contract chunks indexed.
    """
    if not es_client.is_available() or not rel_paths:
        return 0

    if pgp_java_src is None:
        try:
            from ..core.config import get_pgp_automation_java_main_root
            pgp_java_src = get_pgp_automation_java_main_root(service)
        except Exception:
            return 0

    if not pgp_java_src.exists():
        return 0

    total = 0
    for rel in rel_paths:
        file_path = pgp_java_src / rel
        if not file_path.exists():
            continue
        try:
            text = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        chunks = chunk_java_file(text, file_path=str(file_path), service=service, api_tier="full")
        for c in chunks:
            # Embed
            query_text = f"{c.java_class} {c.method_name} {c.description}"
            c.embedding = emb.embed(query_text)
            # Override compile_success_weight for learned entries
            doc = c.to_doc()
            doc["compile_success_weight"] = _LEARNED_API_WEIGHT
            doc["canonical"] = False
            if es_client.index_doc(JAVA_API_CHUNKS_INDEX, c.chunk_id, doc):
                total += 1

    if total:
        logger.debug("[learned_indexer] indexed %d API chunks from %d overlay files for %s", total, len(rel_paths), service)
    return total


def index_overlay_additions_async(
    service: str,
    rel_paths: List[str],
    pgp_java_src: Optional[Path] = None,
) -> None:
    """Fire-and-forget version."""
    threading.Thread(
        target=index_overlay_additions,
        args=(service, rel_paths, pgp_java_src),
        daemon=True,
        name="learned-api-indexer",
    ).start()
