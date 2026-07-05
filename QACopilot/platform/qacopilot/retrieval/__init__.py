"""Retrieval package — Phase 1 retrieval-augmented generation infrastructure.

All public APIs gate on RetrievalConfig.is_enabled() so that every caller
degrades gracefully to the current filesystem-based context loading when
retrieval is disabled or Elasticsearch is unavailable.
"""
from .config import RetrievalConfig

__all__ = ["RetrievalConfig"]
