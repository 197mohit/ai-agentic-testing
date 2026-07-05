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
import subprocess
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
    chunk_yaml_domain_file,
    make_repair_chunk,
    # Knowledge Intelligence Layer — Phase 1
    chunk_framework_api_surface,
    chunk_compile_traps,
    chunk_assertion_patterns,
    chunk_test_architecture,
    chunk_constants_map,
)
from .schemas import (
    SKILL_CHUNKS_INDEX,
    JAVA_API_CHUNKS_INDEX,
    EXAMPLE_TESTCASES_INDEX,
    REPAIR_PATTERNS_INDEX,
    SERVICE_CODE_CHUNKS_INDEX,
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


def _embed_service_code_chunk(chunk) -> None:
    if chunk.embedding is None:
        chunk.embedding = emb.embed(chunk.content[:4000])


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

    stats: dict = {
        "cookbook_chunks": 0,
        "flow_chunks": 0,
        "java_api_chunks": 0,
        "domain_chunks": 0,
    }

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

    # Domain intelligence YAML files — business_invariants, validation_hierarchy, coverage_ontology
    _DOMAIN_YAML_FILES = [
        "business_invariants.yaml",
        "validation_hierarchy.yaml",
        "coverage_ontology.yaml",
    ]
    domain_total = 0
    for yaml_name in _DOMAIN_YAML_FILES:
        yaml_path = root / yaml_name
        if not yaml_path.exists():
            continue
        text = yaml_path.read_text(encoding="utf-8", errors="ignore")
        chunks = chunk_yaml_domain_file(text, source_file=str(yaml_path), service=service)
        for c in chunks:
            _embed_chunk(c)
            es_client.index_doc(SKILL_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        domain_total += len(chunks)
        logger.info("[indexer] %s %s: %d domain chunks", service, yaml_name, len(chunks))
    stats["domain_chunks"] = domain_total

    # Java API sources via java-api-index.yaml
    api_chunks = _index_java_api(service, root)
    stats["java_api_chunks"] = api_chunks

    return stats


def _index_java_api(service: str, skill_root: Path) -> int:
    """Index Java API sources listed in java-api-index.yaml."""
    try:
        from ..core.service_skill import get_skill, skill_exists
        from ..core.config import get_automation_repo_config
    except Exception:
        return 0

    if not skill_exists(service):
        return 0

    skill = get_skill(service)
    index = skill.java_api_index()
    if not index:
        return 0

    try:
        cfg = get_automation_repo_config(service)
        java_src = cfg.java_main_root
        autumn_src = cfg.autumn_java_root
    except Exception:
        return 0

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

    if autumn_src and autumn_src.is_dir():
        for rel_path in index.get("autumn_classes", []):
            file_path = autumn_src / rel_path
            if not file_path.exists():
                continue
            text = file_path.read_text(encoding="utf-8", errors="ignore")
            chunks = chunk_java_file(text, file_path=str(file_path), service=service, api_tier="full")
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


# ── Knowledge Intelligence Layer — Framework indexing (Phase 1) ───────────────

def index_framework_knowledge(knowledge_dir: Optional[Path] = None) -> dict:
    """
    Index knowledge/framework/*.yaml files into ES.

    Files indexed:
        api_surface.yaml       → java_api_chunks (priority_classes only)
        compile_traps.yaml     → skill_chunks    (chunk_type=compile_trap)
        assertion_patterns.yaml → skill_chunks   (chunk_type=assertion_pattern)
        test_architecture.yaml → skill_chunks    (chunk_type=framework_architecture)
        constants_map.yaml     → skill_chunks    (chunk_type=constant_map)

    Returns stats dict.
    """
    if not es_client.is_available():
        logger.warning("[indexer] ES unavailable — skipping framework knowledge indexing")
        return {}

    from ..core.config import get_platform_root
    import yaml

    k_dir = knowledge_dir or (get_platform_root() / "knowledge" / "framework")
    if not k_dir.is_dir():
        logger.warning("[indexer] knowledge/framework/ not found at %s — run scan-framework first", k_dir)
        return {"error": "knowledge/framework/ missing"}

    stats: dict = {
        "api_chunks":          0,
        "compile_trap_chunks": 0,
        "assertion_chunks":    0,
        "architecture_chunks": 0,
        "constant_chunks":     0,
    }

    # 1. api_surface.yaml → JavaApiChunks (priority classes only)
    api_path = k_dir / "api_surface.yaml"
    if api_path.exists():
        data = yaml.safe_load(api_path.read_text(encoding="utf-8"))
        chunks = chunk_framework_api_surface(data)
        for c in chunks:
            _embed_java_chunk(c)
            es_client.index_doc(JAVA_API_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        stats["api_chunks"] = len(chunks)
        logger.info("[indexer] framework api_surface: %d JavaApiChunks", len(chunks))

    # 2. compile_traps.yaml → Skill Chunks
    traps_path = k_dir / "compile_traps.yaml"
    if traps_path.exists():
        data = yaml.safe_load(traps_path.read_text(encoding="utf-8"))
        chunks = chunk_compile_traps(data)
        for c in chunks:
            _embed_chunk(c)
            es_client.index_doc(SKILL_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        stats["compile_trap_chunks"] = len(chunks)
        logger.info("[indexer] framework compile_traps: %d chunks", len(chunks))

    # 3. assertion_patterns.yaml → Skill Chunks
    assert_path = k_dir / "assertion_patterns.yaml"
    if assert_path.exists():
        data = yaml.safe_load(assert_path.read_text(encoding="utf-8"))
        chunks = chunk_assertion_patterns(data)
        for c in chunks:
            _embed_chunk(c)
            es_client.index_doc(SKILL_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        stats["assertion_chunks"] = len(chunks)
        logger.info("[indexer] framework assertion_patterns: %d chunks", len(chunks))

    # 4. test_architecture.yaml → Skill Chunks
    arch_path = k_dir / "test_architecture.yaml"
    if arch_path.exists():
        data = yaml.safe_load(arch_path.read_text(encoding="utf-8"))
        chunks = chunk_test_architecture(data)
        for c in chunks:
            _embed_chunk(c)
            es_client.index_doc(SKILL_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        stats["architecture_chunks"] = len(chunks)
        logger.info("[indexer] framework test_architecture: %d chunks", len(chunks))

    # 5. constants_map.yaml → Skill Chunks
    const_path = k_dir / "constants_map.yaml"
    if const_path.exists():
        data = yaml.safe_load(const_path.read_text(encoding="utf-8"))
        chunks = chunk_constants_map(data)
        for c in chunks:
            _embed_chunk(c)
            es_client.index_doc(SKILL_CHUNKS_INDEX, c.chunk_id, c.to_doc())
        stats["constant_chunks"] = len(chunks)
        logger.info("[indexer] framework constants_map: %d chunks", len(chunks))

    total = sum(stats.values())
    logger.info("[indexer] framework knowledge total: %d chunks indexed", total)
    return stats


# ── Public: golden test indexing (Phase 3) ─────────────────────────────────────

def index_golden_tests(knowledge_dir: Optional[Path] = None) -> dict:
    """Index approved golden test candidates into example_testcases.

    Reads knowledge/golden_tests/candidates_top50.yaml, filters review_status=approved,
    finds each Java source in pgp_automation, extracts the specific method body,
    and indexes it with run_id='golden_v1' and compile_success_weight=1.0.

    Returns stats dict with keys: indexed, skipped_no_file, skipped_method_not_found.
    """
    if not es_client.is_available():
        logger.warning("[indexer] ES unavailable — skipping golden test indexing")
        return {"error": "ES unavailable"}

    import yaml
    from ..core.config import get_platform_root, get_pgp_automation_java_test_root

    k_dir = knowledge_dir or (get_platform_root() / "knowledge" / "golden_tests")
    candidates_path = k_dir / "candidates_top50.yaml"
    if not candidates_path.exists():
        return {"error": f"candidates_top50.yaml not found at {candidates_path}"}

    data = yaml.safe_load(candidates_path.read_text(encoding="utf-8"))
    candidates = data.get("candidates", [])
    approved = [c for c in candidates if c.get("review_status") == "approved"]

    if not approved:
        return {"indexed": 0, "skipped_no_file": 0, "skipped_method_not_found": 0, "note": "no approved candidates"}

    try:
        java_test_root = get_pgp_automation_java_test_root()
    except Exception as exc:
        return {"error": f"Could not resolve pgp_automation test root: {exc}"}

    stats = {"indexed": 0, "skipped_no_file": 0, "skipped_method_not_found": 0}

    for cand in approved:
        java_class = cand.get("class", "")
        method_name = cand.get("method", "")
        domain = cand.get("domain", "")

        # e.g. "scripts.Native.FetchPromoCodeDetails" → scripts/Native/FetchPromoCodeDetails.java
        rel_path = java_class.replace(".", "/") + ".java"
        java_file = java_test_root / rel_path

        if not java_file.exists():
            logger.warning("[golden] Java file not found: %s", java_file)
            stats["skipped_no_file"] += 1
            continue

        try:
            java_text = java_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            stats["skipped_no_file"] += 1
            continue

        # Derive service from domain (best effort — domain used as service tag)
        service = domain.lower().replace("/", "_").replace(" ", "_") if domain else "golden"

        chunks = chunk_test_file(
            java_text,
            file_path=str(java_file),
            service=service,
            provider="",
            compiled_successfully=True,
            run_id="golden_v1",
            jira_id="",
        )

        # "(all methods)" sentinel → index every method in the class
        if method_name == "(all methods)":
            if not chunks:
                logger.warning("[golden] no @Test methods found in %s", java_file)
                stats["skipped_method_not_found"] += 1
                continue
            for chunk in chunks:
                chunk.compile_success_weight = 1.0
                _embed_example_chunk(chunk)
                es_client.index_doc(EXAMPLE_TESTCASES_INDEX, chunk.chunk_id, chunk.to_doc())
            stats["indexed"] += len(chunks)
            logger.info("[golden] indexed all %d methods from %s (rank %s)", len(chunks), java_class, cand.get("rank", "?"))
            continue

        matched = [c for c in chunks if c.method_name == method_name]
        if not matched:
            logger.warning("[golden] method %s not found in %s", method_name, java_file)
            stats["skipped_method_not_found"] += 1
            continue

        chunk = matched[0]
        chunk.compile_success_weight = 1.0
        _embed_example_chunk(chunk)
        es_client.index_doc(EXAMPLE_TESTCASES_INDEX, chunk.chunk_id, chunk.to_doc())
        stats["indexed"] += 1
        logger.info("[golden] indexed %s.%s (rank %s)", java_class, method_name, cand.get("rank", "?"))

    logger.info("[indexer] golden tests: %d indexed, %d no-file, %d method-not-found",
                stats["indexed"], stats["skipped_no_file"], stats["skipped_method_not_found"])
    return stats


# ── Phase 2: microservice source code indexing ────────────────────────────────

def _git_changed_java_files(repo_path: Path, base_branch: str) -> List[str]:
    """Return repo-relative .java paths changed since base_branch (best-effort)."""
    refs = [
        f"origin/{base_branch}...HEAD",
        f"{base_branch}...HEAD",
        "HEAD~1...HEAD",
    ]
    for ref in refs:
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_path), "diff", "--name-only", ref],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                continue
            return [ln.strip().replace("\\", "/") for ln in proc.stdout.splitlines() if ln.strip()]
        except Exception as exc:
            logger.debug("[indexer] git diff failed ref=%s: %s", ref, exc)
    return []


def _iter_service_java_files(
    repo_path: Path,
    *,
    rel_paths: Optional[List[str]] = None,
) -> List[Path]:
    from .service_code_chunker import should_index_java_path

    if rel_paths is not None:
        out: List[Path] = []
        for rel in rel_paths:
            if not should_index_java_path(rel):
                continue
            fp = repo_path / rel
            if fp.is_file():
                out.append(fp)
        return out

    out = []
    for fp in repo_path.rglob("*.java"):
        try:
            rel = fp.relative_to(repo_path).as_posix()
        except ValueError:
            continue
        if should_index_java_path(rel):
            out.append(fp)
    return sorted(out)


def index_service_code(
    service: str,
    *,
    incremental: bool = False,
    replace_service: bool = False,
) -> dict:
    """Index microservice Java method bodies from get_service_repo_path(service).

    Returns stats: files_scanned, chunks_indexed, chunks_skipped, errors, etc.
    """
    from ..core.config import get_service_config, get_service_repo_path
    from .service_code_chunker import chunk_java_file_service_code

    stats: dict = {
        "service": service,
        "files_scanned": 0,
        "chunks_indexed": 0,
        "chunks_skipped": 0,
        "errors": 0,
    }

    if not es_client.is_available():
        stats["error"] = "ES unavailable"
        return stats

    repo_path = get_service_repo_path(service)
    if not repo_path.is_dir():
        stats["error"] = f"repo not found: {repo_path}"
        logger.warning("[indexer] service_code: %s", stats["error"])
        return stats

    svc_cfg = get_service_config(service) or {}
    repo_id = svc_cfg.get("repo_slug") or service

    if replace_service:
        deleted = es_client.delete_by_field(SERVICE_CODE_CHUNKS_INDEX, "service", service)
        stats["docs_deleted"] = deleted
        logger.info("[indexer] service_code replace: deleted %d docs for %s", deleted, service)

    rel_paths: Optional[List[str]] = None
    if incremental:
        try:
            subprocess.run(
                ["git", "-C", str(repo_path), "rev-parse", "--is-inside-work-tree"],
                capture_output=True,
                check=True,
                timeout=30,
            )
        except Exception:
            stats["error"] = f"not a git repo: {repo_path}"
            return stats
        base_branch = svc_cfg.get("base_branch") or "master"
        rel_paths = _git_changed_java_files(repo_path, base_branch)
        if not rel_paths:
            stats["note"] = "incremental: no changed java files"
            return stats

    files = _iter_service_java_files(repo_path, rel_paths=rel_paths)
    stats["files_scanned"] = len(files)

    for fp in files:
        try:
            rel = fp.relative_to(repo_path).as_posix()
            text = fp.read_text(encoding="utf-8", errors="ignore")
            chunks = chunk_java_file_service_code(
                text,
                file_path=rel,
                service=service,
                repo_id=repo_id,
            )
            if not chunks:
                stats["chunks_skipped"] += 1
                continue
            for chunk in chunks:
                _embed_service_code_chunk(chunk)
                es_client.index_doc(SERVICE_CODE_CHUNKS_INDEX, chunk.chunk_id, chunk.to_doc())
                stats["chunks_indexed"] += 1
        except Exception as exc:
            stats["errors"] += 1
            logger.warning("[indexer] service_code file failed %s: %s", fp, exc)

    logger.info(
        "[indexer] service_code %s: files=%d chunks=%d errors=%d",
        service, stats["files_scanned"], stats["chunks_indexed"], stats["errors"],
    )
    return stats


def index_service_code_all_on_disk() -> dict:
    """Index service_code_chunks for every service with a repo directory on disk."""
    from ..core.config import get_service_repo_path, load_services_config

    totals: dict = {"services": 0, "chunks_indexed": 0, "errors": 0, "skipped": 0}
    for svc in sorted((load_services_config().get("services") or {}).keys()):
        if not get_service_repo_path(svc).is_dir():
            totals["skipped"] += 1
            continue
        st = index_service_code(svc, replace_service=True)
        totals["services"] += 1
        totals["chunks_indexed"] += st.get("chunks_indexed", 0)
        if st.get("error"):
            totals["errors"] += 1
    return totals
