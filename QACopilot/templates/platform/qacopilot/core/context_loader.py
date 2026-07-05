"""Scans and loads all .md context files required before any AI generation."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

from .config import get_monorepo_root, get_pgp_automation_java_test_root, get_pgp_automation_root, get_platform_root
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

    Deliberately excludes: cookbook (Layer 2), service memory (Layer 5), docs/*.md.
    Used by load_framework_context() which is what test-generation agents call.
    """
    mono = get_monorepo_root()
    files: List[Path] = [
        PLATFORM_ROOT / "PROJECT_CONTEXT.md",
        PLATFORM_ROOT / "CLAUDE.md",
        PLATFORM_ROOT / "Allure.md",
        PLATFORM_ROOT / "CARDCheck.md",
        PLATFORM_ROOT / "resolution.md",
    ]
    if mono:
        files.extend(
            [
                mono / "PROJECT_CONTEXT.md",
                mono / "CLAUDE.md",
                mono / "Allure.md",
                mono / "CARDCheck.md",
                mono / "resolution.md",
                mono / "pgp_automation" / ".cursor" / "rules" / "pgp-automation.mdc",
            ]
        )
    else:
        # Standalone mode: .mdc bundled inside QACopilot/configs/
        files.append(PLATFORM_ROOT / "configs" / "pgp-automation.mdc")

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


def load_framework_context() -> str:
    """Layer 1 only: framework conventions, TestNG patterns, and user config.

    Returns PROJECT_CONTEXT.md + CLAUDE.md + Allure.md + CARDCheck.md +
    resolution.md + pgp-automation.mdc + ~/.claude/*.md.

    Deliberately excludes cookbook (Layer 2), service memory (Layer 5), and
    docs/*.md so those layers never pollute the Layer 1 slot in agent prompts.

    Use this in test-generation agents (context_test_agent, test_impl_agent,
    qa_agent). Keep load_context() only for memory_agent and general-purpose use.
    """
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

    user_dir = CLAUDE_LOCAL if CLAUDE_LOCAL.exists() else CLAUDE_GLOBAL
    if user_dir.exists():
        for md in sorted(user_dir.rglob("*.md")):
            _add(md)

    parts = []
    for label, content in sections:
        parts.append(f"=== FILE: {label} ===\n{content}\n")
    return "\n".join(parts)


def load_service_memory(service: str) -> str:
    memory_path = PLATFORM_ROOT / "memory" / f"{service}.md"
    if not memory_path.exists():
        return ""
    return memory_path.read_text(encoding="utf-8", errors="ignore")


def load_cookbook(service: Optional[str] = None) -> str:
    """Return the cookbook for the given service (or the legacy merchant-status cookbook).

    When *service* is provided and a skill directory exists for it, the cookbook
    from ``skills/services/{service}/cookbook.md`` is returned.  If the service
    has no skill directory, returns an empty string rather than falling back to the
    merchant-status cookbook — injecting the wrong service's patterns is worse than
    injecting nothing.

    When called with no *service*, falls back to the legacy PG_TEST_COOKBOOK so
    existing no-service callers keep working.
    """
    if service:
        cb = get_skill(service).cookbook()
        if cb:
            return cb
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
        root = pgp_root or get_pgp_automation_root()
    except (FileNotFoundError, RuntimeError):
        return "(pgp_automation root not configured — Java API sources unavailable)"

    java_src = root / "src" / "main" / "java"
    if not java_src.exists():
        return "(pgp_automation/src/main/java not found — Java API sources unavailable)"

    if service and skill_exists(service):
        autumn_src = root.parent / "autumn" / "autumn" / "src" / "main" / "java"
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
            autumn_java_src=autumn_src if autumn_src.exists() else None,
            tier=api_tier,
            compile_error=compile_error,
            diff_text=diff_text,
            changed_files=changed_files,
        )

    # Legacy fallback — hardcoded file list (merchant-status specific).
    def _read_file(base: Path, rel: str) -> str:
        path = base / rel
        if not path.exists():
            return f"=== {rel} === (file not found)\n"
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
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
_MINE_MAX_METHODS_PER_FILE = 3
_MINE_MAX_METHOD_LINES = 120  # hard cap per method body to keep token budget bounded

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


def _extract_method_bodies(lines: List[str], max_methods: int = _MINE_MAX_METHODS_PER_FILE) -> List[str]:
    """Extract complete @Test method bodies from a Java file using brace-counting.

    Returns up to *max_methods* complete method strings (annotations + signature + body).
    Methods longer than _MINE_MAX_METHOD_LINES lines are capped with a tail note.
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
                methods.append(block.strip())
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
    """Return complete @Test method bodies from existing pgp_automation test files.

    Extracts up to _MINE_MAX_METHODS_PER_FILE complete method bodies per file
    (brace-counted, never cut mid-method) from up to N Java files.

    File selection ranking:
      1. Base score from java-api-index / service-key filename & snippet heuristics (0–2).
      2. **Diff-aware boost** when *diff_text* / *changed_files* supplied:
         overlap with identifiers from diff hunks (+lines) and stems from changed paths.

    Within each selected file, methods are ranked by flow-keyword overlap from flows.md.
    """
    try:
        test_root = get_pgp_automation_java_test_root()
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

    parts: List[str] = []
    for java_file in candidates:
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

        parts.append(f"=== {label} ===\n" + "\n\n".join(bodies) + "\n")

    _MINE_EXAMPLES_MAX_CHARS = 12000
    joined = "\n".join(parts)
    if len(joined) > _MINE_EXAMPLES_MAX_CHARS:
        joined = joined[:_MINE_EXAMPLES_MAX_CHARS] + "\n// ... (examples truncated)"
    return joined
