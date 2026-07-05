"""Scans and loads all .md context files required before any AI generation."""
from __future__ import annotations

import functools
import logging
import re
import time
from pathlib import Path
from typing import List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

from .config import get_monorepo_root, get_pgp_automation_java_test_root, get_pgp_automation_root, get_platform_root, get_service_repo_path
from .service_skill import get_skill, skill_exists

PLATFORM_ROOT = get_platform_root()

# Local .claude/ inside QACopilot — preferred (standalone, no machine dependency).
# Falls back to ~/.claude/ if local doesn't exist.
CLAUDE_LOCAL = PLATFORM_ROOT / ".claude"
CLAUDE_GLOBAL = Path.home() / ".claude"

PG_TEST_COOKBOOK = PLATFORM_ROOT / "docs" / "PG_MerchantStatus_TestCookbook.md"

# Key Java framework API files injected into test-generation prompts.
# Paths are relative to pgp_automation/src/main/java/.
_JAVA_API_FILES = [
    "com/paytm/dto/PaymentDTO.java",
    "com/paytm/dto/OrderDTO.java",
    "com/paytm/dto/OrderFactory.java",
    "com/paytm/dto/GetPaymentStatusRequest/GetPaymentStatusDTO.java",
    "com/paytm/api/GetPaymentStatus.java",
    "com/paytm/api/TxnStatus.java",
    "com/paytm/appconstants/Constants.java",
    "com/paytm/pages/CashierPage.java",
    "com/paytm/base/test/PGPBaseTest.java",
    "com/paytm/LocalConfig.java",
]

# Framework API files from the autumn module (not in pgp_automation/src/main/java).
# Paths are relative to autumn/autumn/src/main/java/.
_AUTUMN_API_FILES = [
    "com/paytm/framework/api/BaseApi.java",
    "com/paytm/framework/api/BaseApiV2.java",
]

_JAVA_MAX_LINES_PER_FILE = 300


def _layer1_files() -> List[Path]:
    """Layer 1: Framework context only — conventions, patterns, user config.

    Priority order (highest signal first so they fit within the token budget):
      1. pgp-automation.mdc  — most actionable for Java test generation
      2. CLAUDE.md           — coding conventions
      3. resolution.md       — known fixes
      4. PROJECT_CONTEXT.md  — broader project context

    Deliberately excludes: cookbook (Layer 2), service memory (Layer 5), docs/*.md,
    Allure.md, CARDCheck.md (infrastructure/reporting docs — not useful for test generation).
    Used by load_framework_context() which is what test-generation agents call.
    """
    mono = get_monorepo_root()

    # pgp-automation.mdc first — highest signal for Java test generation.
    # Always use QACopilot/configs/ version — it is QACopilot-maintained and authoritative.
    # The pgp_automation/.cursor/rules/ version is a Cursor IDE file that can be edited
    # accidentally and is not under QACopilot governance.
    # Fall back to the monorepo path only if the configs/ file is missing.
    _configs_mdc = PLATFORM_ROOT / "configs" / "pgp-automation.mdc"
    mdc_path = (
        _configs_mdc
        if _configs_mdc.exists()
        else (
            mono / "pgp_automation" / ".cursor" / "rules" / "pgp-automation.mdc"
            if mono
            else _configs_mdc
        )
    )

    files: List[Path] = [
        mdc_path,
    ]
    # resolution.md intentionally excluded from _layer1_files():
    #   - Manually maintained historical fix log — not kept current in an autonomous system
    #   - Generic patterns (compile errors, assertion fixes) now live in memory/{service}.md
    #     "Known Bad Patterns" section, which IS auto-updated by MemoryAgent after each run.
    #   - resolution.md remains on disk as a human reference but is not injected into prompts.
    # CLAUDE.md (QACopilot + monorepo) intentionally excluded:
    #   - QACopilot/CLAUDE.md: human/IDE instructions (CLI, repo policy) — not for scaffold LLM
    #   - pg_automation/CLAUDE.md: module structure, build commands — moved to pgp-automation.mdc
    #     as compact "Project Context" section so it actually fits within the token budget.
    # PROJECT_CONTEXT.md intentionally excluded — helper classes and API client lists
    # moved to pgp-automation.mdc. Remaining sections were infrastructure noise.

    seen: set = set()
    unique: List[Path] = []
    for p in files:
        rp = p.resolve()
        if rp in seen:
            continue
        seen.add(rp)
        unique.append(p)
    return unique


def _priority_files() -> List[Path]:
    """Full priority file list for load_context() (general-purpose blob).

    Includes cookbook so it appears early before scan-dir files.
    Test-generation agents should use load_framework_context() instead.
    """
    return [PG_TEST_COOKBOOK] + _layer1_files()


def _scan_dirs() -> List[Path]:
    """Scan dirs for load_context() general-purpose blob.

    Includes memory/ and docs/ for wide coverage (used by memory_agent, etc.).
    Test-generation agents use load_framework_context() which skips these.
    """
    dirs = [
        PLATFORM_ROOT / "memory",
        PLATFORM_ROOT / "docs",
        CLAUDE_LOCAL if CLAUDE_LOCAL.exists() else CLAUDE_GLOBAL,
    ]
    mono = get_monorepo_root()
    if mono:
        dirs.extend([mono / "memory", mono / "docs"])
    return dirs


def load_context(extra_files: List[Path] | None = None) -> str:
    """Return concatenated content of all context files."""
    sections: List[Tuple[str, str]] = []
    seen: set = set()

    def _add(path: Path) -> None:
        rp = path.resolve()
        if rp in seen:
            return
        seen.add(rp)
        if path.exists():
            sections.append((str(path), path.read_text(encoding="utf-8", errors="ignore")))

    for path in _priority_files():
        _add(path)

    for scan_dir in _scan_dirs():
        if not scan_dir.exists():
            continue
        for md in sorted(scan_dir.rglob("*.md")):
            _add(md)

    if extra_files:
        for path in extra_files:
            _add(path)

    parts = []
    for label, content in sections:
        parts.append(f"=== FILE: {label} ===\n{content}\n")

    return "\n".join(parts)


# Files in .claude/ that are relevant to Java test generation.
# Everything else (SDK docs, skill guides, release notes, language tutorials)
# is pure noise for this use case — skip them to avoid reading 136 files for nothing.
# NOTE: "CLAUDE.md" intentionally excluded — rglob picks up plugin/superpowers CLAUDE.md
# files (e.g. .claude/plugins/superpowers/CLAUDE.md) which are irrelevant to test generation.
# QACopilot/CLAUDE.md and pg_automation/CLAUDE.md are loaded via _layer1_files() instead.
_CLAUDE_DIR_ALLOWLIST: Set[str] = {
    "pgp-automation.mdc",
    "git-rules.md",
    "MEMORY.md",
    # "resolution.md" intentionally excluded — manually maintained historical log;
    # replaced by memory/{service}.md "Known Bad Patterns" (auto-updated by MemoryAgent)
}

# Process-level cache for framework context — files don't change mid-run.
# TTL = 120s so stale edits during long sessions are picked up.
_FW_CACHE: dict = {}
_FW_CACHE_TTL = 120  # seconds


def load_framework_context() -> str:
    """Layer 1 only: framework conventions, TestNG patterns, and user config.

    Priority order (highest-signal first so mdc fits within the 2k-token budget):
      pgp-automation.mdc → CLAUDE.md → resolution.md → PROJECT_CONTEXT.md → …

    Optimization (OPT-FW-1): only reads allowlisted files from .claude/ directory.
    Previously loaded 136 files (1.19 MB) but used only 8 000 chars after budget
    truncation — including SDK release notes, language guides, and skill docs that
    have zero relevance to Java test generation.

    Optimization (OPT-FW-2): process-level 120 s TTL cache — framework files are
    stable during a run; reading them fresh per LLM call is pure I/O waste.

    Deliberately excludes cookbook (Layer 2), service memory (Layer 5), docs/*.md.
    """
    now = time.monotonic()
    cached = _FW_CACHE.get("fw")
    if cached and (now - cached["ts"]) < _FW_CACHE_TTL:
        return cached["text"]

    sections: List[Tuple[str, str]] = []
    seen: set = set()

    def _add(path: Path) -> None:
        rp = path.resolve()
        if rp in seen:
            return
        seen.add(rp)
        if path.exists():
            sections.append((str(path), path.read_text(encoding="utf-8", errors="ignore")))

    for path in _layer1_files():
        _add(path)

    # Only load allowlisted files from .claude/ — skip SDK docs, skills, tutorials
    user_dir = CLAUDE_LOCAL if CLAUDE_LOCAL.exists() else CLAUDE_GLOBAL
    loaded_claude = 0
    skipped_claude = 0
    if user_dir.exists():
        for md in sorted(user_dir.rglob("*.md")):
            if md.name in _CLAUDE_DIR_ALLOWLIST:
                _add(md)
                loaded_claude += 1
            else:
                skipped_claude += 1

    if skipped_claude:
        logger.debug(
            "[fw_context] .claude/ filter: loaded=%d skipped=%d (irrelevant SDK/skill docs)",
            loaded_claude, skipped_claude,
        )

    parts = []
    for label, content in sections:
        parts.append(f"=== FILE: {label} ===\n{content}\n")
    result = "\n".join(parts)

    _FW_CACHE["fw"] = {"text": result, "ts": now}
    logger.debug(
        "[fw_context] built: %d chars across %d files (cache miss)",
        len(result), len(sections),
    )
    return result


def load_service_memory(service: str) -> str:
    memory_path = PLATFORM_ROOT / "memory" / f"{service}.md"
    if not memory_path.exists():
        return ""
    return memory_path.read_text(encoding="utf-8", errors="ignore")


# ── S4: Memory section ordering (shared by QA plan + scaffold) ────────────────
# Priority order: highest-signal sections first so budget truncation (if any)
# always cuts from the least-important end.
_MEMORY_SECTION_ORDER: List[str] = [
    "Known Good Patterns",
    "Known Bad Patterns",
    "Open Observations",
]
_MEM_H2_SPLIT_RE = re.compile(r"(?=^## )", re.MULTILINE)


def reorder_memory_sections(memory_text: str) -> str:
    """Reorder ## sections in a service memory file by signal priority.

    Order: Known Good Patterns → Known Bad Patterns → Open Observations → rest.
    Sections not in the priority list are appended last in original order.
    Preamble (text before first ## section) is always kept at the top.
    Returns original text unchanged if fewer than 2 ## sections exist.

    Used by both PromptBuilder (QA plan, Phase 5) and ImplPromptPrefix
    (scaffold, Phase 6) so truncation always cuts the least-critical end.
    """
    parts = _MEM_H2_SPLIT_RE.split(memory_text)
    preamble = ""
    section_blocks: List[str] = []
    for p in parts:
        if p.startswith("## "):
            section_blocks.append(p)
        elif p.strip():
            preamble = p

    if not section_blocks:
        return memory_text

    def _rank(block: str) -> int:
        first_line = block.split("\n", 1)[0][3:].strip()  # strip "## "
        for i, name in enumerate(_MEMORY_SECTION_ORDER):
            if name.lower() in first_line.lower():
                return i
        return len(_MEMORY_SECTION_ORDER)  # unknown → append last

    section_blocks.sort(key=_rank)
    return (preamble + "".join(section_blocks)).strip()


def load_business_invariants(service: str) -> str:
    """Load and format P0/P1 business invariants for a service.

    Reads ``skills/services/{service}/business_invariants.yaml`` and returns
    a compact LLM-readable block listing every P0 then P1 invariant with its
    rule, bad_pattern (if any), and good_pattern (if any).

    Returns "" when the file is missing, unreadable, or has no invariants.
    Never raises — errors are logged and silently swallowed.

    ES OFF path uses this directly. ES ON path retrieves invariant chunks from
    the ES index; this function is the fallback for when ES is unavailable.
    """
    try:
        return _load_invariants_inner(service)
    except Exception as exc:
        logger.warning("[invariants:%s] failed to load — skipping: %s", service, exc)
        return ""


def _load_invariants_inner(service: str) -> str:
    import yaml as _yaml

    path = get_skill(service)._dir / "business_invariants.yaml"
    if not path.exists():
        return ""

    data = _yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    invariants = data.get("invariants") or []
    if not invariants:
        return ""

    # Separate by severity; P0 first, then P1 — P2 skipped (too edge-case for QA plan)
    p0 = [inv for inv in invariants if (inv.get("severity") or "").upper() == "P0"]
    p1 = [inv for inv in invariants if (inv.get("severity") or "").upper() == "P1"]

    lines: List[str] = [
        f"### BUSINESS INVARIANTS — {service.upper()} (MUST hold in every generated test)",
        "These are non-negotiable rules. Violating any P0 invariant makes the test INVALID.\n",
    ]

    def _fmt(inv: dict) -> str:
        parts = [f"**[{inv.get('id', '?')}]** {inv.get('rule', '').strip()}"]
        if inv.get("bad_pattern"):
            bad = str(inv["bad_pattern"]).strip()
            parts.append(f"  ❌ BAD:  `{bad}`" if "\n" not in bad else f"  ❌ BAD:\n```java\n{bad}\n```")
        if inv.get("good_pattern"):
            good = str(inv["good_pattern"]).strip()
            parts.append(f"  ✅ GOOD: `{good}`" if "\n" not in good else f"  ✅ GOOD:\n```java\n{good}\n```")
        return "\n".join(parts)

    if p0:
        lines.append("#### P0 — Required in every test")
        for inv in p0:
            lines.append(_fmt(inv))
            lines.append("")

    if p1:
        lines.append("#### P1 — Required in happy-path and callback tests")
        for inv in p1:
            lines.append(_fmt(inv))
            lines.append("")

    logger.debug(
        "[invariants:%s] loaded %d P0 + %d P1 invariants from %s",
        service, len(p0), len(p1), path.name,
    )
    return "\n".join(lines).strip()


def load_cookbook(service: Optional[str] = None) -> str:
    """Return the cookbook for the given service (or the legacy merchant-status cookbook).

    When *service* is provided and a skill directory exists for it, the cookbook
    from ``skills/services/{service}/cookbook.md`` is returned, with
    ``paymode-cookbook.md`` appended when present (paymode-specific Java code patterns).

    If the service has no skill directory, returns an empty string rather than
    falling back to the merchant-status cookbook — injecting the wrong service's
    patterns is worse than injecting nothing.

    When called with no *service*, falls back to the legacy PG_TEST_COOKBOOK so
    existing no-service callers keep working.
    """
    if service:
        skill = get_skill(service)
        cb = skill.cookbook()
        paymode_cb = skill.paymode_cookbook()
        combined = "\n\n".join(part for part in (cb, paymode_cb) if part)
        if combined:
            return combined
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "No skill cookbook found for service '%s' — test generation will use generic patterns only",
            service,
        )
        return ""
    if not PG_TEST_COOKBOOK.exists():
        return ""
    return PG_TEST_COOKBOOK.read_text(encoding="utf-8", errors="ignore")


_IMPL_COOKBOOK_MAX_CHARS = 12000  # impl prompts only — full cookbook stays for QA plan


# ── Gap 4: Cookbook section filtering ─────────────────────────────────────────
#
# Large conditional sections (e.g. NET BANKING, ICICI CORP NB QUICK CHECKOUT)
# are only included when their trigger keywords appear in the issue+diff corpus.
# Small sections (< _COOKBOOK_FILTER_MIN_LINES) are always included.
# Unknown large sections (not in _COOKBOOK_SECTION_TRIGGERS) are always included — safe default.
# If nothing gets filtered, returns the original text unchanged.
#
# This prevents the LLM from hallucinating NB-specific assertions on a UPI ticket.

_COOKBOOK_FILTER_MIN_LINES = 60  # sections with fewer lines are never filtered

_H2_SPLIT_RE = re.compile(r"(?=^## )", re.MULTILINE)

# Maps a substring of the section header (uppercase) → keyword set that triggers inclusion.
# Add entries here when new large conditional sections appear in any service's cookbook.
_COOKBOOK_SECTION_TRIGGERS: dict = {
    "NET BANKING":               frozenset({"nb", "net banking", "netbanking", "net-banking", "icici nb", "hdfc nb"}),
    "ICICI CORP NB QUICK CHECKOUT": frozenset({"qc", "quickcheckout", "quick checkout", "fedid", "corp nb", "corp checkout"}),
    "CREDIT CARD":               frozenset({"cc", "credit card", "credit card payment", "cc txn", "visa credit", "mastercard credit"}),
    "DEBIT CARD":                frozenset({"dc", "debit card", "debit card payment", "dc txn", "rupay debit", "visa debit"}),
    "EMI":                       frozenset({"emi", "equated monthly", "tenure", "installment", "no cost emi"}),
    "UPI INTENT":                frozenset({"upi intent", "intent", "deep link", "deeplink"}),
    "UPI":                       frozenset({"upi", "vpa", "static qr", "upi psp", "upi payment", "collect request"}),
    "POSTPAID":                  frozenset({"postpaid", "bnpl", "buy now pay later", "paytm postpaid"}),
    "WALLET":                    frozenset({"wallet", "paytm wallet", "ppbl wallet"}),
    "HYBRID":                    frozenset({"hybrid", "pure hybrid", "split payment", "partial wallet", "wallet split", "addnpay", "add n pay", "add-n-pay"}),
    "SAVED CARD":                frozenset({"saved card", "tokenized", "token card", "rbi token"}),
    "SUBVENTION":                frozenset({"subvention", "zero cost emi", "no cost emi", "low cost emi", "emi subvention", "item based emi", "amount based emi"}),
    "ADDNPAY":                   frozenset({"addnpay", "add n pay", "add-n-pay", "wallet split", "wallet + card", "split pay"}),
}


def _parse_h2_sections(text: str) -> list:
    """Split cookbook text at top-level '## ' boundaries.

    Returns list of (header, full_content) tuples.
    First element has header '__preamble__' for text before the first ## section.
    """
    parts = _H2_SPLIT_RE.split(text)
    result = []
    for part in parts:
        if not part.strip():
            continue
        if part.startswith("## "):
            # Extract header: first line after "## "
            first_line = part.split("\n", 1)[0]
            header = first_line[3:].strip()  # strip "## "
            result.append((header, part))
        else:
            result.append(("__preamble__", part))
    return result


def load_cookbook_filtered(service: Optional[str] = None, keyword_corpus: str = "") -> str:
    """Return cookbook text with large irrelevant sections filtered out.

    Behaves identically to load_cookbook() when:
      - No large sections exist (short cookbook)
      - keyword_corpus is empty (no signal to filter on)
      - A parse/IO error occurs (safe fallback)
      - No sections were actually filtered

    Large sections (≥ _COOKBOOK_FILTER_MIN_LINES lines) that appear in
    _COOKBOOK_SECTION_TRIGGERS are only included when at least one of their
    trigger keywords appears in keyword_corpus (case-insensitive).

    Logs a summary line showing how many lines were saved.
    """
    try:
        return _load_cookbook_filtered_inner(service, keyword_corpus)
    except Exception as exc:
        logger.warning("[cookbook_filter] error during filtering — returning full cookbook: %s", exc)
        return load_cookbook(service)


def _load_cookbook_filtered_inner(service: Optional[str], keyword_corpus: str) -> str:
    full_text = load_cookbook(service)
    if not full_text:
        return full_text

    # Nothing to filter against
    if not keyword_corpus.strip():
        return full_text

    sections = _parse_h2_sections(full_text)

    # Check whether any filtering is even possible
    large_sections = [
        (h, c) for h, c in sections
        if h != "__preamble__" and c.count("\n") >= _COOKBOOK_FILTER_MIN_LINES
    ]
    if not large_sections:
        return full_text  # all sections are small — nothing to filter

    corpus_lower = keyword_corpus.lower()
    result_parts: list = []
    skipped_headers: list = []
    saved_lines = 0

    for header, content in sections:
        if header == "__preamble__":
            result_parts.append(content)
            continue

        line_count = content.count("\n")

        # Small sections always included
        if line_count < _COOKBOOK_FILTER_MIN_LINES:
            result_parts.append(content)
            continue

        # Large section: look for a matching trigger
        header_upper = header.upper()
        matched_keywords: Optional[frozenset] = None
        for trigger_substr, kw_set in _COOKBOOK_SECTION_TRIGGERS.items():
            if trigger_substr in header_upper:
                matched_keywords = kw_set
                break

        if matched_keywords is None:
            # Unknown large section — always include (safe)
            result_parts.append(content)
            continue

        if any(kw in corpus_lower for kw in matched_keywords):
            # Trigger fired — include
            result_parts.append(content)
        else:
            # Trigger not fired — skip
            skipped_headers.append(header)
            saved_lines += line_count

    if not skipped_headers:
        return full_text  # nothing was filtered — return original unchanged

    filtered_text = "".join(result_parts)
    logger.info(
        "[cookbook_filter] service=%s skipped_sections=%s saved_lines=~%d "
        "(%.0f%% of original %d lines)",
        service,
        skipped_headers,
        saved_lines,
        100.0 * saved_lines / max(1, full_text.count("\n")),
        full_text.count("\n"),
    )
    return filtered_text


def load_diff_hints_for_ticket(
    ticket_id: str,
    run_id: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """
    Best-effort diff text + changed files for example mining / impl prefix.

    Reads ``outputs/runs/<run_id>/diff.json`` when *run_id* is set, else the newest
    run directory for *ticket_id*.
    """
    import json

    from .run_state import RUNS_DIR, load_artifact

    def _from_artifact(art: dict) -> Tuple[str, List[str]]:
        if not art:
            return "", []
        diff = (art.get("full_diff") or "")[:8000]
        files = list(art.get("changed_files") or [])
        return diff, files

    if run_id:
        return _from_artifact(load_artifact(run_id, "diff") or {})

    if not RUNS_DIR.is_dir():
        return "", []
    candidates = sorted(RUNS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    for run_dir in candidates:
        if not run_dir.is_dir():
            continue
        meta_path = run_dir / "run_meta.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("ticket_id") != ticket_id:
            continue
        diff_path = run_dir / "diff.json"
        if diff_path.exists():
            try:
                art = json.loads(diff_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                art = {}
            return _from_artifact(art)
    return "", []


def load_impl_cookbook(service: Optional[str] = None) -> str:
    """
    Cookbook text for test *implementation* prompts.

    Prefers ``runtime-cheat-sheet.md`` when present (smaller, human-curated).
    Otherwise uses full ``cookbook.md`` capped at ``_IMPL_COOKBOOK_MAX_CHARS``.
    """
    if not service:
        return load_cookbook(service=None)[:_IMPL_COOKBOOK_MAX_CHARS]
    skill = get_skill(service)
    sheet = skill.runtime_cheat_sheet()
    if sheet.strip():
        return sheet
    full = skill.cookbook()
    if not full:
        return ""
    if len(full) > _IMPL_COOKBOOK_MAX_CHARS:
        return full[:_IMPL_COOKBOOK_MAX_CHARS] + "\n... (cookbook truncated for impl prompt)"
    return full


def load_java_api_sources(
    service: Optional[str] = None,
    pgp_root: Optional[Path] = None,
    *,
    tier: str = "full",
    compile_error: str = "",
    diff_text: str = "",
    changed_files: Optional[List[str]] = None,
    signatures_only: bool = False,
) -> str:
    """Return Java API source files for injection into test-generation prompts.

    When *service* is given and a skill directory exists for it, loads files
    listed in ``skills/services/{service}/java-api-index.yaml`` via
    ``ServiceSkill.load_java_api_sources()``.

    Falls back to the legacy hardcoded ``_JAVA_API_FILES`` list so existing
    callers keep working without changes.

    Only injected into test-generation prompts (test_impl_agent, context_test_agent).
    NOT part of load_context() — avoids bloating diff/memory/QA-plan prompts.
    """
    try:
        from ..core.config import get_automation_repo_config

        cfg = get_automation_repo_config(service)
        root = pgp_root or cfg.root
        java_src = cfg.java_main_root if pgp_root is None else (pgp_root / "src" / "main" / "java")
        autumn_src = cfg.autumn_java_root
    except (FileNotFoundError, RuntimeError):
        return "(automation repo root not configured — Java API sources unavailable)"

    if not java_src.exists():
        return "(automation src/main/java not found — Java API sources unavailable)"

    if service and skill_exists(service):
        autumn_src_resolved = autumn_src if autumn_src and autumn_src.exists() else None
        from .java_api_tier import ApiTier

        api_tier: ApiTier = tier if tier in ("minimal", "full", "repair") else "full"  # type: ignore[assignment]

        # Phase 1: for repair tier, attempt retrieval-based symbol resolution first
        if api_tier == "repair" and compile_error:
            try:
                from ..retrieval.config import RetrievalConfig
                from ..retrieval import retriever as _ret
                if RetrievalConfig.is_enabled_for("java_api"):
                    retrieved = _ret.get_java_api_for_symbols(
                        compile_errors=compile_error.splitlines()[:20],
                        service=service,
                        timeout_ms=400,
                    )
                    if retrieved:
                        lines = [
                            "### RETRIEVED API CONTRACTS (compile-error symbol resolution)\n"
                            "Use ONLY the methods listed below — they exist in the classpath.\n"
                        ]
                        for hit in retrieved[:8]:
                            sig = hit.get("method_signature", "")
                            desc = hit.get("description", "")
                            imp = ", ".join(hit.get("imports_required", []))
                            lines.append(f"  {sig}\n    // {desc}\n    // import: {imp}\n")
                        return "\n".join(lines)
            except Exception:
                pass  # fall through to existing tier logic

        return get_skill(service).load_java_api_sources(
            pgp_java_src=java_src,
            autumn_java_src=autumn_src_resolved,
            tier=api_tier,
            compile_error=compile_error,
            diff_text=diff_text,
            changed_files=changed_files,
            signatures_only=signatures_only,
        )

    # Legacy fallback — hardcoded file list (merchant-status specific).
    def _read_file(base: Path, rel: str) -> str:
        path = base / rel
        if not path.exists():
            return f"=== {rel} === (file not found)\n"
        source = path.read_text(encoding="utf-8", errors="ignore")
        if signatures_only:
            from .java_signature_extractor import extract_public_signatures
            content = extract_public_signatures(source)
            return f"=== {rel} ===\n{content}\n"
        lines = source.splitlines()
        excerpt = "\n".join(lines[:_JAVA_MAX_LINES_PER_FILE])
        note = (
            f"  ... ({len(lines) - _JAVA_MAX_LINES_PER_FILE} more lines truncated)"
            if len(lines) > _JAVA_MAX_LINES_PER_FILE
            else ""
        )
        return f"=== {rel} ===\n{excerpt}{note}\n"

    parts: List[str] = []
    for rel in _JAVA_API_FILES:
        parts.append(_read_file(java_src, rel))

    autumn_src = root.parent / "autumn" / "autumn" / "src" / "main" / "java"
    if autumn_src.exists():
        for rel in _AUTUMN_API_FILES:
            parts.append(_read_file(autumn_src, rel))

    return "\n".join(parts)


_MINE_MAX_FILES = 3
_MINE_MAX_FILES_DIFF = 5  # when diff/changed-files hints present (more files allowed; diff score focuses selection)
_MINE_MAX_METHODS_PER_FILE = 5  # increased from 3 — compression makes each method ~50% smaller
_MINE_MAX_METHOD_LINES = 100   # hard cap per raw method body before compression

# Noise lines in @Test method bodies — guaranteed zero QA signal.
# Compiled once at module level; applied by _compress_test_method().
_NOISE_LINE = re.compile(
    r"""^\s*(?:
        (?:log(?:ger)?|LOG)\s*\.     # logger.info / log.debug / LOG.warn / LOG.error
        | System\.out\.              # System.out.println
        | //                         # single-line comment
        | /\*                        # block comment open  /* ... */
        | \*(?!/)                    # block comment body lines  * foo  (but not closing */)
    )""",
    re.VERBOSE,
)

_DIFF_TOKEN_NOISE = frozenset({
    "public", "private", "static", "final", "class", "void", "return", "import",
    "throws", "extends", "implements", "package", "null", "true", "false", "this",
    "String", "Integer", "Boolean", "Override", "Exception", "Object", "List",
    "Map", "Set", "Logger", "INFO", "DEBUG",
})


def _diff_corpus_hints(
    diff_text: str,
    changed_files: Optional[List[str]],
) -> Tuple[Set[str], Set[str]]:
    """
    Extract identifier tokens from git diff (+ lines weighted; context lines lighter)
    and Java class stems from changed file paths.
    """
    tokens: Set[str] = set()
    dt = (diff_text or "")[:800_000]
    for line in dt.splitlines():
        if line.startswith("+++ ") or line.startswith("--- ") or line.startswith("@@"):
            continue
        payload = ""
        if line.startswith("+") and not line.startswith("+++"):
            payload = line[1:]
        elif line.startswith(" ") and len(line) > 1:
            payload = line[1:]
        if not payload.strip():
            continue
        for m in re.finditer(r"\b[A-Za-z_][A-Za-z0-9_]{4,}\b", payload):
            tok = m.group(0)
            if tok in _DIFF_TOKEN_NOISE:
                continue
            tokens.add(tok)

    stems: Set[str] = set()
    if changed_files:
        for cf in changed_files:
            p = Path(cf.replace("\\", "/"))
            if p.suffix.lower() == ".java":
                stems.add(p.stem)
    return tokens, stems


def _diff_overlap_boost(java_file: Path, tokens: Set[str], stems: Set[str]) -> int:
    if not tokens and not stems:
        return 0
    try:
        text = java_file.read_text(encoding="utf-8", errors="ignore")[:24_000]
    except OSError:
        return 0
    tl = text  # case-sensitive Java identifiers often mixed-case
    boost = 0
    for stem in stems:
        if stem and stem in tl:
            boost += 10
    if tokens:
        hits = sum(1 for tok in tokens if tok in tl)
        boost += min(hits, 12)
    return boost


def _compress_test_method(body: str) -> str:
    """Strip guaranteed-noise lines from a raw @Test method body.

    Analogous to _compact_diff() for diff lines — removes zero-signal content
    while keeping every line that has QA-planning value.

    Drops:
      - Blank lines
      - logger / log / LOG calls  (logger.info, log.debug, LOG.warn …)
      - System.out.println
      - Single-line comments (//)
      - Block comment lines (/* and * but not closing */)

    Keeps (untouched):
      - All annotations (@Test, @Feature, @Step, @DataProvider …)
      - Method signature
      - Object construction and field setters (new X(), .setField(), .addX())
      - API execution calls (.execute(), .getResponse(), .hit())
      - Assertions (Assert.*, assertThat, .then(), .statusCode(), .body())
      - Control-flow (try/catch/if/for — these convey intent)
      - Variable declarations that use API classes or response data

    Typical result: 40-55% size reduction with zero loss of QA-relevant information.
    This lets 2x more examples fit inside the same token budget, giving the LLM
    wider style coverage without the noise it would ignore anyway.
    """
    result = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue  # blank line
        if _NOISE_LINE.match(stripped):
            continue  # logger / comment / System.out
        result.append(line)
    return "\n".join(result)


def _extract_method_bodies(lines: List[str], max_methods: int = _MINE_MAX_METHODS_PER_FILE) -> List[str]:
    """Extract complete @Test method bodies from a Java file using brace-counting.

    Returns up to *max_methods* complete method strings (annotations + signature + body).
    Methods longer than _MINE_MAX_METHOD_LINES lines are capped with a tail note.
    Each body is passed through _compress_test_method() to strip noise before returning.
    """
    methods: List[str] = []
    i = 0
    while i < len(lines) and len(methods) < max_methods:
        line = lines[i]
        # Detect @Test (possibly preceded by @Feature on the line before)
        if "@Test" in line or (
            "@Feature" in line
            and i + 1 < len(lines)
            and "@Test" in lines[i + 1]
        ):
            # Walk back to collect the full annotation block
            start = i
            while start > 0 and lines[start - 1].strip().startswith("@"):
                start -= 1
            # Walk forward with brace-counting to find method close
            brace_count = 0
            entered = False
            end = i
            while end < len(lines):
                brace_count += lines[end].count("{") - lines[end].count("}")
                if brace_count > 0:
                    entered = True
                if entered and brace_count <= 0:
                    break
                if brace_count < 0:
                    break
                end += 1
            block_lines = lines[start : end + 1]
            block = "\n".join(block_lines)
            if "void " in block and "{" in block:
                if len(block_lines) > _MINE_MAX_METHOD_LINES:
                    capped = "\n".join(block_lines[:_MINE_MAX_METHOD_LINES])
                    block = capped + f"\n  // ... ({len(block_lines) - _MINE_MAX_METHOD_LINES} more lines)"
                methods.append(_compress_test_method(block.strip()))
            i = end + 1
        else:
            i += 1
    return methods


def mine_test_examples(
    service: str,
    pgp_root: Optional[Path] = None,
    diff_text: str = "",
    changed_files: Optional[List[str]] = None,
) -> str:
    """Return compressed @Test method bodies from existing pgp_automation test files.

    Extracts up to _MINE_MAX_METHODS_PER_FILE complete method bodies per file
    (brace-counted, never cut mid-method) from up to N Java files.
    Each extracted body is passed through _compress_test_method() which strips
    blank lines, logger calls, and comments — typically 40-55% size reduction
    with zero loss of QA-relevant patterns (API usage, setters, assertions).

    Compression lets 2x more diverse examples fit in the same token budget,
    giving the LLM wider coverage of existing test patterns without the noise
    it would ignore anyway.

    File selection ranking:
      1. Base score from java-api-index / service-key filename & snippet heuristics (0–2).
      2. **Diff-aware boost** when *diff_text* / *changed_files* supplied:
         overlap with identifiers from diff hunks (+lines) and stems from changed paths.

    Within each selected file, methods are ranked by flow-keyword overlap from flows.md.
    """
    try:
        test_root = get_pgp_automation_java_test_root(service)
    except (FileNotFoundError, RuntimeError):
        return "(pgp_automation test root not configured — examples unavailable)"
    if not test_root.exists():
        return "(pgp_automation test directory not found — examples unavailable)"

    # Build API class names from java-api-index for scoring
    api_names: List[str] = []
    if skill_exists(service):
        idx = get_skill(service).java_api_index()
        for section in ("api_classes", "helper_classes"):
            for rel in idx.get(section, []):
                stem = Path(rel).stem
                if stem:
                    api_names.append(stem)

    # Build flow keywords from flows.md for method-level ranking
    flow_keywords: List[str] = []
    if skill_exists(service):
        flows_text = get_skill(service).flows()
        if flows_text:
            import re as _re
            # Extract capitalised words and method-name-like tokens from flows doc
            flow_keywords = [w.lower() for w in _re.findall(r"\b[A-Z][a-zA-Z]{3,}\b", flows_text)]
            flow_keywords = list(dict.fromkeys(flow_keywords))[:30]  # dedup, cap

    service_key = service.lower().replace("-", "").replace("_", "")

    diff_tokens, path_stems = _diff_corpus_hints(diff_text, changed_files)
    has_diff_signal = bool(diff_text and diff_text.strip()) or bool(changed_files)
    max_files = _MINE_MAX_FILES_DIFF if has_diff_signal else _MINE_MAX_FILES

    def _base_score(java_file: Path) -> int:
        name = java_file.stem.lower()
        if any(api.lower() in name for api in api_names):
            return 2
        if service_key in name:
            return 1
        try:
            snippet = java_file.read_text(encoding="utf-8", errors="ignore")[:500].lower()
        except OSError:
            return -1
        if any(api.lower() in snippet for api in api_names):
            return 1
        if service_key in snippet:
            return 0
        return -1

    def _rank_score(java_file: Path) -> Optional[int]:
        base = _base_score(java_file)
        boost = _diff_overlap_boost(java_file, diff_tokens, path_stems)
        effective = base
        if base < 0:
            if boost >= 8:
                effective = 0
            else:
                return None
        return effective * 120 + min(boost, 80)

    ranked_pairs: List[tuple[int, Path]] = []
    for jf in sorted(test_root.rglob("*.java")):
        rs = _rank_score(jf)
        if rs is not None:
            ranked_pairs.append((rs, jf))
    ranked_pairs.sort(key=lambda t: (-t[0], str(t[1])))
    if ranked_pairs:
        logger.debug(
            "mine_test_examples [%s] top-%d: %s",
            service,
            min(5, len(ranked_pairs)),
            [(f.name, sc) for sc, f in ranked_pairs[:5]],
        )
    candidates = [f for _, f in ranked_pairs[:max_files]]

    if not candidates:
        return f"(no existing test examples found for service '{service}')"

    # Method-boundary-aware budget: never cut mid-method.
    # We track remaining chars and stop adding methods before overflow.
    # Avoids the "arbitrary [:N] string truncation" problem that previously
    # cut the last method at an arbitrary point, producing broken Java snippets.
    _MINE_EXAMPLES_MAX_CHARS = 5000  # ≈ 1250 tokens — aligns with prompt_builder budget (1500 tok)
    parts: List[str] = []
    budget_remaining = _MINE_EXAMPLES_MAX_CHARS

    for java_file in candidates:
        if budget_remaining <= 0:
            break
        try:
            lines = java_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue

        bodies = _extract_method_bodies(lines)
        if not bodies:
            continue

        # Rank by flow-keyword + diff-token overlap
        def _method_score(body: str) -> int:
            bl = body.lower()
            score_m = sum(1 for kw in flow_keywords if kw in bl)
            if diff_tokens:
                score_m += sum(1 for tok in diff_tokens if tok in body)
            return score_m

        bodies.sort(key=_method_score, reverse=True)

        try:
            label = str(java_file.relative_to(test_root.parent.parent.parent))
        except ValueError:
            label = java_file.name

        # Select methods that fit in remaining budget (complete, never mid-cut).
        # If the very first method already exceeds the remaining budget (unusually
        # large method body), include a hard-truncated version rather than returning
        # nothing — a partial method is better than an empty examples section.
        selected: List[str] = []
        for body in bodies:
            if len(body) <= budget_remaining:
                selected.append(body)
                budget_remaining -= len(body)
            elif not selected and not parts:
                # First method of first file is huge — truncate to avoid empty output
                selected.append(
                    body[:budget_remaining] + "\n  // ... (method body truncated — exceeds budget)"
                )
                budget_remaining = 0
                break
            # else: skip — never cut a subsequent method mid-body

        if selected:
            parts.append(f"=== {label} ===\n" + "\n\n".join(selected) + "\n")

    return "\n".join(parts)


# ── Filters for changed service file loading ──────────────────────────────────
# Only load production Java from the actual service repo — skip test scaffolding,
# build files, and config (same logic as _file_priority but as a hard filter).
_SVC_SKIP_PATHS = re.compile(
    r"src/test/|/test/|Test\.java$|Tests\.java$|"
    r"\.xml$|\.yaml$|\.yml$|\.properties$|pom\.xml$|"
    r"\.md$|\.txt$|\.json$"
)

# Curated key-files index inside each service skill directory.
# Lists files from the microservice repo that are always loaded into scaffold context
# even when they were NOT modified in the current diff.
_SVC_REPO_INDEX_FILENAME = "service-repo-index.yaml"


def _load_key_files_from_yaml(service: str) -> List[str]:
    """Return key_files list from skills/services/{service}/service-repo-index.yaml.

    Returns [] if the skill doesn't exist, the file is missing, or parsing fails.
    """
    if not skill_exists(service):
        return []
    try:
        import yaml as _yaml
        index_path = get_skill(service)._dir / _SVC_REPO_INDEX_FILENAME
        if not index_path.exists():
            return []
        data = _yaml.safe_load(index_path.read_text(encoding="utf-8", errors="ignore")) or {}
        return [str(p) for p in data.get("key_files", [])]
    except Exception as exc:
        logger.debug("[service_ctx] service-repo-index.yaml parse error for %s: %s", service, exc)
        return []


def load_changed_service_files(
    service: str,
    changed_files: List[str],
    *,
    per_file_chars: int = 1500,
    total_chars: int = 6000,
) -> str:
    """Load public API signatures of changed files from the actual service repo.

    This fills the gap that java_api cannot: java_api contains the *automation
    framework* wrapper classes (pgp_automation/src/main/java).  But when the
    underlying microservice changes — new fields, new endpoints, changed response
    shapes — the LLM has no visibility into those changes.

    This function reads the *actual* service repo (~/pgRepos/<service>) for each
    file listed in the diff's changed_files, extracts only the public API surface
    (class declarations, field definitions, method signatures — bodies stripped),
    and returns a compact context block.

    Why signatures only:
      - Full service file bodies are irrelevant (Spring internals, DB calls, caching)
      - Signatures give: new field names, method params, return types, enum values
      - extract_public_signatures() reduces each file to ~25% of original size

    File selection:
      - Only production Java (no test files, no config, no XML)
      - Sorted by _file_priority() — API/Controller first, then DTO, then Service
      - File-boundary-aware budget (never cuts mid-file)

    Budget: per_file_chars=1500 each, total_chars=6000 (~1500 tokens).
    Graceful degradation: returns "" if repo not found or no Java files changed.

    Critical instruction in prompt header tells LLM:
      "DO NOT import these classes — use automation wrappers (java_api section)."
    """
    if not changed_files:
        return ""

    repo_path = get_service_repo_path(service)
    if not repo_path.exists():
        logger.debug(
            "[service_ctx] repo not found for '%s' at %s — skipping service file context",
            service, repo_path,
        )
        return ""

    from .diff_summary_prompt import _file_priority
    from .java_signature_extractor import extract_public_signatures

    # Filter to production Java only, then sort by relevance (API > DTO > Service > ...)
    java_files = [
        f for f in changed_files
        if f.endswith(".java") and not _SVC_SKIP_PATHS.search(f)
    ]
    if not java_files:
        return ""

    java_files.sort(key=_file_priority)

    parts: List[str] = []
    budget_remaining = total_chars

    for rel_path in java_files:
        if budget_remaining <= 0:
            break

        full_path = repo_path / rel_path
        if not full_path.exists():
            # Try without leading src/ prefix variations
            alt = repo_path / rel_path.lstrip("/")
            if alt.exists():
                full_path = alt
            else:
                logger.debug("[service_ctx] not found: %s", full_path)
                continue

        try:
            raw = full_path.read_text(encoding="utf-8", errors="ignore")
        except OSError as e:
            logger.debug("[service_ctx] read error %s: %s", full_path, e)
            continue

        signatures = extract_public_signatures(raw)
        # Cap per file — prevent one huge file from consuming entire budget
        if len(signatures) > per_file_chars:
            signatures = signatures[:per_file_chars] + "\n  // ... (truncated)"

        if len(signatures) <= budget_remaining:
            parts.append(f"// {rel_path}\n{signatures}")
            budget_remaining -= len(signatures)
        elif not parts:
            # First file too large — partial is better than empty
            parts.append(
                f"// {rel_path}\n{signatures[:budget_remaining]}\n  // ... (truncated)"
            )
            budget_remaining = 0

    if not parts:
        return ""

    header = (
        f"### CHANGED SERVICE FILES — {service} source (public signatures only)\n"
        f"These are the actual microservice files modified in this diff.\n"
        f"Use them to understand: new fields, changed method signatures, new response structures.\n"
        f"⚠️  DO NOT import or use these classes in test code — use the automation wrappers "
        f"from the java_api section above.\n\n"
    )
    return header + "\n\n".join(parts)


def load_service_context(
    service: str,
    changed_files: Optional[List[str]] = None,
    *,
    per_file_chars: int = 1500,
    total_chars: int = 8000,
) -> str:
    """Load service repo context for scaffold: changed files (diff) + curated key files.

    Extends load_changed_service_files() with Option-2 key-file loading:
      1. Changed files (from diff, tagged [CHANGED]) — highest signal, loaded first.
      2. Key files (from service-repo-index.yaml, tagged [key]) — always loaded,
         fill remaining budget. These give stable context: DTO field names, enum
         values, constants — even when those files were NOT in the current diff.

    Key insight on extraction strategy:
      - Small files (raw ≤ per_file_chars): use raw content directly.
        Reason: extract_public_signatures() strips enum constants (CC, DC, NB…) and
        Lombok @Getter/@Setter private fields — the most valuable info for assertions.
        Small files are safe to include as-is.
      - Large files: use extract_public_signatures() + per_file_chars cap.

    Returns "" if service repo not found or no relevant Java files exist.
    """
    repo_path = get_service_repo_path(service)
    if not repo_path.exists():
        logger.debug(
            "[service_ctx] repo not found for '%s' at %s — skipping", service, repo_path,
        )
        return ""

    from .diff_summary_prompt import _file_priority
    from .java_signature_extractor import extract_public_signatures

    # 1. Changed files from diff — production Java only, sorted by signal priority
    changed_java = sorted(
        (f for f in (changed_files or [])
         if f.endswith(".java") and not _SVC_SKIP_PATHS.search(f)),
        key=_file_priority,
    )
    changed_set = set(changed_java)

    # 2. Key files from service-repo-index.yaml — deduplicated against changed files
    key_files = _load_key_files_from_yaml(service)
    extra_files = [f for f in key_files if f not in changed_set]

    all_files = changed_java + extra_files
    if not all_files:
        return ""

    parts: List[str] = []
    budget_remaining = total_chars

    for rel_path in all_files:
        if budget_remaining <= 0:
            break

        full_path = repo_path / rel_path
        if not full_path.exists():
            alt = repo_path / rel_path.lstrip("/")
            full_path = alt if alt.exists() else None  # type: ignore[assignment]
        if not full_path or not full_path.exists():
            logger.debug("[service_ctx] not found: %s", repo_path / rel_path)
            continue

        try:
            raw = full_path.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            logger.debug("[service_ctx] read error %s: %s", full_path, exc)
            continue

        # Small files: use raw content — preserves enum values + Lombok field names.
        # Large files: signature extraction reduces size; then apply per-file cap.
        if len(raw) <= per_file_chars:
            content = raw
        else:
            content = extract_public_signatures(raw)
            if len(content) > per_file_chars:
                content = content[:per_file_chars] + "\n  // ... (truncated)"

        tag = " [CHANGED]" if rel_path in changed_set else " [key]"
        block = f"// {rel_path}{tag}\n{content}"

        if len(block) <= budget_remaining:
            parts.append(block)
            budget_remaining -= len(block)
        elif not parts:
            # First file too large — include partial rather than returning empty
            parts.append(f"// {rel_path}{tag}\n{content[:budget_remaining]}\n  // ... (truncated)")
            budget_remaining = 0

    if not parts:
        return ""

    loaded_changed = sum(1 for p in parts if "[CHANGED]" in p)
    loaded_key = len(parts) - loaded_changed
    logger.info(
        "[service_ctx] service=%s changed=%d key=%d loaded (budget_used=%d/%d chars)",
        service, loaded_changed, loaded_key, total_chars - budget_remaining, total_chars,
    )

    header = (
        f"### SERVICE CONTEXT — {service} source\n"
        f"[CHANGED] = modified in this diff.  [key] = always loaded (stable reference).\n"
        f"Use for: field names, enum values, constants, method signatures.\n"
        f"⚠️  DO NOT import these classes in test code — use automation wrappers (java_api section).\n\n"
    )
    return header + "\n\n".join(parts)
