"""Embedding provider for the QACopilot retrieval layer.

Strategy:
    1. Try sentence-transformers (local, free, no API dependency).
    2. Fall back to a simple TF-IDF-style sparse vector when the library is
       absent — this ensures the package imports cleanly in environments that
       don't have sentence-transformers installed and that retrieval gracefully
       degrades to BM25-only queries.

Singleton pattern: one model instance per process (lazy-loaded on first call).
"""
from __future__ import annotations

import hashlib
import logging
import math
import threading
from typing import List, Optional

from .config import RetrievalConfig

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_model = None          # sentence-transformers SentenceTransformer instance
_model_loaded = False  # True after the first load attempt (even if it failed)


def _get_model():
    global _model, _model_loaded
    if _model_loaded:
        return _model
    with _lock:
        if _model_loaded:
            return _model
        model_name = RetrievalConfig.embedding_model()
        device = RetrievalConfig.embedding_device()
        try:
            from sentence_transformers import SentenceTransformer
            # trust_remote_code=True is required for models that ship custom
            # modeling code (e.g. jinaai/jina-embeddings-v2-base-code). Safe
            # no-op for standard models like all-MiniLM-L6-v2.
            _model = SentenceTransformer(model_name, device=device, trust_remote_code=True)
            logger.info("[embedder] loaded model=%s device=%s", model_name, device)
        except ImportError:
            logger.warning(
                "[embedder] sentence-transformers not installed — "
                "falling back to sparse TF-IDF vectors. "
                "Install with: pip install sentence-transformers"
            )
            _model = None
        except Exception as exc:
            logger.warning("[embedder] model load failed (%s) — using sparse fallback", exc)
            _model = None
        _model_loaded = True
        return _model


# ── sparse fallback (TF-IDF-like) ─────────────────────────────────────────────
# Produces a fixed-size vector by hashing tokens into buckets.
# Similarity is cosine on the sparse projection — not as good as dense,
# but keeps the pipeline wired end-to-end without sentence-transformers.

_SPARSE_DIMS = 384

def _sparse_embed(text: str) -> List[float]:
    """Deterministic sparse projection of text tokens into a fixed-dim vector."""
    tokens = text.lower().split()
    vec = [0.0] * _SPARSE_DIMS
    for tok in tokens:
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        idx = h % _SPARSE_DIMS
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


# ── public API ─────────────────────────────────────────────────────────────────

def embed(text: str) -> List[float]:
    """Embed *text* and return a list of floats.

    Uses sentence-transformers when available, otherwise a sparse TF-IDF
    projection. Never raises — returns a zero vector on any error.
    """
    if not text or not text.strip():
        return [0.0] * RetrievalConfig.embedding_dims()

    try:
        model = _get_model()
        if model is not None:
            vec = model.encode(text, normalize_embeddings=True, show_progress_bar=False)
            return vec.tolist()
    except Exception as exc:
        logger.debug("[embedder] encode failed (%s) — using sparse fallback", exc)

    # sparse fallback
    dims = RetrievalConfig.embedding_dims()
    sparse = _sparse_embed(text)
    # pad or truncate to match configured dims
    if len(sparse) < dims:
        sparse.extend([0.0] * (dims - len(sparse)))
    return sparse[:dims]


def embed_batch(texts: List[str]) -> List[List[float]]:
    """Embed a list of texts in one call (more efficient for sentence-transformers)."""
    if not texts:
        return []
    try:
        model = _get_model()
        if model is not None:
            vecs = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
            return [v.tolist() for v in vecs]
    except Exception as exc:
        logger.debug("[embedder] batch encode failed (%s) — using sparse fallback", exc)

    return [embed(t) for t in texts]


def model_name() -> str:
    """Return the configured model name (for metadata tagging in index docs)."""
    return RetrievalConfig.embedding_model()
