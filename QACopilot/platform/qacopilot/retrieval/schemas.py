"""Elasticsearch index mappings for the QACopilot retrieval layer.

All index names are prefixed with RetrievalConfig.index_prefix() (default: qacopilot).
Vector dimensions are read from RetrievalConfig.embedding_dims() so they stay in sync
with the configured embedding model.

Indices:
    qacopilot.skill_chunks      — cookbook patterns, assertions, templates, forbidden rules
    qacopilot.java_api_chunks   — Java method contracts extracted from API source files
    qacopilot.example_testcases — compile-successful historical test implementations
    qacopilot.repair_patterns   — successful compile-repair patches (broken → fixed pairs)
    qacopilot.coverage_graph    — testable scenario nodes (covered + uncovered)
    qacopilot.service_code_chunks — microservice Java method bodies (Phase 2)
"""
from __future__ import annotations

from .config import RetrievalConfig


def _dims() -> int:
    return RetrievalConfig.embedding_dims()


def _prefix() -> str:
    return RetrievalConfig.index_prefix()


def index_name(short: str) -> str:
    """Return the full prefixed index name, e.g. 'qacopilot.skill_chunks'."""
    return f"{_prefix()}.{short}"


# ── Index: skill_chunks ────────────────────────────────────────────────────────

SKILL_CHUNKS_INDEX = "skill_chunks"

SKILL_CHUNKS_MAPPING = {
    "mappings": {
        "properties": {
            "chunk_id":              {"type": "keyword"},
            "service":               {"type": "keyword"},
            "provider":              {"type": "keyword"},
            "source_file":           {"type": "keyword"},
            "chunk_type": {
                "type": "keyword"
                # values: cookbook_pattern | assertion_pattern | forbidden_pattern
                #         flow_step | provider_behavior | framework_usage
                #         compile_safe_template | utility_pattern
            },
            "section_title":         {"type": "text"},
            "content":               {"type": "text", "analyzer": "english"},
            "embedding": {
                "type":       "dense_vector",
                "dims":       _dims(),
                "index":      True,
                "similarity": "cosine",
            },
            "java_symbols":          {"type": "keyword"},
            "compile_success_weight": {"type": "float"},
            "usage_count":           {"type": "integer"},
            "last_used":             {"type": "date"},
            "canonical":             {"type": "boolean"},
            "negative":              {"type": "boolean"},
            "tags":                  {"type": "keyword"},
            "indexed_at":            {"type": "date"},
        }
    },
    "settings": {
        "number_of_shards":   1,
        "number_of_replicas": 0,
    },
}

# ── Index: java_api_chunks ─────────────────────────────────────────────────────

JAVA_API_CHUNKS_INDEX = "java_api_chunks"

JAVA_API_CHUNKS_MAPPING = {
    "mappings": {
        "properties": {
            "chunk_id":               {"type": "keyword"},
            "service":                {"type": "keyword"},
            "java_class":             {"type": "keyword"},
            "method_name":            {"type": "keyword"},
            "method_signature":       {"type": "text"},
            "return_type":            {"type": "keyword"},
            "parameters":             {"type": "keyword"},
            "description":            {"type": "text"},
            "imports_required":       {"type": "keyword"},
            "embedding": {
                "type":       "dense_vector",
                "dims":       _dims(),
                "index":      True,
                "similarity": "cosine",
            },
            "compile_success_weight": {"type": "float"},
            "usage_count":            {"type": "integer"},
            "source_file_path":       {"type": "keyword"},
            "api_tier":               {"type": "keyword"},
            "indexed_at":             {"type": "date"},
        }
    },
    "settings": {
        "number_of_shards":   1,
        "number_of_replicas": 0,
    },
}

# ── Index: example_testcases ───────────────────────────────────────────────────

EXAMPLE_TESTCASES_INDEX = "example_testcases"

EXAMPLE_TESTCASES_MAPPING = {
    "mappings": {
        "properties": {
            "chunk_id":               {"type": "keyword"},
            "service":                {"type": "keyword"},
            "provider":               {"type": "keyword"},
            "java_class":             {"type": "keyword"},
            "method_name":            {"type": "keyword"},
            "test_type":              {"type": "keyword"},
            "description":            {"type": "text"},
            "method_body":            {"type": "text"},
            "embedding": {
                "type":       "dense_vector",
                "dims":       _dims(),
                "index":      True,
                "similarity": "cosine",
            },
            "imports_used":           {"type": "keyword"},
            "utilities_used":         {"type": "keyword"},
            "assertions_used":        {"type": "keyword"},
            "compiled_successfully":  {"type": "boolean"},
            "compile_success_weight": {"type": "float"},
            "run_id":                 {"type": "keyword"},
            "jira_id":                {"type": "keyword"},
            "indexed_at":             {"type": "date"},
        }
    },
    "settings": {
        "number_of_shards":   1,
        "number_of_replicas": 0,
    },
}

# ── Index: repair_patterns ─────────────────────────────────────────────────────

REPAIR_PATTERNS_INDEX = "repair_patterns"

REPAIR_PATTERNS_MAPPING = {
    "mappings": {
        "properties": {
            "chunk_id":            {"type": "keyword"},
            "service":             {"type": "keyword"},
            "error_type":          {"type": "keyword"},
            "error_fingerprint":   {"type": "keyword"},
            "broken_code_snippet": {"type": "text"},
            "fixed_code_snippet":  {"type": "text"},
            "embedding": {
                "type":       "dense_vector",
                "dims":       _dims(),
                "index":      True,
                "similarity": "cosine",
            },
            "repair_attempt_number": {"type": "integer"},
            "resolved":            {"type": "boolean"},
            "compile_success_weight": {"type": "float"},
            "times_reused":        {"type": "integer"},
            "service_confirmed":   {"type": "keyword"},
            "indexed_at":          {"type": "date"},
        }
    },
    "settings": {
        "number_of_shards":   1,
        "number_of_replicas": 0,
    },
}

# ── Index: coverage_graph ──────────────────────────────────────────────────────

COVERAGE_GRAPH_INDEX = "coverage_graph"

COVERAGE_GRAPH_MAPPING = {
    "mappings": {
        "properties": {
            "node_id":            {"type": "keyword"},
            "service":            {"type": "keyword"},
            "provider":           {"type": "keyword"},
            "flow_name":          {"type": "keyword"},
            "scenario_name":      {"type": "text"},
            "scenario_type":      {"type": "keyword"},
            "test_exists":        {"type": "boolean"},
            "test_method":        {"type": "keyword"},
            "test_class":         {"type": "keyword"},
            "run_ids_covered":    {"type": "keyword"},
            "last_generated":     {"type": "date"},
            "compile_success":    {"type": "boolean"},
            "embedding": {
                "type":       "dense_vector",
                "dims":       _dims(),
                "index":      True,
                "similarity": "cosine",
            },
            "coverage_tags":         {"type": "keyword"},
            "parent_flow":           {"type": "keyword"},
            "business_importance":   {"type": "keyword"},
            "indexed_at":            {"type": "date"},
        }
    },
    "settings": {
        "number_of_shards":   1,
        "number_of_replicas": 0,
    },
}

# ── Index: service_code_chunks (Phase 2) ───────────────────────────────────────

SERVICE_CODE_CHUNKS_INDEX = "service_code_chunks"

SERVICE_CODE_CHUNKS_MAPPING = {
    "mappings": {
        "properties": {
            "chunk_id":               {"type": "keyword"},
            "service":                {"type": "keyword"},
            "repo_id":                {"type": "keyword"},
            "source_file_path":       {"type": "keyword"},
            "class_name":             {"type": "keyword"},
            "method_name":            {"type": "keyword"},
            "method_signature":       {"type": "text"},
            "content":                {"type": "text"},
            "body_checksum":          {"type": "keyword"},
            "embedding": {
                "type":       "dense_vector",
                "dims":       _dims(),
                "index":      True,
                "similarity": "cosine",
            },
            "compile_success_weight": {"type": "float"},
            "indexed_at":             {"type": "date"},
        }
    },
    "settings": {
        "number_of_shards":   1,
        "number_of_replicas": 0,
    },
}

# Indices preserved during ``skill reindex --all --full`` (runtime-learned data).
PRESERVE_ON_FULL_REINDEX = frozenset({REPAIR_PATTERNS_INDEX})

# ── Registry — all indices ──────────────────────────────────────────────────────

ALL_INDICES = [
    (SKILL_CHUNKS_INDEX,      SKILL_CHUNKS_MAPPING),
    (JAVA_API_CHUNKS_INDEX,   JAVA_API_CHUNKS_MAPPING),
    (EXAMPLE_TESTCASES_INDEX, EXAMPLE_TESTCASES_MAPPING),
    (REPAIR_PATTERNS_INDEX,   REPAIR_PATTERNS_MAPPING),
    (COVERAGE_GRAPH_INDEX,    COVERAGE_GRAPH_MAPPING),
    (SERVICE_CODE_CHUNKS_INDEX, SERVICE_CODE_CHUNKS_MAPPING),
]
