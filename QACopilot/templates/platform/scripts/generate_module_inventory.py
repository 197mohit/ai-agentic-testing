#!/usr/bin/env python3
"""
Regenerate docs/qacopilot_module_inventory.json + docs/MODULE_INVENTORY_HINGLISH.md

Run from QACopilot root:
  python platform/scripts/generate_module_inventory.py
"""
from __future__ import annotations

import ast
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # QACopilot/
PKG = ROOT / "platform" / "qacopilot"
DOCS = ROOT / "docs"


def first_line(doc: str | None) -> str:
    if not doc:
        return ""
    for line in doc.strip().splitlines():
        s = line.strip()
        if s:
            return s[:280]
    return ""


def hinglish_description(module: str, file: str, doc_en: str) -> str:
    """Short Hinglish line for humans; English doc stays in docstring_one_liner_en."""
    d = doc_en or "source mein detailed docstring missing"
    base = module.rsplit(".", 1)[-1]

    # Overrides (clear intent)
    special = {
        "cli": "Typer ka root — `python main.py` se yahi `jira`/`repo`/`run` sab register hote hain.",
        "run": "Full pipeline trigger — pehle orchestrator try, warna direct agents thread mein.",
        "serve": "FastAPI + SQLite server start — `/workflow` aur `/ui` yahi se.",
        "router": "LLM provider pick karta hai — claude/openai/gemini/ollama + missing key pe offline.",
        "context_loader": "Saari markdown / .mdc context jodta hai — LLM se pehle mandatory read.",
        "config": "YAML + `.env` load — paths jaise `pgRepos`, `pgp_automation` yahi resolve.",
        "context_test_agent": "Deep QA analysis (7-section style) — diff + ticket se test suggestions.",
        "scaffold_agent": "Java + TestNG scaffold — `pgp_automation` mein files likhne ka orchestration.",
        "test_impl_agent": "Stub ke baad full Java body LLM se generate karne wala agent.",
        "java_generator": "Parsed test cases se Java source string banata hai.",
        "test_parser": "context-test markdown ko structured `TestCase` objects mein todta hai.",
        "testng_xml_generator": "Maven/TestNG suite XML template — existing repo format match.",
        "pgp_git_client": "Sirf `pgp_automation` repo par git ops — scaffold branch/commit flow.",
        "run_state": "Ek `run_id` ke neeche artifacts (`outputs/runs/...`) correlate karta hai.",
        "app": "REST API — `/workflow` POST se run queue, Kafka ya direct runner.",
        "runner": "In-process sequential pipeline — jira → diff → qa_plan → memory (SQLite events).",
        "publisher": "Kafka topics par events push — disabled ho to no-op.",
        "dlq_consumer": "DLQ topic sunta hai — SQLite mein dead events + requeue support.",
        "state": "SQLite schema — runs, stage events, DLQ rows.",
        "schema": "`QACopilotEvent` dataclass — saare workers ka common envelope.",
        "base_worker": "Consumer loop, retry, DLQ — baaki workers isi par build.",
        "jira_worker": "Pehla Kafka stage — ticket fetch karke `jira.fetched` emit.",
        "repo_worker": "Branch checkout — `repo.ready` tak le jata hai.",
        "diff_worker": "Git diff + LLM summary — `diff.done` emit.",
        "qa_worker": "QA plan ya context-test — `qa.plan.done` emit.",
        "scaffold_worker": "Scaffold run — Java files + branch `pgp_automation` par.",
        "memory_worker": "`memory/<service>.md` LLM se refresh — pipeline ka last automated step.",
        "jira_agent": "Jira ticket fetch + enrich — branch/PR/dev-status hints yahan se downstream ko jaate hain.",
        "repo_agent": "Git clone/checkout/pull — `services.yaml` + `~/pgRepos` layout; service repo sync yahi.",
        "pr_agent": "Service repo par diff + LLM summary — QA / context-test ke prompts ka input.",
        "qa_agent": "Short QA plan markdown — ticket + diff summary se test ideas.",
        "memory_agent": "`memory/<service>.md` read/write — har run ke baad service context update.",
        "coverage_agent": "Coverage gaps analysis — service/module level LLM-assisted report.",
        "allure_agent": "AllureAIAnalyzer delegate — reports path se read/summarize.",
        "context_agent": "Project context files load/synthesize — LLM prompt stuffing helper.",
    }
    if base in special:
        return special[base]

    # Folder-based Hinglish
    if ".agents." in module:
        return f"Agent `{base}` — business logic + LLM calls; English: {d[:120]}"
    if ".commands." in module:
        return f"CLI command module `{base}` — Typer se user invoke karta hai; English: {d[:120]}"
    if ".core." in module:
        return f"Core library `{base}` — shared plumbing (API/git/config); English: {d[:120]}"
    if ".llm." in module:
        return f"LLM layer `{base}` — model vendor abstraction; English: {d[:120]}"
    if ".orchestrator." in module:
        return f"Orchestrator `{base}` — server/pipeline glue; English: {d[:120]}"
    if ".workers." in module:
        return f"Kafka worker `{base}` — async stage; English: {d[:120]}"
    if ".events." in module:
        return f"Event schema `{base}` — Kafka payload typing; English: {d[:120]}"
    if ".utils." in module:
        return f"Utils `{base}` — chhota helper; English: {d[:120]}"
    if module == "qacopilot.__init__":
        return "Package root — QACopilot Python product ka namespace; version/docs yahi anchor."
    return f"Module `{module}` — pipeline ka hissa; English: {d[:120]}"


def main() -> None:
    items = []
    for path in sorted(PKG.rglob("*.py")):
        rel_platform = path.relative_to(ROOT / "platform").as_posix()
        mod_parts = path.relative_to(PKG).with_suffix("").parts
        mod_name = "qacopilot." + ".".join(mod_parts)

        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text)
            doc = ast.get_docstring(tree) or ""
        except SyntaxError:
            doc = ""

        doc_en = first_line(doc)
        items.append(
            {
                "module": mod_name,
                "file": rel_platform,
                "docstring_one_liner_en": doc_en,
                "description_hinglish": hinglish_description(mod_name, rel_platform, doc_en),
            }
        )

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generator": "platform/scripts/generate_module_inventory.py",
        "package_root": "platform/qacopilot",
        "entrypoints": [
            "python main.py (repo root) → qacopilot.cli:app",
            "python platform/main.py → same",
        ],
        "notes_hinglish": "Machine ke liye `docstring_one_liner_en` + `description_hinglish` dono rakhe — English source-of-truth code se, Hinglish quick human scan ke liye.",
    }

    DOCS.mkdir(parents=True, exist_ok=True)
    out_json = DOCS / "qacopilot_module_inventory.json"
    payload = {"meta": meta, "modules": items}
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Markdown companion (Hinglish narrative + table)
    lines = [
        "# QACopilot — module inventory (Hinglish + machine JSON)",
        "",
        "> **JSON (machine-readable):** [`qacopilot_module_inventory.json`](qacopilot_module_inventory.json) — `meta` + `modules[]` with `module`, `file`, `docstring_one_liner_en`, `description_hinglish`.",
        "> **Regenerate:** `python platform/scripts/generate_module_inventory.py` (QACopilot root se).",
        "",
        "## Kyun useful hai",
        "",
        "- **Onboarding:** naye developer ko pure `platform/qacopilot` ka map ek jagah.",
        "- **Automation:** CI / docs bot JSON read karke coverage ya drift check kar sakta hai.",
        "- **Hinglish column:** Roman Hindi + English mix — standup / team doc ke liye fast recall.",
        "",
        f"## Snapshot ({meta['generated_at']})",
        "",
        "| Module | File | English (1st line of docstring) | Hinglish (short) |",
        "|--------|------|-----------------------------------|------------------|",
    ]
    for it in items:
        mod = it["module"]
        fi = it["file"]
        en = (it["docstring_one_liner_en"] or "—").replace("|", "\\|")
        hi = it["description_hinglish"].replace("|", "\\|")
        lines.append(f"| `{mod}` | `{fi}` | {en} | {hi} |")

    lines.extend(
        [
            "",
            "## Convention",
            "",
            "- **`module`:** import-style dotted path (`qacopilot.orchestrator.app`).",
            "- **`file`:** repo-relative path under `platform/`.",
            "- **`docstring_one_liner_en`:** module-level docstring ki pehli non-empty line (truncate).",
            "- **`description_hinglish`:** human hint — code ka substitute nahi; detail ke liye source padho.",
            "",
        ]
    )

    (DOCS / "MODULE_INVENTORY_HINGLISH.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {out_json} ({len(items)} modules)")
    print(f"Wrote {DOCS / 'MODULE_INVENTORY_HINGLISH.md'}")


if __name__ == "__main__":
    main()
