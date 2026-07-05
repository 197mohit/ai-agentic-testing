"""Hybrid retrieval — BM25 + kNN for all QACopilot retrieval use cases.

Query strategy:
    - BM25 (text match) on content/method_name fields — wins for exact symbol names
    - kNN (dense_vector) on embedding field — wins for semantic similarity
    - Reciprocal Rank Fusion (RRF) merges both lists
    - Metadata filters scope results to service + chunk_type before ranking
    - compile_success_weight sort applied after RRF as a secondary sort key

Phase 4: non-canonical learned chunks (compile_success_weight=0.3) are included
in retrieval alongside canonical chunks (weight≥0.5) — canonical always rank first.

All public methods return typed dataclasses (from chunk_builder) or empty
lists on timeout / Elasticsearch unavailability. Callers never need try/except.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from typing import Any, Dict, List, Optional

from .config import RetrievalConfig
from .schemas import (
    SKILL_CHUNKS_INDEX,
    JAVA_API_CHUNKS_INDEX,
    EXAMPLE_TESTCASES_INDEX,
    REPAIR_PATTERNS_INDEX,
)
from . import es_client
from . import embedder as emb

logger = logging.getLogger(__name__)

_TIMEOUT_S = lambda: RetrievalConfig.timeout_ms() / 1000  # noqa: E731

# Phase 4: in-process sparse retrieval tracker (resets on process restart)
_sparse_log: Dict[str, int] = {}
_sparse_log_lock = threading.Lock()


def _record_sparse(service: str) -> None:
    with _sparse_log_lock:
        _sparse_log[service] = _sparse_log.get(service, 0) + 1


def get_sparse_services(threshold: int = 3) -> Dict[str, int]:
    """Return {service: count} for services with ≥ threshold sparse retrieval events."""
    with _sparse_log_lock:
        return {s: c for s, c in _sparse_log.items() if c >= threshold}


# ── Internal helpers ───────────────────────────────────────────────────────────

def _knn_block(
    field: str,
    query_vector: List[float],
    num_candidates: int,
    boost: float,
    filters: Optional[List[Dict]] = None,
    k: Optional[int] = None,
) -> Dict:
    block: Dict[str, Any] = {
        "field":          field,
        "query_vector":   query_vector,
        "num_candidates": num_candidates,
        "boost":          boost,
    }
    if k is not None:
        block["k"] = k
    if filters:
        block["filter"] = filters
    return block


def _bool_must(filters: List[Dict]) -> Dict:
    return {"bool": {"filter": filters}}


def _term_filter(field: str, value: str) -> Dict:
    return {"term": {field: value}}


def _terms_filter(field: str, values: List[str]) -> Dict:
    return {"terms": {field: values}}


def _run_with_timeout(fn, timeout_ms: Optional[int] = None):
    """Run fn() in a thread; return None on timeout or exception."""
    ms = timeout_ms or RetrievalConfig.timeout_ms()
    with ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(fn)
        try:
            return fut.result(timeout=ms / 1000)
        except (FuturesTimeout, Exception) as exc:
            logger.debug("[retriever] timed out / error: %s", exc)
            return None


def _apply_hybrid_rank(body: Dict[str, Any]) -> None:
    """RRF needs a paid Elastic license; default off for Docker/basic ES."""
    if RetrievalConfig.use_rrf():
        body["rank"] = {"rrf": {}}


def _normalize_symbol_list(symbols) -> List[str]:
    """ES ``terms`` requires a list; coerce str / accidental scalars safely."""
    if not symbols:
        return []
    if isinstance(symbols, str):
        raw = symbols.replace(",", " ").split()
    else:
        raw = list(symbols)
    out: List[str] = []
    for item in raw:
        if item is None:
            continue
        s = str(item).strip()
        if s:
            out.append(s)
    return list(dict.fromkeys(out))[:20]


# ── Skill chunk retrieval ──────────────────────────────────────────────────────

def get_cookbook_chunks(
    query_text: str,
    service: str,
    provider: str = "",
    chunk_types: Optional[List[str]] = None,
    limit: int = 6,
    timeout_ms: Optional[int] = None,
) -> List[Dict]:
    """Retrieve cookbook / assertion / template chunks relevant to *query_text*.

    Returns list of raw hit dicts including all fields from ES source.
    Empty list on failure.
    """
    if not es_client.is_available():
        return []

    q_vec = emb.embed(query_text)

    default_types = ["cookbook_pattern", "assertion_pattern", "compile_safe_template",
                     "framework_usage", "utility_pattern"]
    types = chunk_types or default_types

    scope_services = [service, "common"] if service else ["common"]
    # Phase 4: include non-canonical learned chunks (weight=0.3) alongside canonical (weight≥0.5).
    # compile_success_weight sort keeps canonical chunks first naturally.
    filters = [
        _terms_filter("service", scope_services),
        _terms_filter("chunk_type", types),
    ]

    def _query():
        body: Dict[str, Any] = {
            "size": limit,
            "query": _bool_must(filters),
            "knn":   _knn_block("embedding", q_vec, num_candidates=50, boost=1.5, filters=filters, k=limit),
            "sort":  [{"compile_success_weight": "desc"}, "_score"],
        }
        _apply_hybrid_rank(body)
        return es_client.search(SKILL_CHUNKS_INDEX, body, timeout_ms=timeout_ms)

    result = _run_with_timeout(_query, timeout_ms)
    if not result or len(result) < 2:
        _record_sparse(service)
    return result or []


def get_forbidden_chunks(
    service: str,
    provider: str = "",
    timeout_ms: Optional[int] = None,
) -> List[Dict]:
    """Return forbidden-pattern chunks for a service (always loaded — small set)."""
    if not es_client.is_available():
        return []

    scope_services = [service, "common"] if service else ["common"]
    filters = [
        _terms_filter("service", scope_services),
        _term_filter("chunk_type", "forbidden_pattern"),
    ]

    def _query():
        return es_client.search(
            SKILL_CHUNKS_INDEX,
            {
                "size": 20,
                "query": _bool_must(filters),
                "sort":  [{"canonical": "desc"}, "_score"],
            },
            timeout_ms=timeout_ms,
        )

    return _run_with_timeout(_query, timeout_ms) or []


# ── Java API chunk retrieval ───────────────────────────────────────────────────

def get_java_api_chunks(
    symbols: List[str],
    service: str,
    query_text: str = "",
    limit: int = 10,
    timeout_ms: Optional[int] = None,
) -> List[Dict]:
    """Retrieve Java method contracts for the given symbol names.

    BM25 on method_name/parameters beats kNN for exact symbol lookup.
    kNN is added as a secondary signal for similar-concept methods.
    """
    if not es_client.is_available():
        return []
    symbols = _normalize_symbol_list(symbols)
    if not symbols and not (query_text and query_text.strip()):
        return []

    scope = [service, "common", "framework"]
    filters = [_terms_filter("service", scope)]

    if symbols:
        bm25 = {
            "bool": {
                "filter": filters,
                "should": [
                    {"constant_score": {"filter": {"terms": {"method_name": symbols}}, "boost": 3.0}},
                    {"constant_score": {"filter": {"terms": {"parameters": symbols}}, "boost": 2.0}},
                    {"constant_score": {"filter": {"terms": {"java_class": symbols}}, "boost": 2.5}},
                ],
                "minimum_should_match": 1,
            }
        }
        body: Dict[str, Any] = {
            "size": limit,
            "query": bm25,
            "sort": [{"compile_success_weight": "desc"}],
        }
    else:
        body = {
            "size": limit,
            "query": _bool_must(filters),
            "sort": [{"compile_success_weight": "desc"}],
        }

    if query_text and query_text.strip():
        q_vec = emb.embed(query_text)
        body["knn"] = _knn_block("embedding", q_vec, num_candidates=40, boost=1.0, filters=filters, k=limit)
        _apply_hybrid_rank(body)

    def _query():
        return es_client.search(JAVA_API_CHUNKS_INDEX, body, timeout_ms=timeout_ms)

    return _run_with_timeout(_query, timeout_ms) or []


def get_java_api_for_symbols(
    compile_errors: List[str],
    service: str,
    timeout_ms: Optional[int] = None,
) -> List[Dict]:
    """Convenience: extract unknown symbols from compile errors and retrieve API chunks."""
    import re
    symbols: List[str] = []
    for err in compile_errors:
        # "cannot find symbol: class Foo" or "symbol: variable bar"
        m = re.search(r"symbol\s*:\s*(?:class|method|variable)\s+(\w+)", err, re.IGNORECASE)
        if m:
            symbols.append(m.group(1))
        # extract PascalCase identifiers
        for match in re.finditer(r"\b([A-Z][A-Za-z0-9_]+)\b", err):
            symbols.append(match.group(1))
    symbols = list(dict.fromkeys(symbols))[:15]
    if not symbols:
        return []
    return get_java_api_chunks(
        symbols=symbols,
        service=service,
        query_text=" ".join(compile_errors[:3]),
        timeout_ms=timeout_ms,
    )


# ── Historical example retrieval ───────────────────────────────────────────────

def get_historical_examples(
    query_text: str,
    service: str,
    provider: str = "",
    test_type: str = "",
    limit: int = 3,
    timeout_ms: Optional[int] = None,
) -> List[Dict]:
    """Retrieve compile-successful test examples semantically similar to query_text."""
    if not es_client.is_available():
        return []

    q_vec = emb.embed(query_text)

    filters: List[Dict] = [
        {"term": {"compiled_successfully": True}},
        _terms_filter("service", [service, "common"]),
    ]
    if test_type:
        filters.append(_term_filter("test_type", test_type))

    def _query():
        return es_client.search(
            EXAMPLE_TESTCASES_INDEX,
            {
                "size": limit,
                "knn":  _knn_block("embedding", q_vec, num_candidates=60, boost=1.5, filters=filters, k=limit),
                "sort": [{"compile_success_weight": "desc"}, "_score"],
            },
            timeout_ms=timeout_ms,
        )

    return _run_with_timeout(_query, timeout_ms) or []


# ── Repair pattern retrieval ───────────────────────────────────────────────────

def get_repair_patterns(
    error_type: str,
    error_message: str,
    service: str,
    limit: int = 3,
    timeout_ms: Optional[int] = None,
) -> List[Dict]:
    """Retrieve successful repair patches for a given compile error type.

    Combines BM25 on error_type + kNN on embedded error message.
    Only returns resolved=True patches.
    """
    if not es_client.is_available():
        return []

    q_vec = emb.embed(f"{error_type} {error_message}")
    filters = [
        {"term": {"resolved": True}},
        _terms_filter("service", [service, "common"]),
    ]

    def _query():
        body: Dict[str, Any] = {
            "size": limit,
            "query": {
                "bool": {
                    "filter": filters,
                    "should": [
                        {"constant_score": {"filter": {"term": {"error_type": error_type}}, "boost": 2.0}},
                        {"match": {"broken_code_snippet": {"query": error_message, "boost": 1.5}}},
                    ],
                }
            },
            "knn": _knn_block("embedding", q_vec, num_candidates=30, boost=1.0, filters=filters, k=limit),
            "sort": [{"compile_success_weight": "desc"}, {"times_reused": "desc"}],
        }
        _apply_hybrid_rank(body)
        return es_client.search(REPAIR_PATTERNS_INDEX, body, timeout_ms=timeout_ms)

    return _run_with_timeout(_query, timeout_ms) or []


# ── Provider behavior retrieval ────────────────────────────────────────────────

def get_provider_behavior(
    provider: str,
    query_text: str,
    service: str = "",
    limit: int = 5,
    timeout_ms: Optional[int] = None,
) -> List[Dict]:
    """Retrieve provider-specific behavioral chunks."""
    if not es_client.is_available():
        return []

    q_vec = emb.embed(query_text)
    scope = [service, "common"] if service else ["common"]
    filters: List[Dict] = [
        _term_filter("provider", provider),
        _terms_filter("chunk_type", ["provider_behavior", "assertion_pattern",
                                     "retry_behavior", "utility_pattern"]),
    ]

    def _query():
        return es_client.search(
            SKILL_CHUNKS_INDEX,
            {
                "size": limit,
                "knn":  _knn_block("embedding", q_vec, num_candidates=30, boost=1.5, filters=filters, k=limit),
                "sort": [{"compile_success_weight": "desc"}, "_score"],
            },
            timeout_ms=timeout_ms,
        )

    return _run_with_timeout(_query, timeout_ms) or []


# ── Parallel context assembly ──────────────────────────────────────────────────

def assemble_retrieval_context(
    query_text: str,
    service: str,
    provider: str = "",
    compile_errors: Optional[List[str]] = None,
    test_type: str = "",
    timeout_ms: Optional[int] = None,
) -> Dict[str, List[Dict]]:
    """Fetch all context sections in parallel (4 threads, shared timeout budget).

    Returns dict with keys: cookbook, java_api, examples, provider, forbidden.
    Any section that times out or fails returns an empty list — other sections
    are unaffected.
    """
    ms = timeout_ms or RetrievalConfig.timeout_ms()

    def _cb():
        return get_cookbook_chunks(query_text, service=service, provider=provider, timeout_ms=ms)

    def _api():
        if compile_errors:
            return get_java_api_for_symbols(compile_errors, service=service, timeout_ms=ms)
        return get_java_api_chunks([], service=service, query_text=query_text, timeout_ms=ms)

    def _ex():
        return get_historical_examples(
            query_text, service=service, provider=provider,
            test_type=test_type, timeout_ms=ms,
        )

    def _prov():
        if not provider:
            return []
        return get_provider_behavior(provider, query_text, service=service, timeout_ms=ms)

    def _forb():
        return get_forbidden_chunks(service=service, provider=provider, timeout_ms=ms)

    with ThreadPoolExecutor(max_workers=5) as pool:
        f_cb   = pool.submit(_cb)
        f_api  = pool.submit(_api)
        f_ex   = pool.submit(_ex)
        f_prov = pool.submit(_prov)
        f_forb = pool.submit(_forb)

        def _safe(fut):
            try:
                return fut.result(timeout=ms / 1000 + 0.5)
            except Exception:
                return []

        return {
            "cookbook":  _safe(f_cb),
            "java_api":  _safe(f_api),
            "examples":  _safe(f_ex),
            "provider":  _safe(f_prov),
            "forbidden": _safe(f_forb),
        }
