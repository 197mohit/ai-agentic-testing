"""Elasticsearch client wrapper for QACopilot retrieval layer.

Provides:
    - Lazy singleton connection (thread-safe)
    - Index creation / existence check
    - Document indexing (upsert by chunk_id)
    - Search (returns raw ES hits)
    - Health check

All methods return None / empty list on connection failure so callers
can fall back to filesystem-based context loading without try/except.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .config import RetrievalConfig
from .schemas import ALL_INDICES, index_name

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_client = None
_client_checked = False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_client():
    """Return the Elasticsearch client singleton, or None if unavailable."""
    global _client, _client_checked
    if _client_checked:
        return _client
    with _lock:
        if _client_checked:
            return _client
        host = RetrievalConfig.es_host()
        scheme = RetrievalConfig.es_scheme()
        try:
            from elasticsearch import Elasticsearch
            _client = Elasticsearch(
                f"{scheme}://{host}",
                request_timeout=RetrievalConfig.timeout_ms() / 1000,
                retry_on_timeout=False,
                max_retries=1,
            )
            info = _client.info()
            logger.info(
                "[es_client] connected to Elasticsearch %s at %s://%s",
                info.get("version", {}).get("number", "?"), scheme, host,
            )
        except ImportError:
            logger.warning(
                "[es_client] elasticsearch-py not installed — retrieval disabled. "
                "Install with: pip install elasticsearch>=8.0.0"
            )
            _client = None
        except Exception as exc:
            logger.warning("[es_client] could not connect to ES at %s://%s: %s", scheme, host, exc)
            _client = None
        _client_checked = True
        return _client


def is_available() -> bool:
    """Return True if ES is reachable."""
    return _get_client() is not None


def es_version_major() -> Optional[int]:
    """Return ES major version (8, 7, …) or None if unavailable."""
    client = _get_client()
    if client is None:
        return None
    try:
        info = client.info()
        ver = str(info.get("version", {}).get("number", "0"))
        return int(ver.split(".", 1)[0])
    except Exception:
        return None


def delete_all_indices(*, exclude_short_names: frozenset[str] | None = None) -> int:
    """Delete every qacopilot.* index. Returns count deleted.

    *exclude_short_names* — short index names (e.g. ``repair_patterns``) to keep.
    Used by ``skill reindex --all --full`` to preserve runtime-learned data.
    """
    client = _get_client()
    if client is None:
        return 0
    prefix = RetrievalConfig.index_prefix()
    skip = exclude_short_names or frozenset()
    deleted = 0
    try:
        meta = client.indices.get(index=f"{prefix}.*", ignore_unavailable=True)
        names = list(meta.keys())
    except Exception:
        names = [index_name(short) for short, _ in ALL_INDICES]
    for full_name in names:
        short = full_name.split(".", 1)[-1] if "." in full_name else full_name
        if short in skip:
            logger.info("[es_client] preserving index %s", full_name)
            continue
        try:
            client.indices.delete(index=full_name, ignore_unavailable=True)
            logger.info("[es_client] deleted index %s", full_name)
            deleted += 1
        except Exception as exc:
            logger.warning("[es_client] could not delete index %s: %s", full_name, exc)
    return deleted


def ensure_indices(*, force_recreate: bool = False) -> None:
    """Create all QACopilot indices if they don't exist. Safe to call on startup.

    When *force_recreate* is True, existing indices are deleted first (required
    after ES 7→8 upgrade so dense_vector gets ``index: true`` for kNN).
    """
    client = _get_client()
    if client is None:
        return
    major = es_version_major()
    if major is not None and major < 8:
        logger.warning(
            "[es_client] Elasticsearch %s.x detected — kNN/RRF retrieval requires ES 8+. "
            "Run: docker compose up -d elasticsearch && python main.py skill reindex --all",
            major,
        )
    if force_recreate:
        delete_all_indices()
    for short_name, mapping in ALL_INDICES:
        full_name = index_name(short_name)
        try:
            if client.indices.exists(index=full_name):
                continue
            try:
                client.indices.create(
                    index=full_name,
                    mappings=mapping.get("mappings", {}),
                    settings=mapping.get("settings", {}),
                )
            except TypeError:
                client.indices.create(index=full_name, body=mapping)
            logger.info("[es_client] created index %s", full_name)
        except Exception as exc:
            logger.warning("[es_client] could not create index %s: %s", full_name, exc)


def index_doc(
    index_short: str,
    doc_id: str,
    body: Dict[str, Any],
    *,
    upsert: bool = True,
) -> bool:
    """Index (or upsert) a document. Returns True on success."""
    client = _get_client()
    if client is None:
        return False
    full = index_name(index_short)
    body.setdefault("indexed_at", _now_iso())
    try:
        if upsert:
            client.index(index=full, id=doc_id, body=body)
        else:
            client.create(index=full, id=doc_id, body=body)
        return True
    except Exception as exc:
        logger.debug("[es_client] index_doc failed %s/%s: %s", full, doc_id, exc)
        return False


def search(
    index_short: str,
    query: Dict[str, Any],
    *,
    timeout_ms: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Run a search and return the list of hit source dicts.

    Returns [] on any error or timeout so callers fall back gracefully.
    """
    client = _get_client()
    if client is None:
        return []
    full = index_name(index_short)
    timeout_s = (timeout_ms or RetrievalConfig.timeout_ms()) / 1000
    try:
        resp = client.search(
            index=full,
            body=query,
            request_timeout=timeout_s,
        )
        hits = resp.get("hits", {}).get("hits", [])
        return [{"_id": h["_id"], "_score": h.get("_score"), **h.get("_source", {})} for h in hits]
    except Exception as exc:
        err_body = getattr(exc, "body", None) or getattr(exc, "info", None)
        if err_body:
            logger.warning("[es_client] search failed %s: %s — %s", full, exc, err_body)
        else:
            logger.warning("[es_client] search failed %s: %s", full, exc)
        return []


def delete_by_field(index_short: str, field: str, value: str) -> int:
    """Delete documents matching field=value. Returns count deleted."""
    client = _get_client()
    if client is None:
        return 0
    full = index_name(index_short)
    try:
        resp = client.delete_by_query(
            index=full,
            body={"query": {"term": {field: value}}},
        )
        return resp.get("deleted", 0)
    except Exception as exc:
        logger.debug("[es_client] delete_by_field failed %s.%s=%s: %s", full, field, value, exc)
        return 0


def count(index_short: str) -> int:
    """Return document count for an index. Returns -1 on error."""
    client = _get_client()
    if client is None:
        return -1
    full = index_name(index_short)
    try:
        resp = client.count(index=full)
        return resp.get("count", 0)
    except Exception:
        return -1


def update_field(index_short: str, doc_id: str, field: str, value: Any) -> bool:
    """Update a single field on an existing document."""
    client = _get_client()
    if client is None:
        return False
    full = index_name(index_short)
    try:
        client.update(index=full, id=doc_id, body={"doc": {field: value}})
        return True
    except Exception as exc:
        logger.debug("[es_client] update_field failed %s/%s: %s", full, doc_id, exc)
        return False


def doc_exists(index_short: str, doc_id: str) -> bool:
    """Return True if a document with this ID exists in the index."""
    client = _get_client()
    if client is None:
        return False
    full = index_name(index_short)
    try:
        return bool(client.exists(index=full, id=doc_id))
    except Exception:
        return False


def update_doc(index_short: str, doc_id: str, partial: Dict[str, Any]) -> bool:
    """Partial update — sets only the supplied fields on an existing document."""
    client = _get_client()
    if client is None:
        return False
    full = index_name(index_short)
    try:
        client.update(index=full, id=doc_id, body={"doc": partial})
        return True
    except Exception as exc:
        logger.debug("[es_client] update_doc failed %s/%s: %s", full, doc_id, exc)
        return False


def delete_doc(index_short: str, doc_id: str) -> bool:
    """Delete a single document by ID. Returns True on success, False if not found or error."""
    client = _get_client()
    if client is None:
        return False
    full = index_name(index_short)
    try:
        client.delete(index=full, id=doc_id)
        return True
    except Exception as exc:
        logger.debug("[es_client] delete_doc failed %s/%s: %s", full, doc_id, exc)
        return False


def increment_field(index_short: str, doc_id: str, field: str, delta: int = 1) -> bool:
    """Atomically increment a numeric field (e.g. usage_count, times_reused)."""
    client = _get_client()
    if client is None:
        return False
    full = index_name(index_short)
    try:
        client.update(
            index=full,
            id=doc_id,
            body={"script": {"source": f"ctx._source.{field} += params.delta", "params": {"delta": delta}}},
        )
        return True
    except Exception as exc:
        logger.debug("[es_client] increment_field failed %s/%s.%s: %s", full, doc_id, field, exc)
        return False
