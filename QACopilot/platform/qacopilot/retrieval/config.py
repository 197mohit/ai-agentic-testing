"""Retrieval feature flags — all controlled via environment variables.

Every retrieval call in the codebase gates on these flags so the system
degrades gracefully to current filesystem-based loading when retrieval is
disabled or Elasticsearch is unreachable.

Environment variables:
    QACOPILOT_RETRIEVAL_ENABLED            = true | false (master switch, default false)
    QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED = true | false
    QACOPILOT_RETRIEVAL_JAVA_API_ENABLED   = true | false
    QACOPILOT_RETRIEVAL_COOKBOOK_ENABLED   = true | false
    QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED   = true | false
    QACOPILOT_RETRIEVAL_PROVIDER_ENABLED   = true | false
    QACOPILOT_RETRIEVAL_COVERAGE_ENABLED   = true | false
    QACOPILOT_RETRIEVAL_SERVICE_CODE_ENABLED = true | false
    QACOPILOT_RETRIEVAL_FALLBACK_ON_TIMEOUT = true | false (default true)
    QACOPILOT_RETRIEVAL_TIMEOUT_MS         = integer ms (default 500)
    QACOPILOT_ES_HOST                      = host:port (default localhost:9200)
    QACOPILOT_ES_INDEX_PREFIX              = prefix for all index names (default qacopilot)
    QACOPILOT_EMBEDDING_MODEL              = model name (default all-MiniLM-L6-v2)
    QACOPILOT_EMBEDDING_DEVICE             = cpu | cuda (default cpu)
"""
from __future__ import annotations

import os


class RetrievalConfig:

    # ── master switch ──────────────────────────────────────────────────────────

    @staticmethod
    def is_enabled() -> bool:
        """Global on/off. All retrieval is skipped when False."""
        return os.getenv("QACOPILOT_RETRIEVAL_ENABLED", "false").lower() == "true"

    # ── per-feature switches ───────────────────────────────────────────────────

    @staticmethod
    def is_enabled_for(feature: str) -> bool:
        """Per-feature flag.  feature ∈ {compile_repair, java_api, cookbook,
        examples, provider, coverage, service_code}.  Master switch must also be on."""
        if not RetrievalConfig.is_enabled():
            return False
        env_key = f"QACOPILOT_RETRIEVAL_{feature.upper()}_ENABLED"
        return os.getenv(env_key, "false").lower() == "true"

    # ── Elasticsearch ──────────────────────────────────────────────────────────

    @staticmethod
    def es_host() -> str:
        return os.getenv("QACOPILOT_ES_HOST", "localhost:9200")

    @staticmethod
    def es_scheme() -> str:
        return os.getenv("QACOPILOT_ES_SCHEME", "http")

    @staticmethod
    def index_prefix() -> str:
        return os.getenv("QACOPILOT_ES_INDEX_PREFIX", "qacopilot")

    # ── retrieval behaviour ────────────────────────────────────────────────────

    @staticmethod
    def timeout_ms() -> int:
        return int(os.getenv("QACOPILOT_RETRIEVAL_TIMEOUT_MS", "2000"))

    @staticmethod
    def fallback_on_timeout() -> bool:
        """When True: any retrieval timeout silently falls back to current loading."""
        return os.getenv("QACOPILOT_RETRIEVAL_FALLBACK_ON_TIMEOUT", "true").lower() == "true"

    @staticmethod
    def use_rrf() -> bool:
        """Reciprocal Rank Fusion (ES 8.8+). Requires Elastic license; off for basic/docker."""
        return os.getenv("QACOPILOT_ES_USE_RRF", "false").lower() == "true"

    @staticmethod
    def max_results_per_section() -> int:
        return int(os.getenv("QACOPILOT_RETRIEVAL_MAX_RESULTS", "8"))

    # ── embedding ──────────────────────────────────────────────────────────────

    @staticmethod
    def embedding_model() -> str:
        return os.getenv("QACOPILOT_EMBEDDING_MODEL", "all-MiniLM-L6-v2")

    @staticmethod
    def embedding_device() -> str:
        return os.getenv("QACOPILOT_EMBEDDING_DEVICE", "cpu")

    @staticmethod
    def embedding_dims() -> int:
        """Vector dimensions — must match the model and index mapping."""
        model = RetrievalConfig.embedding_model()
        _DIM_MAP = {
            "all-MiniLM-L6-v2": 384,
            "all-MiniLM-L12-v2": 384,
            "paraphrase-multilingual-mpnet-base-v2": 768,
            "text-embedding-3-small": 1536,
            "text-embedding-ada-002": 1536,
            "jinaai/jina-embeddings-v2-base-code": 768,
        }
        return _DIM_MAP.get(model, 384)

    # ── compile-success weighting ──────────────────────────────────────────────

    @staticmethod
    def min_confidence_threshold() -> float:
        """Chunks below this composite confidence are excluded from prompts."""
        return float(os.getenv("QACOPILOT_RETRIEVAL_MIN_CONFIDENCE", "0.30"))

    @staticmethod
    def compile_success_decay() -> float:
        """Weight multiplier applied per repair pass (1 / repair_attempt)."""
        return float(os.getenv("QACOPILOT_RETRIEVAL_SUCCESS_DECAY", "1.0"))
