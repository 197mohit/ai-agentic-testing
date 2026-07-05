"""Scoped compile repair helpers — limit LLM calls to failing methods.

Phase 0 addition: classify_compile_errors() extracts typed error records from
javac output. Records are written to compile_failure_patterns in SQLite so that
Phase 0 baseline KPIs (top error types, repair-pass distribution) can be computed
without any change to the existing repair flow.
"""
from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Optional, Set

# Token caps for repair prompts (chars ≈ tokens * 4).
REPAIR_PRIOR_METHOD_MAX_CHARS = 4000
REPAIR_COMPILE_ERROR_TAIL_CHARS = 2500

# Java compiler often cites: path/to/FooTest.java:42: error: ...
_JAVA_FILE_RE = re.compile(r"([\w/\\.-]+\.java)(?::\d+)?(?::\s*error:|\s|$)")

# ── Phase 0: compile error taxonomy ───────────────────────────────────────────

_ERROR_PATTERNS: List[tuple] = [
    (re.compile(r"cannot find symbol"),               "unknown_symbol"),
    (re.compile(r"package [\w.]+ does not exist"),    "missing_import"),
    (re.compile(r"method .+ in class .+ cannot be applied"), "wrong_method_signature"),
    (re.compile(r"incompatible types"),               "type_mismatch"),
    (re.compile(r"is not abstract and does not override"), "wrong_inheritance"),
    (re.compile(r"\bassertThat\b|\bassertEquals\b|\bassertTrue\b|\bassertNull\b",
                re.IGNORECASE),                       "assertion_api"),  # presence tag
    (re.compile(r"error: .+\b(null)\b"),              "null_reference"),
    (re.compile(r"reached end of file"),              "missing_brace"),
    (re.compile(r"class .+ is public, should be declared"), "class_name_mismatch"),
    (re.compile(r"variable .+ might not have been initialized"), "uninitialized_var"),
]


def classify_compile_errors(compile_log: str) -> List[Dict]:
    """Extract typed error records from javac output.

    Returns a list of dicts: {error_type, error_message, method_hint, fingerprint}.
    Used by Phase 0 baseline collection and Phase 1 retrieval queries.
    Never raises.
    """
    if not compile_log:
        return []
    records: List[Dict] = []
    for line in compile_log.splitlines():
        matched_type: Optional[str] = None
        for pattern, error_type in _ERROR_PATTERNS:
            if pattern.search(line):
                matched_type = error_type
                break
        if not matched_type:
            continue
        # extract method hint from "void methodName(" nearby
        method_hint = ""
        m = re.search(r"\bvoid\s+(\w+)\s*\(", compile_log)
        if m:
            method_hint = m.group(1)

        snippet = line.strip()[:200]
        fingerprint = hashlib.md5(f"{matched_type}:{snippet}".encode()).hexdigest()[:12]
        records.append({
            "error_type": matched_type,
            "error_message": snippet,
            "method_hint": method_hint,
            "fingerprint": fingerprint,
        })
    return records


def record_compile_failures_to_db(
    run_id: str,
    service: str,
    compile_log: str,
    repair_attempt: int = 0,
    resolved: bool = False,
) -> None:
    """Persist classified errors to compile_failure_patterns table.

    Silently swallows all exceptions so the repair flow is never interrupted.
    """
    try:
        errors = classify_compile_errors(compile_log)
        if not errors:
            return
        from ..orchestrator.state import record_compile_failure
        for err in errors:
            record_compile_failure(
                run_id=run_id,
                service=service,
                method_name=err.get("method_hint", ""),
                error_type=err["error_type"],
                error_message=err["error_message"],
                repair_attempt=repair_attempt,
                resolved=resolved,
            )
    except Exception:
        pass


def failing_method_names(compile_error: str, known_methods: List[str]) -> Set[str]:
    """
    Return method names from *known_methods* that appear in compiler output.

    If nothing matches, returns an empty set — callers should fall back to all cases.
    """
    if not compile_error or not known_methods:
        return set()
    hits = {m for m in known_methods if m in compile_error}
    if hits:
        return hits
    # Substring match on snake/camel fragments is too noisy; try "void methodName("
    for m in known_methods:
        if re.search(rf"\bvoid\s+{re.escape(m)}\s*\(", compile_error):
            hits.add(m)
    return hits


def filter_cases_for_repair(cases: List, compile_error: str) -> List:
    """
    Subset *cases* to those likely responsible for compile failures.

    When the error log cannot be mapped to specific methods, returns all *cases*.
    """
    if not cases or not compile_error:
        return cases
    known = [tc.method_name for tc in cases]
    matched = failing_method_names(compile_error, known)
    if not matched:
        return cases
    subset = [tc for tc in cases if tc.method_name in matched]
    if not subset:
        return cases
    if len(subset) < len(cases):
        return subset
    return cases
