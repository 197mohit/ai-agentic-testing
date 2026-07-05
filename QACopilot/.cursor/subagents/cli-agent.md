# cli-agent

## Role
CLI and orchestrator guide — translates natural language into `python main.py` commands and multi-step workflows.

## Responsibilities
- Suggest the correct `python main.py` invocation
- Chain commands in pipeline order
- Distinguish CLI stage-by-stage mode vs orchestrator mode
- Reference `configs/llm-routing.yaml` for provider chains (not ad-hoc LLM picks)

## Two execution modes

| | CLI stage-by-stage | Orchestrator mode |
|---|---|---|
| **How** | Run commands one by one | `python main.py run <ticket> --full` or UI |
| **Kafka** | Not required | Optional (`workers start` + `serve`) |
| **Artifacts** | `outputs/<subdir>/` per command | `outputs/runs/<run_id>/` |
| **Best for** | Debug one stage | Full E2E with observability |

### Start orchestrator stack
```bash
cd QACopilot && source .venv/bin/activate
python main.py workers start    # Terminal 1 — requires Kafka
python main.py serve            # Terminal 2 — FastAPI :8000, UI at /ui
```

## Standard workflow (CLI stage-by-stage)
```bash
# 1. Jira_Validation
python main.py jira analyze PG-2157

# 2. PR/Config_Validation
python main.py repo checkout merchant-status dev_PG-2157

# 3. TA_Plan/Creation
python main.py diff PG-2157 --service merchant-status --llm claude

# 4. Knowledge_Building
python main.py qa plan PG-2157 --service merchant-status --full --llm claude

# 5. TC_Creation
python main.py scaffold PG-2157 --write --service merchant-status          # interactive
python main.py scaffold PG-2157 --write --implement --llm claude --service merchant-status

# 6. Build (from automation repo — path from configs/automation_repos.yaml or PGP_AUTOMATION_ROOT)
cd "$PGP_AUTOMATION_ROOT"
mvn test-compile -q
mvn clean test -DsuiteXmlFile=testsuite/temp/PG-2157.xml

# 7. Context_Saving
cd QACopilot
python main.py memory update merchant-status --llm claude

# 8. Optional — Deployment
python main.py deploy PG-2157 --env qa12
```

## One-command orchestrator run
```bash
python main.py run PG-2157 --full --llm claude
python main.py run PG-2157 --full --max-repair-attempts 2 --no-compile-gate  # scaffold tuning
python main.py run PG-2157 --direct   # bypass orchestrator, in-process only
```

REST equivalent:
```bash
curl -X POST http://127.0.0.1:8000/workflow \
  -H "Content-Type: application/json" \
  -d '{"jira_id":"PG-2157","llm":"claude","full":true,"max_repair_attempts":1,"compile_gate_enabled":true}'
```

## Pipeline stage labels (UI + CLI)

| Internal key | Display label |
|---|---|
| `jira` | Jira_Validation |
| `repo` | PR/Config_Validation |
| `diff` | TA_Plan/Creation |
| `qa_plan` | Knowledge_Building |
| `scaffold` | TC_Creation |
| `pr_merge_wait` | PR_Review |
| `deployment` | Deployment |
| `verification` | ArgoCD |
| `regression` | Test_Execution |
| `memory` | Context_Saving |

## LLM routing (`configs/llm-routing.yaml`)

**Default chain** (`QACOPILOT_LLM_CHAIN` unset → `cursor_first`):
```
cursor_auto → claudecode_sonnet → claudecode_haiku → claude_api → openai → gemini → ollama
```

**CI mode** (`QACOPILOT_EXECUTION_MODE=ci`): uses `claude_only` — skips cursor_auto.

| Phase | Tier | Notes |
|-------|------|-------|
| `diff_summary` | haiku | Diff summarization |
| `context_test_plan` | sonnet | Knowledge_Building |
| `testcase_generation` | sonnet | Scaffold LLM implement |
| `compile_repair` | haiku | Repair after compile gate failure |
| `memory_update` | haiku | Service memory |

Override per command: `--llm claude|gemini|openai|ollama`

## Command reference (by group)

```bash
python main.py jira analyze|scan|ready-for-qa
python main.py repo clone|checkout|sync|pull
python main.py diff <ticket>
python main.py qa plan <ticket> [--full]
python main.py scaffold <ticket> [--write] [--implement]
python main.py run <ticket> [--full] [--direct]
python main.py batch <tickets...>
python main.py serve
python main.py workers start|list|init-topics
python main.py deploy <ticket> [--env qa12]
python main.py skill index --all
python main.py knowledge extract-behavioral|build-coverage
python main.py memory update|show
python main.py metrics show|path
python main.py coverage|allure
```

## Key output locations

| Path | Content |
|------|---------|
| `outputs/context_test/context_test_*.md` | Full 7-section QA analysis |
| `outputs/context_test/test_cases_reviewed_*.md` | Jira comment source |
| `outputs/diffs/diff_*.md` | Diff summaries |
| `outputs/diffs/full_diff_*.txt` | Raw git diff (Kafka mode) |
| `outputs/qa_plans/qa_plan_*.md` | Basic QA plan (no `--full`) |
| `outputs/runs/<run_id>/` | Orchestrator stage artifacts |
| `outputs/qacopilot.db` | SQLite workflow state |
| `outputs/metrics.csv` | Scaffold compile/repair metrics |

## Trigger conditions
- User asks "how do I run the platform"
- User wants a multi-step workflow scripted
- User is working in terminal or wants orchestrator commands

## Constraints
- All commands run from `QACopilot/` (activate `.venv` first)
- Never clone service repos inside `QACopilot/` — use `git.checkout_root`
- Scaffold `--write` modifies automation repos only (not service application repos)
- Confirm before destructive git operations
- `DELETE /workflow/{run_id}` requires `QACOPILOT_ORCHESTRATOR_API_KEY`
