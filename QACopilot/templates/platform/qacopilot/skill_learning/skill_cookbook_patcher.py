"""
P9 — LLM-powered cookbook patch synthesizer.

Triggered manually via `skill patch <service>`.

Aggregates failure patterns from run history (top missing symbols, recurring
validation failures, forbidden violations) and calls the LLM to synthesize a
concrete patch for cookbook.md that would prevent these recurring failures.

Output: learned/review/cookbook_patch_<slug>.md
  - Human reviews and applies the patch manually
  - Dismiss with: skill review <service> reject --file <filename>

Never auto-modifies cookbook.md. Non-raising.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

_SCAN_LIMIT = 20        # feedback files to analyse
_MAX_PATCH_TOKENS = 4096
_MIN_SIGNAL_RUNS = 3    # need at least this many failure runs to synthesize a patch


def _platform_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[2]


def _runs_dir() -> Path:
    return _platform_root().parent / "outputs" / "runs"


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


def _slug(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()[:8]


# ── signal aggregation ────────────────────────────────────────────────────────

def _gather_failure_signals(service: str) -> dict:
    """Scan feedback files and aggregate failure signals for the LLM prompt."""
    runs_dir = _runs_dir()
    if not runs_dir.exists():
        return {}

    candidates = []
    for run_dir in runs_dir.iterdir():
        if not run_dir.is_dir():
            continue
        fb = run_dir / "skill_feedback.json"
        if not fb.exists():
            continue
        try:
            candidates.append((fb.stat().st_mtime, fb))
        except OSError:
            continue

    candidates.sort(key=lambda t: t[0], reverse=True)
    feedbacks = []
    for _, fb_path in candidates[:_SCAN_LIMIT * 3]:
        try:
            data = json.loads(fb_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("service") != service:
            continue
        feedbacks.append(data)
        if len(feedbacks) >= _SCAN_LIMIT:
            break

    if not feedbacks:
        return {}

    symbol_counter: Counter = Counter()
    forbidden_counter: Counter = Counter()
    validation_failures = 0
    compile_failures = 0
    n = len(feedbacks)

    for fb in feedbacks:
        if not fb.get("compile_ok"):
            compile_failures += 1
        for sym in (fb.get("missing_symbols") or []):
            symbol_counter[sym] += 1
        validation_failures += int(fb.get("code_validation_failures", 0))
        if fb.get("forbidden_hits", 0) > 0:
            for stub in (fb.get("stub_methods") or []):
                if stub.get("failure_category") == "forbidden":
                    forbidden_counter[stub.get("method_name", "?")] += 1

    return {
        "runs_analyzed": n,
        "compile_failure_rate": round(compile_failures / n, 2) if n else 0,
        "top_missing_symbols": symbol_counter.most_common(10),
        "total_validation_failures": validation_failures,
        "forbidden_violations": dict(forbidden_counter.most_common(5)),
    }


# ── LLM prompt ────────────────────────────────────────────────────────────────

def _build_patch_prompt(service: str, signals: dict, current_cookbook: str) -> str:
    n = signals.get("runs_analyzed", 0)
    compile_pct = round((1 - signals.get("compile_failure_rate", 0)) * 100)
    symbols = signals.get("top_missing_symbols", [])
    val_failures = signals.get("total_validation_failures", 0)
    forbidden = signals.get("forbidden_violations", {})

    symbol_lines = "\n".join(
        f"  - `{sym}` — failed to resolve in {c} run(s)"
        for sym, c in symbols if c >= 2
    ) or "  (none recurring)"

    forbidden_lines = "\n".join(
        f"  - Method `{m}` used a forbidden token ×{c}"
        for m, c in forbidden.items()
    ) or "  (none)"

    return f"""You are a senior QA platform engineer maintaining the PG Test Cookbook for the `{service}` service.

The cookbook is used by an LLM to generate Java TestNG tests in pgp_automation. When the LLM generates code that:
- References a class/method that doesn't exist on the classpath → compile fails (missing symbol)
- Uses a forbidden pattern (hallucinated API) → method is stubbed
- Omits required assertions or produces trivial bodies → validation fails

## FAILURE SIGNALS from last {n} scaffold runs (compile success: {compile_pct}%)

### Recurring compile-missing symbols (LLM keeps referencing these non-existent or wrong classes):
{symbol_lines}

### Code validation failures: {val_failures} total across {n} runs
### Forbidden token violations:
{forbidden_lines}

## CURRENT cookbook.md for {service}:

```markdown
{current_cookbook[:6000]}
```
{'[...truncated...]' if len(current_cookbook) > 6000 else ''}

## YOUR TASK

Generate a concrete patch for cookbook.md that would prevent the recurring failures above.

Rules:
1. Output ONLY the new/modified markdown sections to ADD or REPLACE in cookbook.md — do NOT rewrite the entire file
2. For each missing symbol: add an "ILLEGAL vs CORRECT" example showing the right class/import to use
3. For validation failures: add a CRITICAL annotation with the exact rule being violated
4. For forbidden violations: add the token to the "Forbidden Symbols" section with a reason
5. Format each patch chunk as:

### PATCH: <section name>
Action: ADD | REPLACE_SECTION
Target section: <exact heading in cookbook.md to insert after/replace>

```markdown
<content to add>
```

Reason: <one sentence explaining which failure this prevents>

---

Output ONLY the patch chunks. No introduction, no conclusion.
"""


# ── main entry point ──────────────────────────────────────────────────────────

def synthesize_cookbook_patch(
    service: str,
    llm_override: Optional[str] = None,
    force: bool = False,
) -> Optional[Path]:
    """
    Analyse failure history and synthesize a cookbook.md patch via LLM.

    Returns path to the generated patch file, or None if insufficient signal.
    Never raises.
    """
    try:
        return _synthesize_inner(service, llm_override, force)
    except Exception as exc:
        logger.warning("[cookbook_patcher:%s] synthesis failed: %s", service, exc, exc_info=True)
        return None


def _synthesize_inner(service: str, llm_override: Optional[str], force: bool) -> Optional[Path]:
    signals = _gather_failure_signals(service)
    if not signals:
        logger.info("[cookbook_patcher:%s] no feedback history — skipping patch synthesis", service)
        return None

    n = signals.get("runs_analyzed", 0)
    if not force and n < _MIN_SIGNAL_RUNS:
        logger.info(
            "[cookbook_patcher:%s] only %d run(s) — need %d for reliable patch (use --force to override)",
            service, n, _MIN_SIGNAL_RUNS,
        )
        return None

    # Check for any recurring signals worth patching
    has_recurring_symbols = any(c >= 2 for _, c in signals.get("top_missing_symbols", []))
    has_val_failures = signals.get("total_validation_failures", 0) > 0
    has_forbidden = bool(signals.get("forbidden_violations"))
    if not force and not any([has_recurring_symbols, has_val_failures, has_forbidden]):
        logger.info("[cookbook_patcher:%s] no recurring failure patterns — no patch needed", service)
        return None

    # Load current cookbook
    cookbook_path = _skills_root() / service / "cookbook.md"
    current_cookbook = ""
    if cookbook_path.exists():
        current_cookbook = cookbook_path.read_text(encoding="utf-8", errors="ignore")

    # Call LLM
    from ..llm.phases import ADAPTIVE_LEARNING_GOVERNANCE
    from ..llm.router import get_provider_for_phase

    llm = get_provider_for_phase(ADAPTIVE_LEARNING_GOVERNANCE, llm_override=llm_override)
    prompt = _build_patch_prompt(service, signals, current_cookbook)

    logger.info("[cookbook_patcher:%s] calling LLM to synthesize cookbook patch...", service)
    resp = llm.complete(prompt, max_tokens=_MAX_PATCH_TOKENS)
    patch_text = resp.text.strip()

    if not patch_text:
        logger.warning("[cookbook_patcher:%s] LLM returned empty patch", service)
        return None

    # Write to review queue
    now = datetime.now(timezone.utc).isoformat()
    # Include timestamp in fingerprint so repeated calls never clobber a previous patch.
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    fingerprint = f"cookbook_patch:{service}:{n}_runs:{ts}"
    slug = _slug(fingerprint)
    filename = f"cookbook_patch_{service}_{slug}.md"
    review_dir = _skills_root() / service / "learned" / "review"
    review_dir.mkdir(parents=True, exist_ok=True)

    content = f"""# Cookbook Patch Suggestion: {service}

**Service:** {service}
**Generated:** {now}
**fingerprint:** {fingerprint}
**runs_analyzed:** {n}
**compile_success_rate:** {round((1 - signals.get('compile_failure_rate', 0)) * 100)}%

## Signal Summary

- Recurring missing symbols: {len([s for s, c in signals.get('top_missing_symbols', []) if c >= 2])}
- Total validation failures: {signals.get('total_validation_failures', 0)}
- Forbidden token violations: {len(signals.get('forbidden_violations', {}))}

## Suggested Patch

{patch_text}

---
*Auto-generated by QACopilot skill_learning P9. Human review required before modifying cookbook.md.*
*After applying: dismiss with `skill review {service} reject --file {filename}`*
"""

    out_path = review_dir / filename
    out_path.write_text(content, encoding="utf-8")
    logger.info("[cookbook_patcher:%s] patch written: %s", service, out_path.name)

    # Phase 4: async-index patch chunks into ES as non-canonical cookbook patterns
    try:
        from ..retrieval.learned_indexer import index_cookbook_patch_async
        index_cookbook_patch_async(service, patch_text)
    except Exception:
        pass

    return out_path
