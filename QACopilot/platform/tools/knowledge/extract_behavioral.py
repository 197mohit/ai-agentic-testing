"""Phase 4 — Behavioral Extraction.

For each approved golden test in candidates_top50.yaml:
  1. Read the Java method body from pgp_automation source.
  2. Call LLM to extract semantic intent as structured YAML.
  3. Write to knowledge/golden_tests/behavioral/GT-{rank:03d}.yaml

Output schema per file:
  golden_id, rank, class, method, domain, scenario_type,
  lifecycle_steps, mandatory_assertions, api_classes_used,
  providers, merchant_type, key_insight, extracted_on

CLI:
  python main.py knowledge extract-behavioral --all-approved
  python main.py knowledge extract-behavioral --rank 5
"""
from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path
from typing import Optional

import yaml

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "You are a Java test analyst for the Paytm Payment Gateway pgp_automation framework. "
    "You extract structured behavioral intent from Java @Test methods. "
    "Output ONLY valid YAML — no prose, no markdown fences, no extra keys."
)

_EXTRACTION_TEMPLATE = """\
Analyze this Java @Test method from the Paytm pgp_automation framework and extract its behavioral intent.

Class:  {java_class}
Method: {method_name}
Domain: {domain}
Suite:  {suite}

Score breakdown (for context — explains why this test was selected):
{score_breakdown}

Java source:
---
{method_body}
---

Return EXACTLY this YAML structure (fill every field, do not add extra keys):

golden_id: {golden_id}
rank: {rank}
class: {java_class}
method: {method_name}
domain: {domain}
scenario_type: <positive|negative|callback|refund|subscription>
lifecycle_steps:
  - "<step 1 — what the test does first>"
  - "<step 2>"
  - "<step N — max 6 steps>"
mandatory_assertions:
  - "<what must be asserted — specific field or condition>"
  - "<add all P0 assertions you see in the method>"
api_classes_used:
  - "<Java class name used — framework classes only, not helpers>"
providers:
  - "<bank/provider name if test targets a specific one, else omit>"
merchant_type: "<exact Constants.MerchantType.X value if present, else null>"
key_insight: "<one sentence — what makes this test pattern non-obvious or critical>"
extracted_on: {today}

Rules:
- lifecycle_steps: describe WHAT the test does, not Java syntax. Max 6 steps.
- mandatory_assertions: list every field that is explicitly asserted (STATUS, TXNID, BANKNAME, etc.)
- api_classes_used: only framework/utility classes (OrderFactory, TxnStatus, SoftAssertions, etc.) — not page objects
- providers: only if a specific bank/gateway is named (HDFC, ICICI, AXIS, etc.)
- merchant_type: copy the exact enum value if MerchantType.X appears, else null
- key_insight: one sentence, focus on the non-obvious part (e.g. "ESN must equal orderId in callback params, not txnId")
- Output ONLY the YAML. No explanation, no markdown.
"""


def _rank_to_golden_id(rank: int) -> str:
    return f"GT-{rank:03d}"


def _build_score_breakdown(cand: dict) -> str:
    bd = cand.get("breakdown", {})
    if not bd:
        return "  (no breakdown available)"
    lines = [f"  {k}: {v}" for k, v in bd.items()]
    return "\n".join(lines)


def _find_method_body(java_class: str, method_name: str, java_test_root: Path) -> Optional[str]:
    """Return the @Test method body for a given class+method, or None if not found."""
    rel_path = java_class.replace(".", "/") + ".java"
    java_file = java_test_root / rel_path
    if not java_file.exists():
        return None

    try:
        text = java_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    # Use chunk_test_file to extract — respects string-literal-aware brace counting
    import sys
    _platform = str(Path(__file__).resolve().parents[2])
    if _platform not in sys.path:
        sys.path.insert(0, _platform)

    from qacopilot.retrieval.chunk_builder import chunk_test_file

    if method_name == "(all methods)":
        chunks = chunk_test_file(text, str(java_file), service="golden")
        if not chunks:
            return None
        # Return first method body for (all methods) — extractor handles one at a time
        return chunks[0].method_body

    chunks = chunk_test_file(text, str(java_file), service="golden")
    matched = [c for c in chunks if c.method_name == method_name]
    if not matched:
        return None
    return matched[0].method_body


def _call_llm(prompt: str, llm_override: Optional[str]) -> str:
    from qacopilot.llm.phases import QA_PLAN_BASIC
    from qacopilot.llm.router import get_provider_for_phase

    llm = get_provider_for_phase(QA_PLAN_BASIC, llm_override=llm_override)
    resp = llm.complete(prompt, system=_SYSTEM_PROMPT, max_tokens=1024)
    return resp.text.strip()


def _parse_llm_yaml(raw: str) -> Optional[dict]:
    """Parse LLM output as YAML, stripping markdown fences and leading prose."""
    text = raw.strip()
    # Strip ```yaml ... ``` fences if LLM added them despite instructions
    text = re.sub(r"^```(?:yaml)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)

    # LLM sometimes adds prose before the YAML — find first YAML key line
    lines = text.splitlines()
    yaml_start = next(
        (i for i, l in enumerate(lines) if re.match(r"^[a-z_]+\s*:", l.strip())),
        0,
    )
    text = "\n".join(lines[yaml_start:])

    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        logger.warning("[behavioral] YAML parse failed: %s\nRaw:\n%s", exc, raw[:300])
        return None


def extract(
    pgp_root: Optional[Path] = None,
    knowledge_dir: Optional[Path] = None,
    rank_filter: Optional[int] = None,
    force: bool = False,
    llm_override: Optional[str] = None,
) -> dict:
    """Extract behavioral YAMLs for all approved golden test candidates.

    Args:
        pgp_root:       Override for pgp_automation java test root.
        knowledge_dir:  Override for knowledge/golden_tests/ dir.
        rank_filter:    If set, only process the candidate with this rank.
        force:          Overwrite existing behavioral YAML files.
        llm_override:   LLM provider override (claude|openai|gemini|ollama).

    Returns:
        Stats dict: extracted, skipped_exists, skipped_no_body, failed.
    """
    import sys
    _platform = str(Path(__file__).resolve().parents[2])
    if _platform not in sys.path:
        sys.path.insert(0, _platform)

    from qacopilot.core.config import get_platform_root, get_pgp_automation_java_test_root

    k_dir = knowledge_dir or (get_platform_root() / "knowledge" / "golden_tests")
    candidates_path = k_dir / "candidates_top50.yaml"
    if not candidates_path.exists():
        return {"error": f"candidates_top50.yaml not found at {candidates_path}"}

    behavioral_dir = k_dir / "behavioral"
    behavioral_dir.mkdir(parents=True, exist_ok=True)

    data = yaml.safe_load(candidates_path.read_text(encoding="utf-8"))
    candidates = [c for c in data.get("candidates", []) if c.get("review_status") == "approved"]

    if rank_filter is not None:
        candidates = [c for c in candidates if c.get("rank") == rank_filter]
        if not candidates:
            return {"error": f"No approved candidate with rank={rank_filter}"}

    try:
        java_test_root = pgp_root or get_pgp_automation_java_test_root()
    except Exception as exc:
        return {"error": f"Could not resolve pgp_automation test root: {exc}"}

    today = date.today().isoformat()
    stats = {"extracted": 0, "skipped_exists": 0, "skipped_no_body": 0, "failed": 0}

    for cand in candidates:
        rank = cand.get("rank", 0)
        java_class = cand.get("class", "")
        method_name = cand.get("method", "")
        domain = cand.get("domain", "")
        suite = cand.get("suite", "")
        golden_id = _rank_to_golden_id(rank)

        out_path = behavioral_dir / f"{golden_id}.yaml"

        if out_path.exists() and not force:
            logger.info("[behavioral] %s already exists — skipping (use --force to overwrite)", golden_id)
            stats["skipped_exists"] += 1
            continue

        method_body = _find_method_body(java_class, method_name, java_test_root)
        if not method_body:
            logger.warning("[behavioral] %s — method body not found (%s.%s)", golden_id, java_class, method_name)
            stats["skipped_no_body"] += 1
            continue

        prompt = _EXTRACTION_TEMPLATE.format(
            golden_id=golden_id,
            rank=rank,
            java_class=java_class,
            method_name=method_name,
            domain=domain,
            suite=suite,
            score_breakdown=_build_score_breakdown(cand),
            method_body=method_body[:3000],
            today=today,
        )

        try:
            raw = _call_llm(prompt, llm_override)
        except Exception as exc:
            logger.error("[behavioral] %s — LLM call failed: %s", golden_id, exc)
            stats["failed"] += 1
            continue

        parsed = _parse_llm_yaml(raw)
        if parsed is None:
            # Save raw output for debugging
            out_path.with_suffix(".raw.txt").write_text(raw, encoding="utf-8")
            logger.error("[behavioral] %s — YAML parse failed; raw saved to %s", golden_id, out_path.with_suffix(".raw.txt"))
            stats["failed"] += 1
            continue

        # Enforce required fields are present
        required = {"golden_id", "rank", "class", "method", "domain", "lifecycle_steps", "mandatory_assertions", "key_insight"}
        missing = required - set(parsed.keys())
        if missing:
            logger.warning("[behavioral] %s — LLM output missing fields: %s; saving anyway", golden_id, missing)

        out_path.write_text(yaml.dump(parsed, allow_unicode=True, sort_keys=False), encoding="utf-8")
        stats["extracted"] += 1
        logger.info("[behavioral] %s written → %s", golden_id, out_path.name)

    return stats
