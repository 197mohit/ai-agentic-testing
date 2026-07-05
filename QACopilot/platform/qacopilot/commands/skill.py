"""CLI commands: skill mine | skill list | skill show | skill examples | skill review | skill stats | skill health | skill patch"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

import typer

from ..core.context_loader import mine_test_examples
from ..core.service_skill import SKILLS_ROOT, list_available_services, skill_exists, get_skill

app = typer.Typer(help="Service skill management (onboarding, cookbook, flows, example mining)")

_MAX_LINES_PER_FILE = 200          # read budget per source file during onboarding
_MAX_API_FILES = 20                # cap API source files fed to LLM
_MAX_TEST_FILES = 8                # cap test files fed to LLM

# Shared framework files always included in java-api-index shared_classes
_SHARED_ALWAYS = [
    "com/paytm/dto/OrderFactory.java",
    "com/paytm/dto/OrderDTO.java",
    "com/paytm/dto/PaymentDTO.java",
    "com/paytm/appconstants/Constants.java",
    "com/paytm/base/test/PGPBaseTest.java",
    "com/paytm/LocalConfig.java",
]


# ── discovery helpers ──────────────────────────────────────────────────────────

def _get_roots(service: Optional[str] = None) -> Tuple[Optional[Path], Optional[Path], Optional[Path]]:
    """Return (java_main_root, java_test_root, autumn_root). Any can be None if not configured."""
    try:
        from ..core.config import get_automation_repo_config
        cfg = get_automation_repo_config(service)
        main_java = cfg.java_main_root
        test_java = cfg.java_test_root
        autumn = cfg.autumn_java_root
        return (
            main_java if main_java.exists() else None,
            test_java if test_java.exists() else None,
            autumn if autumn and autumn.exists() else None,
        )
    except (FileNotFoundError, RuntimeError):
        return None, None, None


def _discover_api_files(keyword: str, java_main: Path) -> List[Path]:
    """Scan pgp_automation/src/main/java for .java files matching keyword."""
    kw = keyword.lower().replace("-", "").replace("_", "")
    found: List[Path] = []
    # Priority: api/ and apphelpers/ subdirs first, then dto/, pages/
    priority_dirs = ["api", "apphelpers", "dto", "pages"]
    scanned = set()

    for subdir in priority_dirs:
        d = java_main / "com" / "paytm" / subdir
        if not d.exists():
            continue
        for f in sorted(d.rglob("*.java")):
            if kw in f.stem.lower().replace("_", "") and f not in scanned:
                found.append(f)
                scanned.add(f)

    # Fallback: broader search
    for f in sorted(java_main.rglob("*.java")):
        if f in scanned:
            continue
        if kw in f.stem.lower().replace("_", ""):
            found.append(f)
            scanned.add(f)

    return found[:_MAX_API_FILES]


def _discover_test_files(keyword: str, api_stems: List[str], java_test: Path) -> List[Path]:
    """Scan pgp_automation/src/test/java for test files referencing the service or its APIs."""
    kw = keyword.lower().replace("-", "").replace("_", "")
    api_lower = [s.lower() for s in api_stems]

    def _relevant(f: Path) -> int:
        name = f.stem.lower().replace("_", "")
        if kw in name:
            return 2
        if any(api in name for api in api_lower):
            return 2
        try:
            snippet = f.read_text(encoding="utf-8", errors="ignore")[:600].lower()
        except OSError:
            return -1
        if kw in snippet or any(api in snippet for api in api_lower):
            return 1
        return -1

    scored = [(f, _relevant(f)) for f in sorted(java_test.rglob("*.java"))]
    candidates = sorted([(f, s) for f, s in scored if s >= 0], key=lambda t: -t[1])
    return [f for f, _ in candidates[:_MAX_TEST_FILES]]


def _read_excerpt(path: Path, max_lines: int = _MAX_LINES_PER_FILE) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return "(unreadable)"
    excerpt = "\n".join(lines[:max_lines])
    tail = f"\n  ... ({len(lines) - max_lines} more lines)" if len(lines) > max_lines else ""
    return excerpt + tail


def _relative(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)


# ── java-api-index generator (no LLM — rule-based) ────────────────────────────

def _categorise_files(
    api_files: List[Path],
    java_main: Path,
) -> str:
    """Build java-api-index.yaml content by categorising discovered files by path."""
    api_classes: List[str] = []
    dto_classes: List[str] = []
    helper_classes: List[str] = []

    for f in api_files:
        rel = _relative(f, java_main)
        parts = rel.replace("\\", "/").split("/")
        if "api" in parts:
            api_classes.append(rel)
        elif "dto" in parts:
            dto_classes.append(rel)
        elif "apphelpers" in parts or "helpers" in parts or "pages" in parts:
            helper_classes.append(rel)
        else:
            helper_classes.append(rel)

    def _yaml_list(items: List[str], indent: str = "  ") -> str:
        if not items:
            return f"{indent}[]"
        return "\n".join(f"{indent}- {item}" for item in items)

    return (
        f"# java-api-index.yaml — auto-generated by `skill mine`, review before committing\n"
        f"# All paths relative to pgp_automation/src/main/java (or autumn root).\n\n"
        f"api_classes:\n{_yaml_list(api_classes)}\n\n"
        f"dto_classes:\n{_yaml_list(dto_classes)}\n\n"
        f"helper_classes:\n{_yaml_list(helper_classes)}\n\n"
        f"shared_classes:\n{_yaml_list(_SHARED_ALWAYS)}\n\n"
        f"autumn_classes: []\n"
    )


# ── LLM generation ─────────────────────────────────────────────────────────────

def _generate_cookbook(
    service: str,
    api_source: str,
    test_source: str,
    llm_override: Optional[str],
) -> str:
    from ..llm.phases import TESTCASE_GENERATION
    from ..llm.router import get_provider_for_phase

    llm = get_provider_for_phase(TESTCASE_GENERATION, llm_override=llm_override)

    prompt = f"""You are generating a PG Test Cookbook for the '{service}' service
in the Paytm Payment Gateway pgp_automation TestNG framework.

Below are the actual Java source files for this service's APIs and existing test files.
Read them carefully — infer the correct method signatures, response shapes, and patterns.
Do NOT hallucinate method names or field names not present in the sources.

=== JAVA API SOURCE FILES ===
{api_source}

=== EXISTING TEST FILES (style reference) ===
{test_source}

Generate a cookbook.md with EXACTLY this structure (keep all section headings):

# {service} — PG Test Cookbook

## 1. API Overview
Brief description of what this service does and its role in PG flow.

## 2. API Classes and Constructors
List each API class with its exact constructor signature from the source above.

## 3. Request Construction
Show the exact pattern to build a request. Use only constructors/setters seen in the source.

## 4. Response Shape
Show the JSON response structure for each API. Use only fields seen in source or test assertions.

## 5. Assertion Patterns
Show how to assert the response — exact field paths and assertion methods.

## 6. Allowed Symbols
Comma-separated list of class names the LLM is allowed to use for this service.

## 7. Forbidden Symbols
Patterns that look plausible but DO NOT exist — common hallucination targets.

## 8. Example Test Skeleton
One complete @Test method showing the full E2E or API flow for this service.
Use only symbols from Allowed Symbols above. Match PGPBaseTest style.

## VALIDATION CHECKLIST
- [ ] (add checklist items specific to this service — common mistakes, required assertions, etc.)

Output ONLY the markdown. No prose before or after.
"""
    resp = llm.complete(prompt, max_tokens=8192)
    return resp.text.strip()


def _generate_flows(
    service: str,
    test_source: str,
    llm_override: Optional[str],
) -> str:
    from ..llm.phases import QA_PLAN_BASIC
    from ..llm.router import get_provider_for_phase

    llm = get_provider_for_phase(QA_PLAN_BASIC, llm_override=llm_override)

    prompt = f"""You are generating a flows.md for the '{service}' service
in the Paytm Payment Gateway pgp_automation TestNG framework.

Below are existing test files for this service. Read the test method names and bodies
to infer the business flows, preconditions, and edge cases being tested.

=== EXISTING TEST FILES ===
{test_source}

Generate a flows.md that documents the service's business flows in test terms.

Structure:
# {service} — Business Flows

## Flow 1: <Happy Path name>
**Precondition:** (what must be set up)
**Steps:** (numbered)
**Expected outcome:** (what to assert)
**Test methods that cover this:** (method names from the test files above)

## Flow 2: <Failure Path name>
...

## Flow N: <Edge Case name>
...

## State Machine Summary
Brief description of valid state transitions for this service.

## Common Preconditions
List setup steps that appear in most tests (e.g. validateRefundAllowedWithChecksum).

Output ONLY the markdown. No prose before or after.
"""
    resp = llm.complete(prompt, max_tokens=6144)
    return resp.text.strip()


# ── commands ───────────────────────────────────────────────────────────────────

@app.command("mine")
def mine(
    service: str = typer.Argument(..., help="Service keyword, e.g. refund or refund-service"),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing skill files"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print discovered files without generating"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider: claude|openai|gemini|ollama"),
):
    """
    Onboard a new service: scan pgp_automation sources, generate draft skill files via LLM.

    Output: skills/services/<service>/{cookbook.md, flows.md, java-api-index.yaml}
    Write forbidden-tokens.yaml manually after reviewing the drafts.
    """
    java_main, java_test, _ = _get_roots(service)
    if not java_main or not java_test:
        typer.echo("pgp_automation root not configured — cannot mine sources.", err=True)
        raise typer.Exit(1)

    skill_dir = SKILLS_ROOT / service

    if skill_dir.exists() and not force:
        existing = [f.name for f in skill_dir.iterdir() if f.suffix in (".md", ".yaml")]
        if existing:
            typer.confirm(
                f"Skill dir '{skill_dir}' already has files: {existing}. Overwrite?",
                abort=True,
            )

    # ── Step 1: discover ──────────────────────────────────────────────────────
    typer.echo(f"[1/4] Scanning pgp_automation for '{service}' sources...")
    api_files = _discover_api_files(service, java_main)
    api_stems = [f.stem for f in api_files]
    test_files = _discover_test_files(service, api_stems, java_test)

    typer.echo(f"      API/helper files found : {len(api_files)}")
    for f in api_files:
        typer.echo(f"        {_relative(f, java_main)}")
    typer.echo(f"      Test files found       : {len(test_files)}")
    for f in test_files:
        typer.echo(f"        {_relative(f, java_test)}")

    if not api_files and not test_files:
        typer.echo(f"\nNo files found for '{service}'. Check the spelling or that pgp_automation is synced.", err=True)
        raise typer.Exit(1)

    if dry_run:
        typer.echo("\n--dry-run: stopping before LLM generation.")
        return

    # ── Step 2: read excerpts ─────────────────────────────────────────────────
    typer.echo("[2/4] Reading source excerpts...")
    api_parts = [
        f"=== {_relative(f, java_main)} ===\n{_read_excerpt(f)}"
        for f in api_files
    ]
    test_parts = [
        f"=== {_relative(f, java_test)} ===\n{_read_excerpt(f)}"
        for f in test_files
    ]
    api_source = "\n\n".join(api_parts)
    test_source = "\n\n".join(test_parts)

    # ── Step 3: generate files via LLM ───────────────────────────────────────
    typer.echo("[3/4] Generating draft skill files via LLM (this may take 30-60s)...")

    typer.echo("      → cookbook.md ...")
    cookbook = _generate_cookbook(service, api_source, test_source, llm)

    typer.echo("      → flows.md ...")
    flows = _generate_flows(service, test_source, llm)

    typer.echo("      → java-api-index.yaml (rule-based, no LLM) ...")
    java_index = _categorise_files(api_files, java_main)

    # ── Step 4: write ─────────────────────────────────────────────────────────
    typer.echo(f"[4/4] Writing draft files to {skill_dir}/...")
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "cookbook.md").write_text(cookbook, encoding="utf-8")
    (skill_dir / "flows.md").write_text(flows, encoding="utf-8")
    (skill_dir / "java-api-index.yaml").write_text(java_index, encoding="utf-8")

    typer.echo(f"""
Done. Draft files written:
  {skill_dir}/cookbook.md        ({len(cookbook)} chars)
  {skill_dir}/flows.md           ({len(flows)} chars)
  {skill_dir}/java-api-index.yaml

Next steps (human review, ~30-60 min):
  1. Review cookbook.md — correct any hallucinated method signatures
  2. Add ## VALIDATION CHECKLIST items to cookbook.md
  3. Write forbidden-tokens.yaml based on known bad patterns
  4. Verify java-api-index.yaml has the right files
  5. Add service to configs/services.yaml with skill_key: {service}
  6. Seed memory/  :  touch memory/{service}.md
  7. Verify: python main.py skill show {service}
""")


@app.command("examples")
def examples(
    service: str = typer.Argument(..., help="Service name, e.g. refund-service"),
    diff_file: Optional[Path] = typer.Option(
        None,
        "--diff-file",
        "-d",
        help="Optional unified-diff file — boosts mining overlap with changed identifiers",
    ),
):
    """Print mined @Test method bodies from pgp_automation for a service."""
    typer.echo(f"Mining test examples for '{service}'...\n")
    diff_text = ""
    changed_files: list[str] = []
    if diff_file:
        if not diff_file.exists():
            typer.echo(f"Diff file not found: {diff_file}", err=True)
            raise typer.Exit(1)
        diff_text = diff_file.read_text(encoding="utf-8", errors="ignore")
        import re as _re
        changed_files = _re.findall(r"^(?:\+\+\+|---)\s+[ab]/(.+\.java)", diff_text, _re.MULTILINE)
    result = mine_test_examples(service=service, diff_text=diff_text, changed_files=changed_files or None)
    if result.startswith("("):
        typer.echo(f"No examples found: {result}", err=True)
        raise typer.Exit(1)
    typer.echo(result)


@app.command("providers")
def list_providers_cmd():
    """List keyword-gated provider packs (skills/providers/**/*.yaml, excluding _*.yaml)."""
    import yaml

    from ..skills.skill_loader import providers_root

    if not providers_root.is_dir():
        typer.echo(f"No providers directory: {providers_root}", err=True)
        raise typer.Exit(1)
    typer.echo(f"Provider packs under {providers_root}:\n")
    for path in sorted(providers_root.rglob("*.yaml")):
        if path.name.startswith("_"):
            typer.echo(f"  (base) {path.relative_to(providers_root.parent)}")
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        except Exception as exc:
            typer.echo(f"  ? {path.name} (parse error: {exc})", err=True)
            continue
        pid = data.get("id", "?")
        title = data.get("title", "")
        sv = data.get("match_services") or []
        kw = data.get("match_keywords") or []
        typer.echo(f"  {pid}: {title}")
        typer.echo(f"       services={sv or '*'}  keywords={kw[:6]}{'...' if len(kw) > 6 else ''}")


@app.command("validation-rules")
def list_validation_rules_cmd():
    """List declarative Java validation rules from skills/validation/*.yaml."""
    from ..skills.validation_rules import load_all_validation_rules

    rules = load_all_validation_rules()
    typer.echo(f"Declarative validation rules ({len(rules)}):\n")
    for r in rules:
        rid = r.get("id", "?")
        src = r.get("_source", "?")
        prov = r.get("applies_when_providers_any") or []
        typer.echo(f"  {rid}  (from {src})")
        if prov:
            typer.echo(f"       providers: {prov}")


@app.command("list")
def list_services():
    """List all services that have a skill directory."""
    services = list_available_services()
    if not services:
        typer.echo("No skill directories found under skills/services/")
        return
    typer.echo("Available skills:")
    for svc in services:
        skill = get_skill(svc)
        has_cookbook = bool(skill.cookbook())
        has_flows = bool(skill.flows())
        has_index = bool(skill.java_api_index())
        flags = " ".join(filter(None, [
            "cookbook" if has_cookbook else "",
            "flows" if has_flows else "",
            "java-api" if has_index else "",
        ]))
        typer.echo(f"  {svc:<25} [{flags}]")


@app.command("show")
def show(
    service: str = typer.Argument(..., help="Service name"),
    section: str = typer.Option(
        "all", "--section", "-s",
        help="Which section: all | cookbook | flows | checklist | forbidden",
    ),
):
    """Display skill files for a service."""
    if not skill_exists(service):
        typer.echo(f"No skill found for '{service}'. Run `skill list` to see available services.", err=True)
        raise typer.Exit(1)

    skill = get_skill(service)

    if section in ("all", "cookbook"):
        cb = skill.cookbook()
        typer.echo(f"=== COOKBOOK: {service} ===\n{cb or '(empty)'}\n")

    if section in ("all", "flows"):
        fl = skill.flows()
        typer.echo(f"=== FLOWS: {service} ===\n{fl or '(empty)'}\n")

    if section in ("all", "checklist"):
        cl = skill.validation_checklist()
        typer.echo(f"=== VALIDATION CHECKLIST: {service} ===\n{cl or '(none defined)'}\n")

    if section in ("all", "forbidden"):
        tokens = skill.forbidden_tokens()
        if tokens:
            typer.echo(f"=== FORBIDDEN TOKENS: {service} ===")
            for t in tokens:
                typer.echo(f"  - {t}")
        else:
            typer.echo(f"=== FORBIDDEN TOKENS: {service} === (none beyond global list)")


# ── review helpers ─────────────────────────────────────────────────────────────

def _learned_dir(service: str) -> Path:
    return SKILLS_ROOT / service / "learned"


def _load_overlay(service: str) -> dict:
    path = _learned_dir(service) / "minimal-api-overrides.yaml"
    if not path.exists():
        return {}
    import yaml
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    except Exception:
        return {}


def _save_overlay(service: str, data: dict) -> None:
    import yaml
    path = _learned_dir(service) / "minimal-api-overrides.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(data, default_flow_style=False, allow_unicode=True), encoding="utf-8")


@app.command("review")
def review(
    service: str = typer.Argument(..., help="Service name, e.g. insta"),
    action: Optional[str] = typer.Argument(None, help="promote | reject | (blank = show)"),
    file: Optional[str] = typer.Option(None, "--file", "-f", help="Suggestion filename to act on (for promote/reject)"),
    entry: Optional[str] = typer.Option(None, "--entry", "-e", help="Overlay entry path to promote/reject (for overlay actions)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompts"),
):
    """
    Show learned overlays and review suggestions for a service.

    Actions:
      (blank)   — show pending overlays and review suggestions
      promote   — copy an overlay entry into canonical java-api-index.yaml (requires --entry or --file)
      reject    — remove an overlay entry or delete a suggestion file (requires --entry or --file)
    """
    if not skill_exists(service):
        typer.echo(f"No skill found for '{service}'. Run `skill list` to see available services.", err=True)
        raise typer.Exit(1)

    learned = _learned_dir(service)

    if action is None:
        _review_show(service, learned)
        return

    if action == "promote":
        if file:
            _review_promote_suggestion(service, learned, file, yes)
        elif entry:
            _review_promote_overlay_entry(service, learned, entry, yes)
        else:
            typer.echo("promote requires --entry <path> or --file <suggestion_filename>", err=True)
            raise typer.Exit(1)
        return

    if action == "reject":
        if file:
            _review_reject_suggestion(learned, file, yes)
        elif entry:
            _review_reject_overlay_entry(service, learned, entry, yes)
        else:
            typer.echo("reject requires --entry <path> or --file <suggestion_filename>", err=True)
            raise typer.Exit(1)
        return

    typer.echo(f"Unknown action '{action}'. Valid: promote | reject", err=True)
    raise typer.Exit(1)


def _review_show(service: str, learned: Path) -> None:
    typer.echo(f"\n=== SKILL REVIEW: {service} ===\n")

    # ── Overlay entries ───────────────────────────────────────────────────────
    overlay = _load_overlay(service)
    entries = overlay.get("learned_additions") or []
    if entries:
        typer.echo(f"── Learned Overlay Entries ({len(entries)}) ──")
        typer.echo(f"   File: {_learned_dir(service)}/minimal-api-overrides.yaml\n")
        promotable = []
        for e in entries:
            path = e.get("path", "?")
            section = e.get("section", "?")
            conf = e.get("confidence", 0.0)
            uses = e.get("successful_uses", 0)
            occ = e.get("occurrence_count", 1)
            status = "READY-TO-PROMOTE" if conf >= 0.85 and uses >= 3 else "learning"
            typer.echo(f"  [{status}] {path}")
            typer.echo(f"           section={section}  confidence={conf:.2f}  uses={uses}  occurrences={occ}")
            if status == "READY-TO-PROMOTE":
                promotable.append(path)
        if promotable:
            typer.echo(f"\n  → {len(promotable)} entry/entries ready to promote:")
            for p in promotable:
                typer.echo(f"       skill review {service} promote --entry \"{p}\"")
        typer.echo()
    else:
        typer.echo("── Learned Overlay: (none)\n")

    # ── Review suggestions ────────────────────────────────────────────────────
    review_dir = learned / "review"
    suggestions = sorted(review_dir.glob("*.md")) if review_dir.exists() else []
    if suggestions:
        typer.echo(f"── Review Suggestions ({len(suggestions)}) ──")
        typer.echo(f"   Directory: {review_dir}\n")
        for f in suggestions:
            # Extract title line from file
            try:
                first_lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
                title = next((l.lstrip("# ") for l in first_lines if l.strip()), f.name)
            except OSError:
                title = f.name
            typer.echo(f"  {f.name}")
            typer.echo(f"    {title}")
        typer.echo(f"\n  To read a suggestion:  cat {review_dir}/<filename>")
        typer.echo(f"  To dismiss:            skill review {service} reject --file <filename>")
        typer.echo()
    else:
        typer.echo("── Review Suggestions: (none)\n")

    # ── Forbidden token candidates (P8) ──────────────────────────────────────
    from ..skill_learning.skill_forbidden_learner import load_candidates
    candidates = load_candidates(service)
    if candidates:
        typer.echo(f"── Forbidden Token Candidates ({len(candidates)}) ──")
        typer.echo(f"   File: {learned}/forbidden-tokens-candidates.yaml\n")
        for c in candidates:
            typer.echo(f"  [{c['occurrence_count']}×] {c['class_name']}.{c['method_name']}")
            typer.echo(f"       {c['suggestion'][:120]}...")
        typer.echo(
            f"\n  To dismiss: skill review {service} reject --file forbidden-tokens-candidates.yaml "
            f"  (or edit manually)"
        )
        typer.echo()

    if not entries and not suggestions and not candidates:
        typer.echo(f"No pending learned items for '{service}'.")


def _review_promote_overlay_entry(service: str, learned: Path, entry_path: str, yes: bool) -> None:
    """Copy a learned overlay entry into canonical java-api-index.yaml."""
    overlay = _load_overlay(service)
    entries = overlay.get("learned_additions") or []
    match = next((e for e in entries if e.get("path") == entry_path), None)
    if not match:
        typer.echo(f"Entry not found in overlay: {entry_path}", err=True)
        typer.echo("Run `skill review <service>` to see current entries.", err=True)
        raise typer.Exit(1)

    section = match.get("section", "api_classes")
    index_path = SKILLS_ROOT / service / "java-api-index.yaml"
    if not index_path.exists():
        typer.echo(f"java-api-index.yaml not found: {index_path}", err=True)
        raise typer.Exit(1)

    import yaml
    data = yaml.safe_load(index_path.read_text(encoding="utf-8", errors="ignore")) or {}
    existing = list(data.get(section) or [])
    if entry_path in existing:
        typer.echo(f"Entry already in canonical {section}: {entry_path}")
        typer.echo("Removing from overlay only.")
    else:
        if not yes:
            typer.confirm(
                f"Add '{entry_path}' to {section} in java-api-index.yaml?",
                abort=True,
            )
        existing.append(entry_path)
        data[section] = existing
        index_path.write_text(
            yaml.dump(data, default_flow_style=False, allow_unicode=True),
            encoding="utf-8",
        )
        typer.echo(f"Promoted '{entry_path}' → {section} in java-api-index.yaml")

    # Remove from overlay
    remaining = [e for e in entries if e.get("path") != entry_path]
    overlay["learned_additions"] = remaining
    _save_overlay(service, overlay)
    typer.echo(f"Removed from overlay (learned_additions: {len(remaining)} remaining)")


def _review_reject_overlay_entry(service: str, learned: Path, entry_path: str, yes: bool) -> None:
    """Remove a learned overlay entry without promoting it."""
    overlay = _load_overlay(service)
    entries = overlay.get("learned_additions") or []
    match = next((e for e in entries if e.get("path") == entry_path), None)
    if not match:
        typer.echo(f"Entry not found in overlay: {entry_path}", err=True)
        raise typer.Exit(1)

    if not yes:
        typer.confirm(f"Reject (remove) overlay entry '{entry_path}'?", abort=True)

    remaining = [e for e in entries if e.get("path") != entry_path]
    overlay["learned_additions"] = remaining
    _save_overlay(service, overlay)
    typer.echo(f"Rejected '{entry_path}' — removed from overlay ({len(remaining)} remaining)")


def _review_promote_suggestion(service: str, learned: Path, filename: str, yes: bool) -> None:
    """Open a review suggestion and guide the user through acting on it."""
    path = learned / "review" / filename
    if not path.exists():
        # Fuzzy: allow partial match
        matches = list((learned / "review").glob(f"*{filename}*")) if (learned / "review").exists() else []
        if len(matches) == 1:
            path = matches[0]
        else:
            typer.echo(f"Suggestion not found: {filename}", err=True)
            if matches:
                typer.echo("Did you mean one of:")
                for m in matches:
                    typer.echo(f"  {m.name}")
            raise typer.Exit(1)

    content = path.read_text(encoding="utf-8", errors="ignore")
    typer.echo(f"\n=== {path.name} ===\n")
    typer.echo(content)
    typer.echo("\n" + "─" * 60)
    typer.echo("This suggestion requires manual action on canonical skill files.")
    typer.echo("After acting on it, dismiss with:")
    typer.echo(f"  skill review {service} reject --file {path.name}")


def _review_reject_suggestion(learned: Path, filename: str, yes: bool) -> None:
    """Delete a review suggestion file (mark as handled)."""
    path = learned / "review" / filename
    if not path.exists():
        matches = list((learned / "review").glob(f"*{filename}*")) if (learned / "review").exists() else []
        if len(matches) == 1:
            path = matches[0]
        else:
            typer.echo(f"Suggestion not found: {filename}", err=True)
            if matches:
                typer.echo("Did you mean one of:")
                for m in matches:
                    typer.echo(f"  {m.name}")
            raise typer.Exit(1)

    if not yes:
        typer.confirm(f"Delete suggestion '{path.name}'? (marks as handled)", abort=True)
    path.unlink()
    typer.echo(f"Deleted '{path.name}' — suggestion dismissed.")


# ── stats command ──────────────────────────────────────────────────────────────

@app.command("stats")
def stats(
    service: Optional[str] = typer.Argument(None, help="Service name. Omit to show all services."),
    limit: int = typer.Option(50, "--limit", "-n", help="Max runs to scan per service"),
    json_out: bool = typer.Option(False, "--json", help="Output raw JSON instead of formatted table"),
):
    """
    Show aggregate skill health metrics from run history.

    Scans outputs/runs/*/skill_feedback.json to report compile success rate,
    stub rate trend, recurring missing symbols, and overlay health.
    """
    from ..skill_learning.skill_stats import collect_service_stats, collect_all_services_stats

    if json_out:
        import json as _json
        if service:
            typer.echo(_json.dumps(collect_service_stats(service, limit), indent=2))
        else:
            typer.echo(_json.dumps(collect_all_services_stats(limit), indent=2))
        return

    if service:
        _print_service_stats(collect_service_stats(service, limit))
    else:
        _print_all_stats(collect_all_services_stats(limit))


def _fmt_pct(v) -> str:
    if v == "-" or v is None:
        return "  — "
    return f"{v * 100:5.1f}%"


def _print_service_stats(s: dict) -> None:
    svc = s.get("service", "?")
    n = s.get("runs_analyzed", 0)

    typer.echo(f"\n=== SKILL STATS: {svc} ===\n")

    if n == 0:
        typer.echo("  No skill_feedback.json runs found for this service.")
        typer.echo("  (Run a scaffold with --write to start collecting data)\n")
    else:
        trend_key_compile = next((k for k in s if k.startswith("compile_success_rate_last")), None)
        trend_key_stub    = next((k for k in s if k.startswith("stub_rate_last")), None)
        compile_all    = s.get("compile_success_rate_all", 0)
        compile_recent = s.get(trend_key_compile, 0) if trend_key_compile else 0
        stub_all       = s.get("stub_rate_all", 0)
        stub_recent    = s.get(trend_key_stub, 0) if trend_key_stub else 0
        window         = trend_key_compile.split("last")[1] if trend_key_compile else "?"

        typer.echo(f"  Runs analyzed       : {n}")
        typer.echo(f"  First run           : {s.get('first_run_at', '—')[:19]}")
        typer.echo(f"  Last run            : {s.get('last_run_at', '—')[:19]}")
        typer.echo(f"\n  Compile success     : {_fmt_pct(compile_all)}  (all)   "
                   f"{_fmt_pct(compile_recent)}  (last {window})")
        typer.echo(f"  Stub rate           : {_fmt_pct(stub_all)}  (all)   "
                   f"{_fmt_pct(stub_recent)}  (last {window})")

    # Overlay
    ov = s.get("overlay", {})
    typer.echo(f"\n  Overlay entries     : {ov.get('total', 0)}")
    if ov.get("total", 0) > 0:
        typer.echo(f"    ready-to-promote  : {ov.get('ready_to_promote', 0)}")
        typer.echo(f"    stale (<0.60)     : {ov.get('stale', 0)}")
        for e in ov.get("entries", []):
            badge = " ★" if e["confidence"] >= 0.85 and e["successful_uses"] >= 3 else ""
            typer.echo(
                f"    {Path(e['path']).name:<40} "
                f"conf={e['confidence']:.2f}  uses={e['successful_uses']:2d}  "
                f"occ={e['occurrence_count']:2d}{badge}"
            )

    typer.echo(f"\n  Review suggestions  : {s.get('review_suggestions_pending', 0)} pending")

    # Top missing symbols
    symbols = s.get("top_missing_symbols") or []
    if symbols:
        typer.echo(f"\n  Top missing symbols ({len(symbols)}):")
        for item in symbols[:8]:
            typer.echo(f"    {item['symbol']:<40} ×{item['count']}")

    # Top forbidden methods
    forbidden = s.get("top_forbidden_methods") or []
    if forbidden:
        typer.echo(f"\n  Top forbidden token hits ({len(forbidden)}):")
        for item in forbidden:
            typer.echo(f"    {item['method']:<40} ×{item['count']}")

    typer.echo()


def _print_all_stats(rows: list) -> None:
    if not rows:
        typer.echo("No skill run history found in outputs/runs/")
        return

    typer.echo(f"\n{'Service':<25} {'Runs':>5} {'Compile%':>9} {'Stub%':>7} {'Overlay':>8} {'Promote':>8} {'Review':>7}")
    typer.echo("─" * 75)
    for r in rows:
        compile_pct = _fmt_pct(r.get("compile_ok_recent", "-")).strip()
        stub_pct    = _fmt_pct(r.get("stub_rate_recent", "-")).strip()
        promote_flag = " ★" if r.get("ready_to_promote", 0) > 0 else ""
        review_flag  = " !" if r.get("review_pending", 0) > 0 else ""
        typer.echo(
            f"{r['service']:<25} {r['runs']:>5}  {compile_pct:>8}  {stub_pct:>6}  "
            f"{r['overlay_entries']:>7}  {r['ready_to_promote']:>6}{promote_flag}  "
            f"{r['review_pending']:>5}{review_flag}"
        )
    typer.echo()
    typer.echo("  ★ = overlay entry ready to promote   ! = review suggestions pending")
    typer.echo(f"  (compile/stub % = last 10 runs trend)")
    typer.echo()


# ── health command ─────────────────────────────────────────────────────────────

_HEALTH_COMPILE_WARN    = 0.70   # compile rate below this → WARNING
_HEALTH_COMPILE_DEGRADE = 0.50   # compile rate below this → DEGRADED
_HEALTH_STUB_WARN       = 0.20   # stub rate above this → WARNING
_HEALTH_STUB_DEGRADE    = 0.35   # stub rate above this → DEGRADED
_HEALTH_MIN_RUNS        = 5      # fewer runs → BOOTSTRAPPING (not enough data)


def _health_status(stats: dict) -> tuple:
    """Return (status_str, issues_list, actions_list)."""
    n = stats.get("runs_analyzed", 0)
    if n == 0:
        return "UNMONITORED", [], [
            "No scaffold runs tracked yet.",
            "Run `python main.py scaffold <ticket> --write --service <svc>` to start collecting data.",
        ]
    if n < _HEALTH_MIN_RUNS:
        return "BOOTSTRAPPING", [], [
            f"Only {n} run(s) tracked — need {_HEALTH_MIN_RUNS} for reliable trends.",
            "Continue running scaffolds; health will stabilise.",
        ]

    trend_compile_key = next((k for k in stats if k.startswith("compile_success_rate_last")), None)
    trend_stub_key    = next((k for k in stats if k.startswith("stub_rate_last")), None)
    compile_rate = stats.get(trend_compile_key, stats.get("compile_success_rate_all", 1.0)) if trend_compile_key else 1.0
    stub_rate    = stats.get(trend_stub_key,    stats.get("stub_rate_all", 0.0)) if trend_stub_key else 0.0

    ov              = stats.get("overlay", {})
    review_pending  = stats.get("review_suggestions_pending", 0)
    ready_to_promote = ov.get("ready_to_promote", 0)
    stale_entries   = ov.get("stale", 0)

    issues:  list = []
    actions: list = []
    level = "HEALTHY"

    # Compile rate
    if compile_rate < _HEALTH_COMPILE_DEGRADE:
        issues.append(f"Compile rate {compile_rate*100:.0f}% (last 10) — critically low")
        actions.append("Check `skill stats <svc>` → top_missing_symbols: add to java-api-index.yaml")
        actions.append("Check `skill review <svc>` for pending symbol-resolution suggestions")
        level = "DEGRADED"
    elif compile_rate < _HEALTH_COMPILE_WARN:
        issues.append(f"Compile rate {compile_rate*100:.0f}% (last 10) — below target (70%)")
        actions.append("Review top missing symbols in `skill stats <svc>` and add to java-api-index")
        if level == "HEALTHY":
            level = "WARNING"

    # Stub rate
    if stub_rate > _HEALTH_STUB_DEGRADE:
        issues.append(f"Stub rate {stub_rate*100:.0f}% (last 10) — critically high")
        actions.append("Check `skill review <svc>` for forbidden-token and validation-failure suggestions")
        actions.append("Strengthen cookbook.md with CRITICAL annotations for missing assertions")
        level = "DEGRADED"
    elif stub_rate > _HEALTH_STUB_WARN:
        issues.append(f"Stub rate {stub_rate*100:.0f}% (last 10) — above target (20%)")
        actions.append("Review `skill review <svc>` for accumulated suggestions")
        if level == "HEALTHY":
            level = "WARNING"

    # Overlay health
    if ready_to_promote > 0:
        issues.append(f"{ready_to_promote} overlay entry/entries ready to promote to canonical")
        svc = stats.get("service", "<svc>")
        for e in ov.get("entries", []):
            if e.get("confidence", 0) >= 0.85 and e.get("successful_uses", 0) >= 3:
                actions.append(f"skill review {svc} promote --entry \"{e['path']}\"")
        if level == "HEALTHY":
            level = "WARNING"

    if stale_entries > 0:
        issues.append(f"{stale_entries} overlay entry/entries are stale (confidence < 0.60)")
        actions.append("Run `skill health <svc> --fix` to prune stale entries automatically")

    # Review queue
    if review_pending > 5:
        issues.append(f"{review_pending} review suggestions pending — queue growing")
        actions.append("Run `skill review <svc>` and act on or dismiss old suggestions")
        if level == "HEALTHY":
            level = "WARNING"
    elif review_pending > 0:
        actions.append(f"skill review <svc>  ({review_pending} suggestion(s) pending)")

    if level == "HEALTHY" and not issues:
        actions.append("No action needed — skill is performing well.")

    return level, issues, actions


_STATUS_COLOUR = {
    "HEALTHY":      "\033[32m",   # green
    "WARNING":      "\033[33m",   # yellow
    "DEGRADED":     "\033[31m",   # red
    "BOOTSTRAPPING": "\033[36m",  # cyan
    "UNMONITORED":  "\033[90m",   # grey
}
_RESET = "\033[0m"


def _coloured(status: str) -> str:
    return f"{_STATUS_COLOUR.get(status, '')}{status}{_RESET}"


@app.command("health")
def health(
    service: Optional[str] = typer.Argument(None, help="Service name. Omit to check all services."),
    fix: bool = typer.Option(False, "--fix", help="Auto-prune stale overlay entries"),
    limit: int = typer.Option(50, "--limit", "-n", help="Max runs to scan per service"),
):
    """
    Diagnose skill health for a service and print actionable recommendations.

    Status levels: HEALTHY | WARNING | DEGRADED | BOOTSTRAPPING | UNMONITORED

    Use --fix to automatically prune overlay entries that have decayed below
    the confidence floor (they've proven unhelpful and should be removed).
    """
    from ..skill_learning.skill_stats import collect_service_stats, collect_all_services_stats
    from ..skill_learning.skill_overlay_pruner import prune_stale_entries

    if service:
        _health_one(service, collect_service_stats(service, limit), fix, prune_stale_entries)
    else:
        rows = collect_all_services_stats(limit)
        if not rows:
            typer.echo("No skill run history or learned overlays found.")
            return
        any_fix = False
        for row in rows:
            svc = row["service"]
            full = collect_service_stats(svc, limit)
            status, issues, actions = _health_status(full)
            pruned_n = 0
            if fix and status in ("DEGRADED", "WARNING"):
                pruned_n, _ = prune_stale_entries(svc)
                any_fix = any_fix or bool(pruned_n)
            line = f"  {_coloured(status):<30} {svc}"
            if issues:
                line += f"  — {issues[0]}"
            if pruned_n:
                line += f"  [pruned {pruned_n}]"
            typer.echo(line)
        if any_fix:
            typer.echo("\n  Stale entries pruned. Re-run `skill health` to confirm.")
        typer.echo()


def _health_one(service: str, stats: dict, fix: bool, prune_fn) -> None:
    status, issues, actions = _health_status(stats)

    typer.echo(f"\n=== SKILL HEALTH: {service} ===\n")
    typer.echo(f"  Status : {_coloured(status)}")
    typer.echo(f"  Runs   : {stats.get('runs_analyzed', 0)}")

    if issues:
        typer.echo("\n  Issues detected:")
        for issue in issues:
            typer.echo(f"    ✗ {issue}")

    if actions:
        typer.echo("\n  Recommended actions:")
        for action in actions:
            typer.echo(f"    → {action}")

    if fix:
        n, pruned = prune_fn(service)
        if n:
            typer.echo(f"\n  --fix: pruned {n} stale overlay entries:")
            for p in pruned:
                typer.echo(f"    - {p}")
        else:
            typer.echo("\n  --fix: nothing to prune.")

    typer.echo()


# ── patch command (P9) ─────────────────────────────────────────────────────────

@app.command("patch")
def patch(
    service: str = typer.Argument(..., help="Service name, e.g. insta"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider override"),
    force: bool = typer.Option(False, "--force", "-f", help="Synthesize even with < 3 signal runs"),
):
    """
    Synthesize a cookbook.md patch from accumulated failure patterns via LLM.

    Analyses skill_feedback.json run history, identifies recurring failures, and
    calls the LLM to generate concrete additions to cookbook.md.

    Output: learned/review/cookbook_patch_<slug>.md (human review required).
    After applying the patch, dismiss with: skill review <service> reject --file <filename>
    """
    if not skill_exists(service):
        typer.echo(f"No skill found for '{service}'. Run `skill list` to see available.", err=True)
        raise typer.Exit(1)

    typer.echo(f"Analysing failure history for '{service}'...")

    from ..skill_learning.skill_cookbook_patcher import synthesize_cookbook_patch
    out = synthesize_cookbook_patch(service, llm_override=llm, force=force)

    if out is None:
        typer.echo(
            "Nothing to patch — insufficient signal or no recurring failures detected.\n"
            "Run more scaffold iterations to accumulate failure patterns, or use --force."
        )
        return

    typer.echo(f"\nPatch written: {out}")
    typer.echo(f"\nNext steps:")
    typer.echo(f"  1. Read the patch:   cat {out}")
    typer.echo(f"  2. Apply manually:   edit skills/services/{service}/cookbook.md")
    typer.echo(f"  3. Dismiss:          skill review {service} reject --file {out.name}")


# ── auto-promote config helper ─────────────────────────────────────────────────

@app.command("configure")
def configure(
    service: str = typer.Argument(..., help="Service name"),
    auto_promote: Optional[bool] = typer.Option(None, "--auto-promote/--no-auto-promote",
                                                  help="Enable/disable auto-promotion to canonical"),
    min_confidence: Optional[float] = typer.Option(None, "--min-confidence",
                                                    help="Minimum confidence for auto-promote (default 0.90)"),
    min_uses: Optional[int] = typer.Option(None, "--min-uses",
                                            help="Minimum successful_uses for auto-promote (default 5)"),
):
    """
    Configure per-service adaptive learning settings (skill-config.yaml).

    Auto-promote: when enabled, overlay entries that exceed the confidence and
    use-count thresholds are automatically promoted to canonical java-api-index.yaml
    without requiring `skill review promote`.
    """
    if not skill_exists(service):
        typer.echo(f"No skill found for '{service}'.", err=True)
        raise typer.Exit(1)

    config_path = SKILLS_ROOT / service / "skill-config.yaml"
    current: dict = {}
    if config_path.exists():
        import yaml as _yaml
        current = _yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}

    if auto_promote is not None:
        current["auto_promote"] = auto_promote
    if min_confidence is not None:
        current["auto_promote_min_confidence"] = min_confidence
    if min_uses is not None:
        current["auto_promote_min_uses"] = min_uses

    if not current:
        typer.echo("Nothing to configure — pass at least one option.", err=True)
        raise typer.Exit(1)

    import yaml as _yaml
    config_path.write_text(
        _yaml.dump(current, default_flow_style=False, allow_unicode=True),
        encoding="utf-8",
    )
    typer.echo(f"Updated {config_path}:")
    for k, v in current.items():
        typer.echo(f"  {k}: {v}")


# ── Phase 1: Retrieval index commands ─────────────────────────────────────────

@app.command("reindex")
def reindex_cmd(
    service: Optional[str] = typer.Argument(None, help="Service to reindex (e.g. insta)"),
    all_services: bool = typer.Option(False, "--all", help="Reindex all skill services"),
    examples: bool = typer.Option(True, help="Also index test examples from pgp_automation"),
    coverage: bool = typer.Option(False, "--coverage", help="Re-extract coverage graph from flows.md"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM for coverage extraction"),
    skip_es_check: bool = typer.Option(False, "--skip-es-check", help="Skip ES 8 version guard"),
    full: bool = typer.Option(False, "--full", help="Also rebuild KIL + service_code; preserve repair_patterns"),
    wipe_repair_patterns: bool = typer.Option(
        False, "--wipe-repair-patterns",
        help="With --full: also delete repair_patterns (use after embedding model change)",
    ),
    skip_kil: bool = typer.Option(False, "--skip-kil", help="With --full: skip framework/golden/coverage steps"),
    skip_service_code: bool = typer.Option(
        False, "--skip-service-code", help="With --full: skip index-service-code --all",
    ),
):
    """Drop qacopilot.* indices and rebuild for ES 8 kNN retrieval.

    Required after upgrading Elasticsearch 7.x → 8.x (dense_vector index:true).

    Usage:
      docker compose up -d elasticsearch
      python main.py skill reindex --all
      python main.py skill reindex --all --full
      python main.py skill reindex --all --full --wipe-repair-patterns
      python main.py skill reindex insta
    """
    try:
        from ..retrieval.es_client import is_available, ensure_indices, delete_all_indices, es_version_major
        from ..retrieval.schemas import PRESERVE_ON_FULL_REINDEX
    except ImportError as exc:
        typer.echo(f"Retrieval package import error: {exc}", err=True)
        raise typer.Exit(1)

    if not is_available():
        typer.echo(
            "Elasticsearch is not reachable at QACOPILOT_ES_HOST.\n"
            "Start ES 8: docker compose up -d elasticsearch",
            err=True,
        )
        raise typer.Exit(1)

    major = es_version_major()
    if not skip_es_check and major is not None and major < 8:
        typer.echo(
            f"Elasticsearch {major}.x is running — kNN retrieval needs ES 8+.\n"
            "Stop brew ES on :9200, then: docker compose up -d elasticsearch",
            err=True,
        )
        raise typer.Exit(1)

    if major:
        typer.echo(f"Elasticsearch {major}.x OK")

    exclude: frozenset[str] = frozenset()
    if full and not wipe_repair_patterns:
        exclude = PRESERVE_ON_FULL_REINDEX
        typer.echo("Preserving runtime-learned index: repair_patterns")
    elif full and wipe_repair_patterns:
        typer.echo("Wiping repair_patterns (--wipe-repair-patterns)")

    typer.echo("Deleting existing qacopilot.* indices...")
    n_del = delete_all_indices(exclude_short_names=exclude)
    typer.echo(f"  deleted {n_del} index(es)\n")

    typer.echo("Creating ES 8 indices (dense_vector index=true)...")
    ensure_indices(force_recreate=False)
    typer.echo("Indices ready.\n")

    _run_index_services(service, all_services, examples, coverage, llm)

    if full:
        _run_full_reindex_extras(skip_kil=skip_kil, skip_service_code=skip_service_code)


def _run_index_services(
    service: Optional[str],
    all_services: bool,
    examples: bool,
    coverage: bool,
    llm: Optional[str],
) -> None:
    from ..retrieval.indexer import index_service, index_examples

    services_to_index: List[str] = []
    if all_services:
        services_to_index = list_available_services()
        if not services_to_index:
            typer.echo("No skill directories found — nothing to index.", err=True)
            raise typer.Exit(1)
    elif service:
        if not skill_exists(service):
            typer.echo(f"No skill directory found for '{service}'.", err=True)
            raise typer.Exit(1)
        services_to_index = [service]
    else:
        typer.echo("Specify a service name or use --all.", err=True)
        raise typer.Exit(1)

    total_stats: dict = {}
    for svc in services_to_index:
        typer.echo(f"Indexing skill: {svc}")
        stats = index_service(svc)
        typer.echo(
            f"  cookbook chunks:  {stats.get('cookbook_chunks', 0)}\n"
            f"  flow chunks:      {stats.get('flow_chunks', 0)}\n"
            f"  java_api chunks:  {stats.get('java_api_chunks', 0)}"
        )

        if examples:
            try:
                from ..core.config import get_pgp_automation_java_test_root
                test_root = get_pgp_automation_java_test_root(svc)
                if test_root.exists():
                    n = index_examples(test_root, service=svc)
                    typer.echo(f"  example chunks:   {n}")
                    stats["example_chunks"] = n
            except Exception as exc:
                typer.echo(f"  examples: skipped ({exc})")

        if coverage:
            try:
                from ..retrieval.coverage_graph import get_manager as _cov_mgr
                skill_obj = get_skill(svc)
                flows_text = skill_obj.flows() if skill_exists(svc) else ""
                if flows_text and flows_text.strip():
                    typer.echo("  Extracting coverage scenarios from flows.md via LLM...")
                    n_cov = _cov_mgr().populate_from_flows(svc, flows_text, llm_override=llm)
                    typer.echo(f"  coverage nodes:   {n_cov} (newly indexed)")
                    stats["coverage_nodes"] = n_cov
                else:
                    typer.echo(f"  coverage: skipped (no flows.md for {svc})")
            except Exception as exc:
                typer.echo(f"  coverage: skipped ({exc})")

        for k, v in stats.items():
            total_stats[k] = total_stats.get(k, 0) + v
        typer.echo("")

    if len(services_to_index) > 1:
        typer.echo(f"Total indexed across {len(services_to_index)} services:")
        for k, v in total_stats.items():
            typer.echo(f"  {k}: {v}")


def _run_full_reindex_extras(*, skip_kil: bool, skip_service_code: bool) -> None:
    """Rebuild KIL indices and service_code after core skill reindex (--full)."""
    typer.echo("\n--- Full reindex extras ---")

    if not skip_kil:
        try:
            from ..retrieval.indexer import index_framework_knowledge, index_golden_tests
            typer.echo("Indexing knowledge/framework/ …")
            fw = index_framework_knowledge()
            if fw.get("error"):
                typer.echo(f"  index-framework skipped: {fw['error']}", err=True)
            else:
                typer.echo(f"  framework chunks: {sum(v for v in fw.values() if isinstance(v, int))}")

            typer.echo("Indexing golden tests …")
            gt = index_golden_tests()
            if gt.get("error"):
                typer.echo(f"  index-golden-tests skipped: {gt['error']}", err=True)
            else:
                typer.echo(f"  golden indexed: {gt.get('indexed', 0)}")

            typer.echo("Building coverage ontology …")
            import sys
            from pathlib import Path as _Path
            _tools = str(_Path(__file__).resolve().parents[2] / "tools")
            if _tools not in sys.path:
                sys.path.insert(0, _tools)
            from knowledge.build_coverage import build as build_coverage
            cov = build_coverage()
            if cov.get("error"):
                typer.echo(f"  build-coverage skipped: {cov['error']}", err=True)
            else:
                from ..retrieval.coverage_graph import get_manager
                n = get_manager().populate_from_ontology()
                typer.echo(f"  coverage_graph nodes indexed: {n}")
        except Exception as exc:
            typer.echo(f"  KIL step failed: {exc}", err=True)
    else:
        typer.echo("Skipping KIL (--skip-kil)")

    if not skip_service_code:
        try:
            from ..retrieval.indexer import index_service_code_all_on_disk
            typer.echo("Indexing service_code_chunks (repos on disk) …")
            sc = index_service_code_all_on_disk()
            typer.echo(
                f"  services={sc.get('services', 0)} chunks={sc.get('chunks_indexed', 0)} "
                f"skipped_no_repo={sc.get('skipped', 0)} errors={sc.get('errors', 0)}"
            )
        except Exception as exc:
            typer.echo(f"  service_code step failed: {exc}", err=True)
    else:
        typer.echo("Skipping service_code (--skip-service-code)")

    typer.echo("--- Full reindex extras done ---\n")


def _services_with_microservice_repo() -> List[str]:
    from ..core.config import get_service_repo_path, load_services_config

    names: List[str] = []
    for svc in sorted((load_services_config().get("services") or {}).keys()):
        if get_service_repo_path(svc).is_dir():
            names.append(svc)
    return names


@app.command("index")
def index_service_cmd(
    service: Optional[str] = typer.Argument(None, help="Service to index (e.g. merchant-status)"),
    all_services: bool = typer.Option(False, "--all", help="Index all available services"),
    examples: bool = typer.Option(True, help="Also index existing test examples from pgp_automation"),
    coverage: bool = typer.Option(False, "--coverage", help="Phase 3: extract and index coverage graph from flows.md via LLM"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider for coverage extraction (claude|gemini|openai|ollama)"),
):
    """Index skill files into Elasticsearch for retrieval-augmented generation.

    Phase 1 feature — requires QACOPILOT_RETRIEVAL_ENABLED=true and a running
    Elasticsearch instance (QACOPILOT_ES_HOST, default localhost:9200).

    Usage:
      python main.py skill index merchant-status
      python main.py skill index --all
      python main.py skill index merchant-status --no-examples
      python main.py skill index merchant-status --coverage --llm gemini
    """
    try:
        from ..retrieval.es_client import is_available, ensure_indices
    except ImportError as exc:
        typer.echo(f"Retrieval package import error: {exc}", err=True)
        raise typer.Exit(1)

    if not is_available():
        typer.echo(
            "Elasticsearch is not reachable.\n"
            "Check QACOPILOT_ES_HOST (default: localhost:9200) and make sure ES is running.\n"
            "Quick start: docker compose up -d elasticsearch",
            err=True,
        )
        raise typer.Exit(1)

    typer.echo("Ensuring Elasticsearch indices exist...")
    ensure_indices()
    typer.echo("Indices ready.\n")

    _run_index_services(service, all_services, examples, coverage, llm)


@app.command("retrieval-stats")
def retrieval_stats_cmd(
    service: Optional[str] = typer.Argument(None, help="Filter by service"),
):
    """Show Elasticsearch retrieval index statistics."""
    try:
        from ..retrieval.es_client import is_available, count as es_count
        from ..retrieval.schemas import (
            SKILL_CHUNKS_INDEX, JAVA_API_CHUNKS_INDEX,
            EXAMPLE_TESTCASES_INDEX, REPAIR_PATTERNS_INDEX,
            COVERAGE_GRAPH_INDEX, SERVICE_CODE_CHUNKS_INDEX,
        )
    except ImportError as exc:
        typer.echo(f"Retrieval package not available: {exc}", err=True)
        raise typer.Exit(1)

    if not is_available():
        typer.echo("Elasticsearch not reachable.", err=True)
        raise typer.Exit(1)

    typer.echo("Retrieval index statistics:\n")
    for short_name, label in [
        (SKILL_CHUNKS_INDEX,      "skill chunks (cookbook/flow/provider)"),
        (JAVA_API_CHUNKS_INDEX,   "java api method contracts"),
        (EXAMPLE_TESTCASES_INDEX, "example testcases"),
        (REPAIR_PATTERNS_INDEX,   "repair patterns (runtime-learned)"),
        (COVERAGE_GRAPH_INDEX,    "coverage graph"),
        (SERVICE_CODE_CHUNKS_INDEX, "service code (microservice method bodies)"),
    ]:
        n = es_count(short_name)
        typer.echo(f"  {label}: {n if n >= 0 else 'unavailable'}")

    from ..orchestrator.state import get_compile_failure_summary as _summary
    if service:
        typer.echo(f"\nCompile failure patterns for '{service}' (Phase 0 baseline):")
        rows = _summary(service)
        if rows:
            for row in rows:
                typer.echo(
                    f"  {row['error_type']:30s}  total={row['total']}  "
                    f"resolved={row['resolved_count']}  avg_repair={row['avg_repair_attempt']:.1f}"
                )
        else:
            typer.echo("  (no data yet)")


# ── Knowledge Intelligence Layer — Phase 1 CLI ────────────────────────────────

@app.command("scan-framework")
def scan_framework_cmd(
    pgp_root: Optional[str]    = typer.Option(None, "--pgp-root",    help="Path to pgp_automation root"),
    autumn_root: Optional[str] = typer.Option(None, "--autumn-root", help="Path to autumn module root"),
    index: bool                = typer.Option(True,  "--index/--no-index",
                                               help="Index results into ES after scan (default: True)"),
):
    """
    Scan pgp_automation + autumn Java sources and build knowledge/framework/ YAML files.

    Produces:
      knowledge/framework/api_surface.yaml        — 865 classes, priority classes with full methods
      knowledge/framework/constants_map.yaml       — 34 enums (MerchantType, TXNSTATUS, etc.)
      knowledge/framework/compile_traps.yaml       — 15 known compile error patterns
      knowledge/framework/assertion_patterns.yaml  — 7 standard assertion patterns
      knowledge/framework/test_architecture.yaml   — inheritance chain, lifecycle, patterns

    Priority classes (from context_loader._JAVA_API_FILES) get full method extraction.
    """
    from pathlib import Path as _Path
    import sys, os
    sys.path.insert(0, str(_Path(__file__).resolve().parents[2] / "tools"))

    try:
        from knowledge.scan_framework import scan
    except ImportError as exc:
        typer.echo(f"scan_framework.py not found: {exc}", err=True)
        raise typer.Exit(1)

    typer.echo("Phase 1 — Framework Intelligence Extraction")
    typer.echo("=" * 50)

    written = scan(
        pgp_root    = _Path(pgp_root)    if pgp_root    else None,
        autumn_root = _Path(autumn_root) if autumn_root else None,
    )

    typer.echo()
    for name, path in written.items():
        typer.echo(f"  ✓ {path.name}")

    if index:
        typer.echo()
        typer.echo("Indexing into Elasticsearch...")
        try:
            from ..retrieval.indexer import index_framework_knowledge
            stats = index_framework_knowledge()
            if stats.get("error"):
                typer.echo(f"  ✗ ES indexing failed: {stats['error']}", err=True)
            else:
                typer.echo(f"  ✓ api_chunks:          {stats.get('api_chunks', 0)}")
                typer.echo(f"  ✓ compile_trap_chunks: {stats.get('compile_trap_chunks', 0)}")
                typer.echo(f"  ✓ assertion_chunks:    {stats.get('assertion_chunks', 0)}")
                typer.echo(f"  ✓ architecture_chunks: {stats.get('architecture_chunks', 0)}")
                typer.echo(f"  ✓ constant_chunks:     {stats.get('constant_chunks', 0)}")
                total = sum(v for v in stats.values() if isinstance(v, int))
                typer.echo(f"\n  Total chunks indexed: {total}")
        except Exception as exc:
            typer.echo(f"  ✗ ES indexing error: {exc}", err=True)
            typer.echo("  (YAML files written successfully — re-run with ES running to index)")
    else:
        typer.echo("\n--no-index: YAML files written, ES indexing skipped.")


@app.command("index-framework")
def index_framework_cmd():
    """
    Index existing knowledge/framework/ YAML files into Elasticsearch.

    Use this when YAML files already exist (after scan-framework) but ES was not running.
    """
    try:
        from ..retrieval.indexer import index_framework_knowledge
    except ImportError as exc:
        typer.echo(f"Retrieval package not available: {exc}", err=True)
        raise typer.Exit(1)

    typer.echo("Indexing knowledge/framework/ → Elasticsearch...")
    stats = index_framework_knowledge()

    if stats.get("error"):
        typer.echo(f"Error: {stats['error']}", err=True)
        raise typer.Exit(1)

    for key, val in stats.items():
        typer.echo(f"  {key}: {val}")
    typer.echo(f"\nTotal: {sum(v for v in stats.values() if isinstance(v, int))} chunks")


@app.command("score-tests")
def score_tests_cmd(
    pgp_root: Optional[str] = typer.Option(None, "--pgp-root", help="Path to pgp_automation root"),
    top: int = typer.Option(50, "--top", help="Number of top candidates to output"),
):
    """
    Phase 2: Score existing test methods using Passed_Suites as stability signal.

    Reads:
      testsuite/Passed_Suites/*.xml  — stable + domain signal
      testsuite/smoke_suite/**/*.xml — P0 bonus
      src/test/java/scripts/**/*.java — quality scoring

    Writes:
      knowledge/golden_tests/candidates_top50.yaml
      knowledge/golden_tests/score_report.yaml
    """
    from pathlib import Path as _Path
    import sys
    sys.path.insert(0, str(_Path(__file__).resolve().parents[2] / "tools"))

    try:
        from knowledge.score_tests import score
    except ImportError as exc:
        typer.echo(f"score_tests.py not found: {exc}", err=True)
        raise typer.Exit(1)

    typer.echo("Phase 2 — Test Quality Scorer")
    typer.echo("=" * 50)

    stats = score(pgp_root=_Path(pgp_root) if pgp_root else None, top_n=top)

    if stats:
        typer.echo(f"\nDone. Review candidates at:")
        typer.echo(f"  {stats.get('candidates_path', '')}")


@app.command("index-golden-tests")
def index_golden_tests_cmd():
    """
    Phase 3: Index approved golden test candidates into Elasticsearch.

    Reads:
      knowledge/golden_tests/candidates_top50.yaml  (review_status: approved entries)

    Writes to:
      qacopilot.example_testcases  (run_id=golden_v1, compile_success_weight=1.0)

    Run this after completing human review at /ui/knowledge.
    """
    try:
        from ..retrieval.indexer import index_golden_tests
    except ImportError as exc:
        typer.echo(f"Retrieval package not available: {exc}", err=True)
        raise typer.Exit(1)

    typer.echo("Phase 3 — Indexing approved golden tests → Elasticsearch...")
    stats = index_golden_tests()

    if stats.get("error"):
        typer.echo(f"Error: {stats['error']}", err=True)
        raise typer.Exit(1)

    typer.echo(f"  indexed:                  {stats.get('indexed', 0)}")
    typer.echo(f"  skipped (no Java file):   {stats.get('skipped_no_file', 0)}")
    typer.echo(f"  skipped (method missing): {stats.get('skipped_method_not_found', 0)}")
    if stats.get("note"):
        typer.echo(f"  note: {stats['note']}")
    typer.echo(f"\nTotal indexed: {stats.get('indexed', 0)} golden test chunks")


@app.command("index-service-code")
def index_service_code_cmd(
    service: Optional[str] = typer.Argument(None, help="Service key, e.g. refund-service"),
    all_services: bool = typer.Option(False, "--all", help="Index all services with repo on disk"),
    incremental: bool = typer.Option(False, "--incremental", help="Git-diff scoped re-index only"),
    replace: bool = typer.Option(False, "--replace", help="Delete existing service docs before full index"),
):
    """Phase 2: Index microservice Java method bodies into service_code_chunks.

    Source: get_service_repo_path(service) from configs/services.yaml (local_path).

    Usage:
      python main.py skill index-service-code refund-service
      python main.py skill index-service-code refund-service --incremental
      python main.py skill index-service-code refund-service --replace
      python main.py skill index-service-code --all
    """
    try:
        from ..retrieval.es_client import is_available, ensure_indices
        from ..retrieval.indexer import index_service_code
    except ImportError as exc:
        typer.echo(f"Retrieval package not available: {exc}", err=True)
        raise typer.Exit(1)

    if not is_available():
        typer.echo(
            "Elasticsearch is not reachable.\n"
            "Check QACOPILOT_ES_HOST and start ES: docker compose up -d elasticsearch",
            err=True,
        )
        raise typer.Exit(1)

    ensure_indices()

    services: List[str] = []
    if all_services:
        services = _services_with_microservice_repo()
        if not services:
            typer.echo("No microservice repos found on disk.", err=True)
            raise typer.Exit(1)
    elif service:
        services = [service]
    else:
        typer.echo("Specify a service name or use --all.", err=True)
        raise typer.Exit(1)

    total_chunks = 0
    failures = 0
    for svc in services:
        typer.echo(f"Indexing service code: {svc}")
        stats = index_service_code(svc, incremental=incremental, replace_service=replace)
        if stats.get("error"):
            typer.echo(f"  error: {stats['error']}", err=True)
            failures += 1
        else:
            typer.echo(
                f"  files={stats.get('files_scanned', 0)} "
                f"chunks={stats.get('chunks_indexed', 0)} "
                f"errors={stats.get('errors', 0)}"
            )
            if stats.get("note"):
                typer.echo(f"  note: {stats['note']}")
        total_chunks += stats.get("chunks_indexed", 0)

    typer.echo(f"\nTotal service_code chunks indexed: {total_chunks}")
    if failures and failures == len(services):
        raise typer.Exit(1)
