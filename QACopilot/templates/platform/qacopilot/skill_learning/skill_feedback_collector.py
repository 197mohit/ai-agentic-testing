"""
P0 — Failure bundle collection.

Collects deterministic failure signals from a completed scaffold run and writes
outputs/runs/<run_id>/skill_feedback.json.

GOVERNANCE:
  - Zero writes to canonical skill files (cookbook.md, java-api-index.yaml, etc.)
  - Zero LLM calls
  - Non-raising — never blocks scaffold completion
  - Foundation for P1 (overlay merge) and P2 (review queue)
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# ── compile error extraction patterns ────────────────────────────────────────

# "cannot find symbol\n  symbol: class|method|variable Foo"
_SYMBOL_RE = re.compile(
    r"cannot find symbol[\s\S]{0,60}?symbol\s*:\s*(?:class|method|variable)\s+(\w+)",
    re.IGNORECASE,
)
# "package com.paytm.foo does not exist"
_PKG_RE = re.compile(r"package\s+([\w.]+)\s+does not exist", re.IGNORECASE)
# "path/to/File.java:42: error:"
_JAVA_FILE_RE = re.compile(r"([\w/\\.-]+\.java)(?::\d+)?(?::\s*error:|\s|$)")


def _extract_missing_symbols(compile_error: str) -> List[str]:
    if not compile_error:
        return []
    seen: set = set()
    result: List[str] = []
    for m in _SYMBOL_RE.finditer(compile_error):
        sym = m.group(1).strip()
        if sym and sym not in seen:
            seen.add(sym)
            result.append(sym)
    for m in _PKG_RE.finditer(compile_error):
        pkg = m.group(1).strip()
        if pkg and pkg not in seen:
            seen.add(pkg)
            result.append(pkg)
    return result


def _extract_java_files_in_error(compile_error: str) -> List[str]:
    if not compile_error:
        return []
    seen: set = set()
    result: List[str] = []
    for m in _JAVA_FILE_RE.finditer(compile_error):
        fname = Path(m.group(1)).name
        if fname and fname not in seen:
            seen.add(fname)
            result.append(fname)
    return result


def _infer_stub_category(
    method_name: str,
    compile_error: Optional[str],
    forbidden_hits: int,
    code_validation_failures: int,
    llm_failures: int,
) -> str:
    """
    Heuristic: infer why a method became a stub.

    Priority: forbidden > validation > compile > llm > unknown.
    Cannot be exact per-method without per-method tracking (P1 concern).
    """
    if forbidden_hits > 0:
        return "forbidden"
    if code_validation_failures > 0:
        return "validation"
    if compile_error and method_name in compile_error:
        return "compile"
    if llm_failures > 0:
        return "llm"
    return "unknown"


def _build_fingerprints(
    missing_symbols: List[str],
    forbidden_hits: int,
    code_validation_failures: int,
    compile_attempts: int,
    stub_count: int,
    pr_error: Optional[str],
) -> List[str]:
    fps: set = set()
    for sym in missing_symbols:
        fps.add(f"compile_missing_symbol:{sym}")
    if forbidden_hits > 0:
        fps.add("forbidden_token_violation")
    if code_validation_failures > 0:
        fps.add("code_validation_failure")
    if compile_attempts > 1:
        fps.add("repair_loop_required")
    if stub_count > 0:
        fps.add(f"stub_count:{stub_count}")
    if pr_error and "UnsupportedOperationException" in pr_error:
        fps.add("pr_blocked_by_stubs")
    elif pr_error and "compile" in pr_error.lower():
        fps.add("pr_blocked_by_compile")
    elif pr_error:
        fps.add("pr_creation_failed")
    return sorted(fps)


def collect_and_save(
    result,
    impl_map: Dict[str, Optional[str]],
    cases: list,
    service: str,
    run_id: str,
    ticket_id: str,
    diff_text: str = "",
    changed_files: Optional[List[str]] = None,
    java_api_file_count: int = 0,
    repair_mode: bool = False,
) -> Optional[Path]:
    """
    Collect failure signals from a completed scaffold run and write skill_feedback.json.

    Returns the path written, or None if there are no failure signals to record.
    Non-raising — all errors are caught and logged.
    """
    try:
        return _collect_and_save_inner(
            result=result,
            impl_map=impl_map,
            cases=cases,
            service=service,
            run_id=run_id,
            ticket_id=ticket_id,
            diff_text=diff_text,
            changed_files=changed_files,
            java_api_file_count=java_api_file_count,
            repair_mode=repair_mode,
        )
    except Exception as exc:
        logger.warning("[skill_feedback] collection failed (non-fatal): %s", exc, exc_info=True)
        return None


def _collect_and_save_inner(
    result,
    impl_map: Dict[str, Optional[str]],
    cases: list,
    service: str,
    run_id: str,
    ticket_id: str,
    diff_text: str,
    changed_files: Optional[List[str]],
    java_api_file_count: int,
    repair_mode: bool,
) -> Optional[Path]:
    from ..core.run_state import save_artifact

    compile_ok = result.compile_ok
    compile_error = result.compile_error_tail or ""
    forbidden_hits = getattr(result, "forbidden_hits", 0)
    code_validation_failures = getattr(result, "code_validation_failures", 0)
    llm_failures = getattr(result, "llm_failures", 0)

    # Determine stubs
    stub_methods = []
    implemented_count = 0
    for tc in cases:
        if impl_map.get(tc.method_name) is None:
            stub_methods.append({
                "method_name": tc.method_name,
                "class_name": tc.class_name,
                "failure_category": _infer_stub_category(
                    tc.method_name,
                    compile_error,
                    forbidden_hits,
                    code_validation_failures,
                    llm_failures,
                ),
            })
        else:
            implemented_count += 1

    stub_count = len(stub_methods)

    # Skip writing if no failure signals
    has_failures = (
        compile_ok is False
        or stub_count > 0
        or forbidden_hits > 0
        or code_validation_failures > 0
        or llm_failures > 0
        or bool(result.pr_error)
    )
    if not has_failures:
        logger.debug("[skill_feedback] no failures — skipping skill_feedback.json for run %s", run_id[:8])
        return None

    missing_symbols = _extract_missing_symbols(compile_error)
    java_files_in_error = _extract_java_files_in_error(compile_error)
    fingerprints = _build_fingerprints(
        missing_symbols=missing_symbols,
        forbidden_hits=forbidden_hits,
        code_validation_failures=code_validation_failures,
        compile_attempts=getattr(result, "compile_attempts", 1),
        stub_count=stub_count,
        pr_error=result.pr_error,
    )

    prompt_tier = "repair" if repair_mode else "minimal"

    bundle = {
        "schema_version": "1",
        "run_id": run_id,
        "ticket_id": ticket_id,
        "service": service,
        "generated_at": datetime.now(timezone.utc).isoformat(),

        "compile_ok": compile_ok,
        "compile_attempts": getattr(result, "compile_attempts", 1),
        "compile_error_tail": compile_error or None,
        "repair_methods_regenerated": getattr(result, "repair_methods_regenerated", 0),

        "stub_methods": stub_methods,
        "stub_count": stub_count,
        "implemented_count": implemented_count,

        "missing_symbols": missing_symbols,
        "java_files_in_error": java_files_in_error,

        "forbidden_hits": forbidden_hits,
        "code_validation_failures": code_validation_failures,
        "llm_failures": llm_failures,

        "prompt_tier_used": prompt_tier,
        "java_api_files_loaded": java_api_file_count,
        "diff_changed_files": list(changed_files or []),

        "failure_fingerprints": fingerprints,

        "pr_raised": bool(result.pr_url),
        "pr_url": result.pr_url,
        "pr_error": result.pr_error,
    }

    path = save_artifact(run_id, "skill_feedback", bundle)
    logger.info(
        "[skill_feedback] saved %s — stubs=%d compile_ok=%s symbols=%s fingerprints=%s",
        path.name,
        stub_count,
        compile_ok,
        missing_symbols,
        fingerprints,
    )
    return path
