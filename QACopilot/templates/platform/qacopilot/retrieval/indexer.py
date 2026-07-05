"""Indexing pipeline — populates Elasticsearch indices from skill files.

Entry points:
    index_service(service)           — index one service's cookbook + flows + Java API
    index_examples(pgp_root, service) — index existing test files as ExampleChunks
    index_repair_pattern(...)        — async-safe post-repair success indexing
    ensure_indices()                 — called on startup to create indices if absent

All indexing is idempotent: chunks use content-hash IDs so re-indexing
the same file overwrites existing docs rather than creating duplicates.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import List, Optional

from .chunk_builder import (
    Chunk,
    ExampleChunk,
    JavaApiChunk,
    RepairPatternChunk,
    chunk_cookbook,
    chunk_flows,
    chunk_java_file,
    chunk_test_file,
    make_repair_chunk,
)
from .schemas import (
    SKILL_CHUNKS_INDEX,
    JAVA_API_CHUNKS_INDEX,
    EXAMPLE_TESTCASES_INDEX,
    REPAIR_PATTERNS_INDEX,
)
from . import embedder as emb
from . import es_client
from .config import RetrievalConfig

logger = logging.getLogger(__name__)

# ── Internal helpers ───────────────────────────────────────────────────────────

def _embed_chunk(chunk: Chunk) -> None:
    if chunk.embedding is None:
        chunk.embedding = emb.embed(f"{chunk.section_title}\n{chunk.content}")


def _embed_java_chunk(chunk: JavaApiChunk) -> None:
    if chunk.embedding is None:
        query_text = f"{chunk.java_class} {chunk.method_name} {chunk.description}"
        chunk.embedding = emb.embed(query_text)


def _embed_example_chunk(chunk: ExampleChunk) -> None:
    if chunk.embedding is None:
        chunk.embedding = emb.embed(f"{chunk.description}\n{chunk.method_body[:400]}")


def _embed_repair_chunk(chunk: RepairPatternChunk) -> None:
    if chunk.embedding is None:
        query_text = f"{chunk.error_type} {chunk.broken_code_snippet[:300]}"
        chunk.embedding = emb.embed(query_text)


# ── Public: ensure indices ─────────────────────────────────────────────────────

def ensure_indices() -> None:
    """Create all retrieval indices if they don't exist. Call at startup."""
    es_client.ensure_indices()


# ── Public: skill indexing ─────────────────────────────────────────────────────

def index_service(service: str, skill_root: Optional[Path] = None) -> dict:
    """Index all skill files for a service.

    Looks in skills/services/{service}/ relative to the QACopilot root.
    Returns stats dict: {cookbook_chunks, flow_chunks, java_api_chunks}.
    """
    if not es_client.is_available():
        logger.warning("[indexer] ES unavailable — skipping index for %s", service)
        return {}

    from ..core.config import get_platform_root
    root = skill_root or (get_platform_root() / "skills" / "services" / service)

    stats: dict = {"cookbook_chunks": 0, "flow_chunks": 0, "java_api_chunks": 0}

    # cookbook.md
    cb_path = root / "cookbook.md"
    if cb_path.exists():
        text = cb_path.read_text(encoding="utf-8", errors="ignore")
        chunks = chunk_cookbook(text, service=service, source_file=str(cb_path))
        for c in chunks:
            _embed_chunk(c)
            es_client.index_doc(SKILL_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        stats["cookbook_chunks"] = len(chunks)
        logger.info("[indexer] %s cookbook: %d chunks", service, len(chunks))

    # flows.md
    fl_path = root / "flows.md"
    if fl_path.exists():
        text = fl_path.read_text(encoding="utf-8", errors="ignore")
        chunks = chunk_flows(text, service=service, source_file=str(fl_path))
        for c in chunks:
            _embed_chunk(c)
            es_client.index_doc(SKILL_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        stats["flow_chunks"] = len(chunks)
        logger.info("[indexer] %s flows: %d chunks", service, len(chunks))

    # Java API sources via java-api-index.yaml
    api_chunks = _index_java_api(service, root)
    stats["java_api_chunks"] = api_chunks

    return stats


def _index_java_api(service: str, skill_root: Path) -> int:
    """Index Java API sources listed in java-api-index.yaml."""
    try:
        from ..core.service_skill import get_skill, skill_exists
        from ..core.config import get_pgp_automation_root
    except Exception:
        return 0

    if not skill_exists(service):
        return 0

    skill = get_skill(service)
    index = skill.java_api_index()
    if not index:
        return 0

    try:
        pgp_root = get_pgp_automation_root()
    except Exception:
        return 0

    java_src = pgp_root / "src" / "main" / "java"
    total = 0

    for section in ("api_classes", "dto_classes", "helper_classes", "shared_classes"):
        for rel_path in index.get(section, []):
            file_path = java_src / rel_path
            if not file_path.exists():
                continue
            text = file_path.read_text(encoding="utf-8", errors="ignore")
            tier = "minimal" if section in ("dto_classes", "shared_classes") else "full"
            chunks = chunk_java_file(text, file_path=str(file_path), service=service, api_tier=tier)
            for c in chunks:
                _embed_java_chunk(c)
                es_client.index_doc(JAVA_API_CHUNKS_INDEX, c.chunk_id, c.to_doc())
            total += len(chunks)

    if total:
        logger.info("[indexer] %s java_api: %d method chunks", service, total)
    return total


# ── Public: example indexing ───────────────────────────────────────────────────

def index_examples(
    pgp_test_root: Path,
    service: str,
    provider: str = "",
    compiled_successfully: bool = True,
) -> int:
    """Index existing @Test methods from pgp_automation test files.

    Scans all Java files under pgp_test_root matching the service pattern.
    Returns count of chunks indexed.
    """
    if not es_client.is_available():
        return 0

    service_key = service.lower().replace("-", "").replace("_", "")
    total = 0

    for java_file in sorted(pgp_test_root.rglob("*.java")):
        name_l = java_file.stem.lower()
        if service_key not in name_l and service not in name_l:
            # loose service-key match; skip unrelated test files
            try:
                snippet = java_file.read_text(encoding="utf-8", errors="ignore")[:300].lower()
            except OSError:
                continue
            if service_key not in snippet:
                continue

        try:
            text = java_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        chunks = chunk_test_file(
            text,
            file_path=str(java_file),
            service=service,
            provider=provider,
            compiled_successfully=compiled_successfully,
        )
        for c in chunks:
            _embed_example_chunk(c)
            es_client.index_doc(EXAMPLE_TESTCASES_INDEX, c.chunk_id, c.to_doc())
        total += len(chunks)

    if total:
        logger.info("[indexer] %s examples: %d chunks", service, total)
    return total


# ── Public: repair pattern indexing (async-safe) ───────────────────────────────

_repair_index_lock = threading.Lock()


def index_repair_pattern(
    service: str,
    error_type: str,
    error_fingerprint: str,
    broken_code: str,
    fixed_code: str,
    repair_attempt: int,
    resolved: bool = True,
) -> None:
    """Index a successful repair pattern. Safe to call from a background thread.

    Silently swallows all exceptions so the repair flow is never interrupted.
    """
    try:
        if not es_client.is_available():
            return
        chunk = make_repair_chunk(
            service=service,
            error_type=error_type,
            error_fingerprint=error_fingerprint,
            broken_code=broken_code,
            fixed_code=fixed_code,
            repair_attempt=repair_attempt,
            resolved=resolved,
        )
        _embed_repair_chunk(chunk)
        with _repair_index_lock:
            # Try to increment times_reused on existing doc first
            existing = not es_client.index_doc(
                REPAIR_PATTERNS_INDEX,
                chunk.chunk_id,
                chunk.to_doc(),
                upsert=True,
            )
            if not existing:
                es_client.increment_field(REPAIR_PATTERNS_INDEX, chunk.chunk_id, "times_reused")
    except Exception as exc:
        logger.debug("[indexer] repair pattern index failed: %s", exc)


def index_repair_pattern_async(
    service: str,
    error_type: str,
    error_fingerprint: str,
    broken_code: str,
    fixed_code: str,
    repair_attempt: int,
) -> None:
    """Fire-and-forget version — launches a daemon thread, never blocks caller."""
    t = threading.Thread(
        target=index_repair_pattern,
        args=(service, error_type, error_fingerprint, broken_code, fixed_code, repair_attempt, True),
        daemon=True,
        name="retrieval-repair-indexer",
    )
    t.start()


# ── Public: example indexing after successful scaffold ─────────────────────────

def index_generated_examples_async(
    java_file_paths: List[str],
    service: str,
    provider: str = "",
    run_id: str = "",
    jira_id: str = "",
    compiled_successfully: bool = True,
) -> None:
    """Index newly generated (and compiled) test methods asynchronously."""
    def _run():
        for path_str in java_file_paths:
            fp = Path(path_str)
            if not fp.exists():
                continue
            try:
                text = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            chunks = chunk_test_file(
                text,
                file_path=path_str,
                service=service,
                provider=provider,
                compiled_successfully=compiled_successfully,
                run_id=run_id,
                jira_id=jira_id,
            )
            for c in chunks:
                _embed_example_chunk(c)
                es_client.index_doc(EXAMPLE_TESTCASES_INDEX, c.chunk_id, c.to_doc())
            if chunks:
                logger.debug("[indexer] indexed %d examples from %s", len(chunks), fp.name)

    t = threading.Thread(target=_run, daemon=True, name="retrieval-example-indexer")
    t.start()
