"""Compile-success-weighted reranker.

After initial ES retrieval (BM25 + kNN with RRF), applies a secondary reranking
pass that combines retrieval score, compile_success_weight, symbol overlap, and
canonical status into a composite confidence score.

Chunks below RetrievalConfig.min_confidence_threshold() are filtered out before
they reach the prompt builder, preventing low-quality patterns from polluting
the generation context.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .config import RetrievalConfig


# ── Scored chunk wrapper ───────────────────────────────────────────────────────

@dataclass
class ScoredChunk:
    """A raw ES hit annotated with a composite confidence score."""
    raw: Dict[str, Any]
    retrieval_score: float    # normalised ES _score (0–1)
    confidence: float = 0.0  # composite score (0–1), set by reranker
    rerank_score: float = 0.0

    # Convenience accessors
    @property
    def content(self) -> str:
        return self.raw.get("content", "")

    @property
    def chunk_type(self) -> str:
        return self.raw.get("chunk_type", "")

    @property
    def canonical(self) -> bool:
        return bool(self.raw.get("canonical", False))

    @property
    def compile_success_weight(self) -> float:
        return float(self.raw.get("compile_success_weight", 0.5))

    @property
    def usage_count(self) -> int:
        return int(self.raw.get("usage_count", 0))

    @property
    def java_symbols(self) -> List[str]:
        return list(self.raw.get("java_symbols") or [])

    @property
    def negative(self) -> bool:
        return bool(self.raw.get("negative", False))

    @property
    def chunk_id(self) -> str:
        return self.raw.get("chunk_id", self.raw.get("_id", ""))


# ── Reranker ───────────────────────────────────────────────────────────────────

def _normalise_scores(hits: List[Dict]) -> List[Tuple[Dict, float]]:
    """Normalise raw ES _score values to 0–1 range."""
    if not hits:
        return []
    max_score = max(h.get("_score") or 0.001 for h in hits) or 1.0
    return [(h, (h.get("_score") or 0.0) / max_score) for h in hits]


def _recency_score(last_used: Optional[str]) -> float:
    """Return a recency score in [0, 1].  None → 0.5 (neutral)."""
    if not last_used:
        return 0.5
    try:
        from datetime import datetime, timezone
        ts = datetime.fromisoformat(last_used.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        days_old = (now - ts).days
        # Decay: 1.0 at 0 days, ~0.5 at 30 days, ~0.1 at 90 days
        return max(0.0, 1.0 - days_old / 120)
    except Exception:
        return 0.5


def _symbol_overlap_score(chunk_symbols: List[str], query_tokens: List[str]) -> float:
    if not query_tokens or not chunk_symbols:
        return 0.0
    query_set = set(t.lower() for t in query_tokens)
    chunk_set = set(s.lower() for s in chunk_symbols)
    overlap = len(query_set & chunk_set)
    return min(overlap / max(len(query_set), 1), 1.0)


def rerank(
    hits: List[Dict],
    query_tokens: Optional[List[str]] = None,
    *,
    min_confidence: Optional[float] = None,
) -> List[ScoredChunk]:
    """Rerank a list of ES hit dicts by composite confidence.

    Weights:
        35% — retrieval score (ES RRF rank)
        30% — compile_success_weight (historical compile outcomes)
        20% — symbol overlap with query tokens
        10% — recency of last_used
        5%  — canonical bonus (0.2 added, then normalised)

    Args:
        hits:            Raw ES search hits (list of _source dicts with _score).
        query_tokens:    Java symbol names / keywords extracted from the generation query.
        min_confidence:  Filter out chunks below this threshold (default from config).

    Returns:
        Sorted list of ScoredChunk (highest confidence first), filtered by threshold.
    """
    if not hits:
        return []

    threshold = min_confidence if min_confidence is not None else RetrievalConfig.min_confidence_threshold()
    qtoks = query_tokens or []
    normalised = _normalise_scores(hits)

    scored: List[ScoredChunk] = []
    for raw, norm_score in normalised:
        compile_w  = float(raw.get("compile_success_weight", 0.5))
        canonical  = bool(raw.get("canonical", False))
        last_used  = raw.get("last_used")
        symbols    = list(raw.get("java_symbols") or [])
        usage      = int(raw.get("usage_count", 0))

        sym_score     = _symbol_overlap_score(symbols, qtoks)
        recency       = _recency_score(last_used)
        can_bonus     = 0.2 if canonical else 0.0
        usage_bonus   = min(usage * 0.005, 0.05)

        composite = (
            0.35 * norm_score
            + 0.30 * compile_w
            + 0.20 * sym_score
            + 0.10 * recency
            + 0.05 * (can_bonus + usage_bonus)
        )

        sc = ScoredChunk(
            raw=raw,
            retrieval_score=norm_score,
            confidence=composite,
            rerank_score=composite,
        )
        scored.append(sc)

    scored.sort(key=lambda s: s.rerank_score, reverse=True)
    return [s for s in scored if s.confidence >= threshold]


def rerank_repair_patterns(hits: List[Dict]) -> List[ScoredChunk]:
    """Specialised reranker for repair patterns — prioritises times_reused."""
    if not hits:
        return []
    normalised = _normalise_scores(hits)
    scored: List[ScoredChunk] = []
    for raw, norm_score in normalised:
        compile_w  = float(raw.get("compile_success_weight", 0.5))
        reused     = int(raw.get("times_reused", 0))
        reused_score = min(reused / 10, 1.0)

        composite = 0.40 * norm_score + 0.35 * compile_w + 0.25 * reused_score
        scored.append(ScoredChunk(raw=raw, retrieval_score=norm_score,
                                  confidence=composite, rerank_score=composite))
    scored.sort(key=lambda s: s.rerank_score, reverse=True)
    return scored


# ── Token budget enforcement ───────────────────────────────────────────────────

def trim_to_budget(
    chunks: List[ScoredChunk],
    token_budget: int,
    chars_per_token: int = 4,
) -> List[ScoredChunk]:
    """Return highest-ranked chunks that fit inside *token_budget*.

    Always includes at least one chunk even if it exceeds the budget (so the
    caller always has something rather than nothing).
    """
    if not chunks:
        return []
    char_limit = token_budget * chars_per_token
    selected: List[ScoredChunk] = []
    used = 0
    for chunk in chunks:
        chunk_chars = len(chunk.content)
        if not selected or used + chunk_chars <= char_limit:
            selected.append(chunk)
            used += chunk_chars
        else:
            break
    return selected


# ── Query token extraction ─────────────────────────────────────────────────────

def extract_query_tokens(text: str) -> List[str]:
    """Extract Java-relevant tokens from a query string for symbol overlap scoring."""
    candidates = re.findall(r"\b([A-Z][A-Za-z0-9_]{2,}|[a-z][A-Za-z0-9_]{4,})\b", text)
    noise = {"test", "class", "void", "null", "true", "false", "return", "this"}
    return list(dict.fromkeys(c for c in candidates if c.lower() not in noise))[:30]
