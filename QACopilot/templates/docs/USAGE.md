# QACopilot usage

For the **end-to-end workflow** (Jira → repo checkout → diff → `qa plan --full` → scaffold → review → Maven → memory → commit), see **[OverallFlow.md](OverallFlow.md)**.

## Setup

```bash
cd QACopilot
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r platform/requirements.txt
cp .env.example .env        # edit: JIRA_*, Bitbucket, LLM keys
```

## Environment variables

| Variable | Purpose |
|----------|---------|
| `JIRA_EMAIL`, `JIRA_TOKEN` | Atlassian REST |
| `JIRA_BASE_URL` | Optional; else `integrations.yaml` jira.url |
| `BITBUCKET_USERNAME`, `BITBUCKET_APP_PASSWORD` | HTTPS Git if needed |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` | LLM providers |
| `OLLAMA_HOST` | Default `http://localhost:11434` |
| **`PGP_AUTOMATION_ROOT`** | Absolute path to **`pgp_automation`** module (required if not auto-detected) |
| **`PG_AUTOMATION_MONOREPO_ROOT`** | Optional repo root containing `PROJECT_CONTEXT.md`, `AllureAIAnalyzer`, etc. |
| **`ALLURE_ANALYZER_ROOT`** | Path to AllureAIAnalyzer checkout |
| **`JENKINSMCP_ROOT`** | Path to JenkinMCP repo checkout. Auto-detected as `../JenkinMCP` sibling if not set. Required for `deploy` command. |
| Jenkins creds | Stored in **JenkinMCP's `.env`** (`JENKINS_URL`, `JENKINS_USER`, `JENKINS_API_TOKEN`) — QACopilot reads from there automatically. |

## CLI (Typer)

Run from **`QACopilot/`**:

```bash
python main.py jira scan
python main.py jira analyze PG-2157
python main.py repo clone merchant-status          # uses services.yaml
python main.py repo clone <url> <dir-name>         # ad-hoc under checkout_root
python main.py repo checkout merchant-status feature/PG-2157-fix
python main.py repo sync merchant-status
python main.py repo pull merchant-status
python main.py diff PG-2157
python main.py qa plan PG-2157 --llm gemini
python main.py coverage merchant-status
python main.py allure latest
python main.py allure analyze current.zip prev.zip UPI_Suite
python main.py memory update merchant-status
python main.py scaffold PG-4027
python main.py run PG-4027 --full --llm gemini
python main.py run PG-4027 --full --llm gemini --max-repair-attempts 2 --no-compile-gate
python main.py metrics show
python main.py metrics path
```

### Full pipeline (`run`) — orchestrator + Kafka

When **`serve`** + **`workers start`** are running, **`python main.py run <ticket>`** posts to **`POST /workflow`**. With **`--full`**, workers run **scaffold** after context-test. These JSON fields are forwarded into Kafka **`metadata`** and then into **`ScaffoldAgent`**:

| Field | Type | Default | Meaning |
|-------|------|---------|---------|
| `max_repair_attempts` | int | `1` | After a compile failure (`mvn -q test-compile`), how many LLM repair regenerations (0–2). |
| `compile_gate_enabled` | bool | `true` | Set `false` to skip post-write compile (same as CLI **`--no-compile-gate`** on `run` / `scaffold`). |

CLI: **`python main.py run TICKET --max-repair-attempts 2`** includes them in **`POST /workflow`** when the orchestrator is up. If the server is down, the CLI falls back to **in-process** mode: with **`--full`**, it still runs **scaffold** locally and applies **`--max-repair-attempts`** / **`--no-compile-gate`**. The explicit **`--direct`** flag also runs scaffold when **`--full`** (it only skips the HTTP orchestrator, not codegen).

Browser UI (**`/ui`**, **`platform/qacopilot/static/index.html`**) matches **`run`** / **`POST /workflow`**: scaffold **max repair** (0–2) and **compile gate** toggle on the New Run form. The dashboard uses a **light** Tailwind layout (gradient page, white cards). On the **Runs** tab, **failed** pipelines show a **short error line** in the row; hover the row for the **full** message or open the detail panel.

### PG test generation (read before `qa plan --full` / scaffold)

- **[`docs/PG_MerchantStatus_TestCookbook.md`](PG_MerchantStatus_TestCookbook.md)** — mandatory patterns for `pgp_automation` TestNG (checkout → `TxnStatus`, `GetPaymentStatus` JSON, TestNG `MerchantType`, no fake `PGPBaseTest` helpers). Referenced from `QACopilot/PROJECT_CONTEXT.md` and injected into **context-test** + **test-impl** LLM prompts.

### Scaffold (`--write`) — compile gate and repair

After files are written, **`mvn -q test-compile`** runs in `pgp_automation` by default. If it fails and you used **`--implement`**, one **repair** regeneration pass may run (feeds compiler errors back to the LLM). PR/commit is skipped when compile still fails.

| Flag | Purpose |
|------|---------|
| `--no-compile-gate` | Skip post-write `mvn -q test-compile` (not recommended for real PRs). |
| `--max-repair-attempts` | `0`–`2` (default `1`) — extra LLM repair passes after a compile failure. |

### Metrics (dogfood)

```bash
python main.py metrics show              # recent rows + aggregate summary
python main.py metrics show -n 50       # last 50 rows
python main.py metrics show --summary   # totals only
python main.py metrics path             # print CSV path
```

Each successful **`scaffold … --write`** (CLI or **ScaffoldWorker** after **`run --full`**) appends one row to **`outputs/metrics.csv`** (compile result, repair attempts, forbidden-token hits, duration, PR URL/error).

## Key output paths

| Path | What's written there |
|------|----------------------|
| `outputs/runs/<run_id>/` | All stage artifacts (orchestrator mode) |
| `outputs/diffs/full_diff_{ticket}_{ts}.txt` | Raw git diff — written by DiffWorker, read by QAWorker before calling the QA agent |
| `outputs/context_test/` | QA plan `--full` output (CLI mode) |
| `outputs/qa_plans/` | Basic QA plan output (CLI mode) |
| `outputs/metrics.csv` | Scaffold dogfood metrics (one row per `scaffold --write`) |
| `memory/<service>.md` | Per-service knowledge updated by memory command / MemoryWorker |
| `outputs/qacopilot.db` | SQLite — workflow_runs, workflow_events, dlq_events |

## Bitbucket / services

Edit `configs/services.yaml`: each service has `clone_url`, `local_path`, `base_branch`, etc. `python main.py repo clone <service>` uses that mapping.

## Cursor

Open `QACopilot` in Cursor. Subagent definitions live in `.cursor/subagents/*.md` — point them at the same CLI commands and context rules as in `CLAUDE.md`.

## Claude Code

Project commands: `.claude/commands/*.md`  
Skills: `.claude/skills/*.md`

## Governance

- Scan/triage before bulk writes.
- No secrets in git; use `.env`.
- Service clones only under configured checkout root, not inside QACopilot.
