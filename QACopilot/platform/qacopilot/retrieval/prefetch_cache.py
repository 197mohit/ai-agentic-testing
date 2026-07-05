"""Process-level prefetch cache for pre-assembled retrieval contexts.

RetrievalEnrichmentWorker populates this cache by consuming diff.done in
parallel with QAWorker (separate consumer group). When RetrievalContextAssembler
later calls assemble() for the same (service, query), it gets a cache hit and
skips the ~500ms ES round-trip entirely.

Cache key: (service, md5(query[:600])[:12]) — stable across workers in the same
process (all workers share one Python process when started via `workers start`).

TTL: 600s — covers the typical QA-plan → scaffold window (~3-8 min per ticket).
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import TYPE_CHECKING, Dict, Optional, Tuple

if TYPE_CHECKING:
    from .context_assembler import RetrievedContext

logger = logging.getLogger(__name__)

_TTL_S = 600          # 10 minutes — matches typical ticket processing window
_MAX_ENTRIES = 100    # bound memory; oldest evicted first

# key → (RetrievedContext, monotonic_timestamp)
_CACHE: Dict[str, Tuple["RetrievedContext", float]] = {}
_LOCK = threading.Lock()


def _make_key(service: str, query_text: str) -> str:
    q_sig = hashlib.md5(query_text[:600].encode()).hexdigest()[:12]
    return f"{service}:{q_sig}"


def put(service: str, query_text: str, ctx: "RetrievedContext") -> None:
    """Store a pre-fetched RetrievedContext. Evicts oldest entry when full."""
    key = _make_key(service, query_text)
    with _LOCK:
        _CACHE[key] = (ctx, time.monotonic())
        if len(_CACHE) > _MAX_ENTRIES:
            oldest = min(_CACHE, key=lambda k: _CACHE[k][1])
            del _CACHE[oldest]
    logger.debug("[prefetch_cache] put key=%s chunks=%d", key, ctx.total_chunks())


def get(service: str, query_text: str) -> Optional["RetrievedContext"]:
    """Return cached RetrievedContext or None on miss/expiry."""
    key = _make_key(service, query_text)
    with _LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            return None
        ctx, ts = entry
        if time.monotonic() - ts > _TTL_S:
            del _CACHE[key]
            logger.debug("[prefetch_cache] expired key=%s", key)
            return None
    logger.debug("[prefetch_cache] hit key=%s chunks=%d", key, ctx.total_chunks())
    return ctx


def stats() -> Dict:
    """Return cache stats for the /retrieval/stats endpoint."""
    with _LOCK:
        now = time.monotonic()
        live = {k: v for k, v in _CACHE.items() if now - v[1] <= _TTL_S}
        return {
            "size": len(live),
            "capacity": _MAX_ENTRIES,
            "ttl_s": _TTL_S,
        }
