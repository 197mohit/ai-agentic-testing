# QACopilot — Complete E2E Workflow

**Jira ticket se test cases tak — har step, command aur agent ka role.**  
QACopilot is a standalone product. CLI aur configs `QACopilot/` ke andar hain; Java/tests `pgp_automation` module mein (path set karo `configs/integrations.yaml` ya `PGP_AUTOMATION_ROOT` env var se).

Quick reference for install, env vars, and command list: **[USAGE.md](USAGE.md)**.  
Kafka setup aur orchestrator commands: **[OrchestratorCommands.md](OrchestratorCommands.md)**.

---

## Prerequisites (one-time setup)

| What | Where | Check |
|------|-------|-------|
| Service repo cloned | `git.checkout_root` (default `~/pgRepos`) — see `configs/integrations.yaml` | `ls ~/pgRepos/` |
| Service registered | `QACopilot/configs/services.yaml` | `local_path`, `clone_url`, `base_branch`, optional `jira_component` |
| Jira credentials | `QACopilot/.env`: `JIRA_EMAIL`, `JIRA_TOKEN`, optional `JIRA_BASE_URL` | `python main.py jira ready-for-qa` |
| LLM API key | `.env`: `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY` | `python main.py qa plan <ticket> --full` |
| Python venv | `QACopilot/.venv/` | `cd QACopilot && source .venv/bin/activate` |
| `pgp_automation` path | Set `pgp_automation.root` in `configs/integrations.yaml` or `PGP_AUTOMATION_ROOT` in `.env` | `python main.py scaffold PG-XXXX` (dry-run test) |
| Kafka (Phase 3+) | Docker + `configs/kafka.yaml` enabled: true | `python main.py workers list` |

```bash
cd /path/to/QACopilot
source .venv/bin/activate

# Pehli baar service clone (YAML se):
python main.py repo clone merchant-status

# Ya URL + directory name:
python main.py repo clone https://bitbucket.org/workspace/repo.git my-dir-name
```

---

## Two Ways to Run the Pipeline

QACopilot has two execution modes — same output, different delivery:

| | CLI Mode | Orchestrator Mode |
|---|---|---|
| **How** | Run commands one by one | `python main.py run PG-XXXX` or browser UI |
| **Kafka needed** | No | No (falls back to direct thread if Kafka off) |
| **Status visibility** | Terminal only | REST API + SQLite + browser UI |
| **Retry on failure** | Manual re-run | `POST /workflow/{run_id}/retry` or UI button |
| **Artifacts** | `outputs/` per command | `outputs/runs/<run_id>/` (all stages together) |
| **Best for** | Debugging a single stage | Full end-to-end run with observability |

---

## Full Pipeline Overview

### CLI Mode (stage by stage)

```
Jira Ticket (Ready for QA)
        │
        ▼
[1] jira analyze       ← fetch ticket details, branch, PR
        │
        ▼
[2] repo checkout      ← checkout feature branch in service repo (pgRepos/)
        │
        ▼
[3] diff               ← generate git diff vs base branch; LLM summary
        │
        ▼
[4] qa plan --full     ← context-test-agent: 7-section QA analysis + test cases
        │                  (requires steps 1-3 done)
        ▼
[5] scaffold --write   ← interactive prompt aayega mode choose karne ke liye
        │                  (default: `mvn -q test-compile` compile gate + metrics row)
        │
        │   Choose [1/2]:
        │   ┌─────────────────────────────────────────────┐
        │   │  [1] Stubs only                              │
        │   │  → Java stubs with TODO bodies               │
        │   │  → Manual implementation required (Stage 6) │
        │   └─────────────────────────────────────────────┘
        │   ┌─────────────────────────────────────────────┐
        │   │  [2] Full implementation via LLM             │
        │   │  → Provider choose karo (gemini/claude/...)  │
        │   │  → LLM generates complete test bodies        │
        │   │  → Stage 6 = review only, not implement      │
        │   └─────────────────────────────────────────────┘
        │
        ▼
[6] Review / Implement ← review LLM output OR implement stubs manually
        │
        ▼
[7] Build + Run        ← mvn test-compile && mvn clean test (pgp_automation/)
        │                  (Stage 5 already ran test-compile if --write + compile gate on)
        │
        ▼
[8] memory update      ← LLM updates QACopilot/memory/<service>.md
        │
        ▼
[9] Commit             ← git commit on PG-XXXX_branch (pgp_automation repo)
        │
        ▼
[10] deploy (optional) ← jenkins-agent triggers QA environment deployment via JenkinMCP
        │                  python main.py deploy PG-XXXX --env qa12
        │                  Kafka mode: auto-triggered by jenkins-worker after scaffold.done
        │                  Skipped if no pr_url, scaffold was skipped, or no --env set
        │                  (skipped deploy still emits deployment_completed gate event)
        │
        │   What it does:
        │   1. Deploys service to env (e.g. qa12) via Jenkins deploy job
        │   2. Waits for deployment result
        │   3. Triggers pgp-ondemand-regression with generated suite XML
        │   4. Reports: deploy_result, suite_result, Jenkins build URLs
        │
        ▼
[11] deployment.completed / deployment_failed  ← Kafka terminal event + deployment.json
        │   deployment.json: {"skipped": true, "reason": "..."} when skipped
        │                    ⊘ icon shown in CLI poll and UI for skipped stages
        │
        ▼
[12] memory update      ← LLM updates QACopilot/memory/<service>.md
        │                  (Kafka mode: memory-worker gates on deployment terminal event)
        │                  (CLI mode: runs directly after scaffold, no deployment gate)
        │
        ▼
[13] deployment.memory.updated  ← Kafka event; run marked completed
```

### Orchestrator Mode (Phases 2–4 — recommended for full runs)

```
Browser / CLI
        │
        │  python main.py run PG-XXXX [--full] [--max-repair-attempts N] [--no-compile-gate]  (CLI)
        │  POST /workflow  { jira_id, llm, full, skip_memory, max_repair_attempts, compile_gate_enabled, … } (REST)
        │  Browser at http://127.0.0.1:8000/ui — light dashboard; New Run = same scaffold fields; Runs list shows failed error preview
        │
        ▼
FastAPI Orchestrator
        │  creates run_id, writes to SQLite + outputs/runs/<run_id>/
        │
        ├── Kafka ON  → publishes to qacopilot.workflow.requested
        │                   Workers pick up sequentially:
        │                   jira-worker → repo-worker → diff-worker
        │                   → qa-worker → scaffold-worker → jenkins-worker
        │                   → memory-worker (gates on deployment terminal event)
        │                   jenkins-worker auto-deploys if env configured;
        │                   if deployment is skipped it still emits deployment_completed
        │                   so memory-worker always fires exactly once
        │
        └── Kafka OFF → PipelineRunner thread runs agents in-process
        │
        ▼
        │  Artifacts saved per stage under outputs/runs/<run_id>/
        │  SQLite updated with every stage event
        │
        ▼  (on any worker failure)
DLQ Consumer (qacopilot.dlq)
        │  dead event saved to SQLite dlq_events
        │  visible in browser UI (DLQ tab) → requeue button
        │
        ▼
[6] Review / Implement  (same as CLI mode — human step)
[7] Build + Run         (same as CLI mode)
[9] Commit              (same as CLI mode)
```

---

## Stage 1 — Jira Fetch

**Command (always run from `QACopilot/`):**
```bash
cd /path/to/QACopilot
python main.py jira analyze PG-XXXX
```

**What happens internally:**
- `JiraAgent` → `JiraClient` hits Jira REST API v3
- Fetches: summary, status, description (ADF → plain text), components, labels, assignee, comments
- Calls Jira dev-status API (`/rest/dev-status/1.0/issue/detail`) to auto-detect feature branch + PR URL
- Falls back to scanning comments for branch names if dev-status returns nothing
- **Search / listing:** Jira Cloud uses `POST /rest/api/3/search/jql` (legacy `/search` returns 410 Gone)

**Output:** `JiraIssue` dataclass (in-memory, used by downstream agents)  
**Artifact (orchestrator mode):** `outputs/runs/<run_id>/jira.json`

**Other Jira commands:**
```bash
python main.py jira scan
python main.py jira ready-for-qa
```

**Key files:**
- `platform/qacopilot/agents/jira_agent.py`
- `platform/qacopilot/core/jira_client.py`
- `platform/qacopilot/workers/jira_worker.py` — Kafka consumer for this stage

---

## Stage 2 — Repo Checkout

**Command:**
```bash
python main.py repo checkout merchant-status dev_PG-XXXX
```

**What happens internally:**
- `RepoAgent` reads `configs/services.yaml` → `local_path` or `repo_path` (e.g. `~/pgRepos/merchant_status`)
- `GitClient.for_service()` targets that path
- Runs `git fetch` (warns but continues if no remote access)
- Runs `git checkout dev_PG-XXXX`
- In orchestrator mode: if repo not found, auto-clone attempt using `services.yaml`; if branch not found, falls back to base branch

**Why mandatory:** The diff command needs the service repo on the correct branch to produce a meaningful diff.

**Other repo commands:**
```bash
python main.py repo clone merchant-status          # clone_url + local_path from YAML
python main.py repo clone <url> <dir-name>         # ad-hoc under checkout_root
python main.py repo pull merchant-status
python main.py repo sync merchant-status           # fetch + pull --ff-only
```

**Key files:**
- `platform/qacopilot/agents/repo_agent.py`
- `platform/qacopilot/core/git_client.py`
- `platform/qacopilot/core/config.py` — `get_service_repo_path()`, `get_checkout_root()`
- `platform/qacopilot/workers/repo_worker.py` — Kafka consumer for this stage

---

## Stage 3 — Diff

**Command:**
```bash
python main.py diff PG-XXXX --service merchant-status
```

**What happens internally:**
- `JiraAgent.fetch()` → get ticket (for service detection if `--service` not passed)
- `PRAgent.generate_diff()` → runs against the service repo under **checkout_root** (not inside QACopilot):
  - `git diff <base_branch>` (stat / full / name-only / log)
- `PRAgent.summarize()` → sends diff + context to LLM
- Writes to **`QACopilot/outputs/diff_summary/`** (timestamped `.md`)  
- In orchestrator mode: summary saved to `outputs/runs/<run_id>/diff.json`; if repo was skipped, empty diff is emitted so QA plan can still run

**In Kafka mode — full diff written to disk:**  
`DiffWorker` writes the raw git diff to `outputs/diffs/full_diff_{ticket}_{ts}.txt` and passes the file path as `full_diff_path` in the Kafka payload. This avoids Kafka message-size limits while making the full diff available to the QA agent downstream. The diff content itself is not stored inside the Kafka message.

**Key files:**
- `platform/qacopilot/agents/pr_agent.py`
- `platform/qacopilot/commands/diff.py`
- `platform/qacopilot/workers/diff_worker.py` — Kafka consumer for this stage

---

## Stage 4 — Deep QA Analysis (context-test-agent)

**Command:**
```bash
python main.py qa plan PG-XXXX --service merchant-status --full --llm gemini
```

**`--full` flag activates `ContextTestAgent`** (without `--full`, only a lightweight `QAAgent` plan runs).

**What happens internally:**

1. `JiraAgent.fetch()` → ticket details
2. `PRAgent.generate_diff()` → full diff data (same as Stage 3)
3. `context_loader.load_context()` reads the **mandatory context stack**:
   - **`QACopilot/docs/PG_MerchantStatus_TestCookbook.md`** — first in priority list (PG + merchant-status test patterns; survives prompt truncation)
   - **`QACopilot/`** root: `PROJECT_CONTEXT.md`, `CLAUDE.md`, optional stubs (`Allure.md`, etc.)
   - **`QACopilot/configs/pgp-automation.mdc`** — bundled Java pattern rules (standalone)
   - If `PG_AUTOMATION_MONOREPO_ROOT` set: same files from monorepo root (overrides bundled .mdc)
   - `QACopilot/memory/*.md`, `QACopilot/docs/*.md` (remaining docs; cookbook may appear again here — harmless duplicate)
   - `~/.claude/**/*.md`
4. **`load_cookbook()`** — same cookbook file injected **in full** at the top of the context-test user prompt (not subject to the `global_context[:6000]` excerpt cap).
5. `load_service_memory(service)` → **`QACopilot/memory/<service>.md`**
6. `_scan_existing_tests(service)` → scans **`PGP_AUTOMATION_ROOT/src/test/java/`** (resolved via env / YAML / auto-detect)
7. LLM → 7-section report → **`QACopilot/outputs/context_test/`**  
   In orchestrator mode: artifact path saved to `outputs/runs/<run_id>/qa_plan.json`

**LLM output format (7 sections):**

| Section | Content |
|---------|---------|
| `### 1. WHAT CHANGED` | Technical + business changes |
| `### 2. BUSINESS IMPACT` | Flows / blast radius |
| `### 3. EXISTING LIKELY COVERAGE` | Existing test classes |
| `### 4. MISSING AUTOMATION SCENARIOS` | Gaps |
| `### 5. NEW TEST CASES FOR pgp_automation` | Structured blocks for scaffold parser (each case: **Allowed Symbols Used** / **Forbidden Symbols Avoided** + cookbook constraints). **Phase 9 (2026-06-07):** Section 5 now starts with a mandatory **REASONING block** (6 fields: Domain, P0 invariants, Golden pattern, Coverage gap, Provider quirk, Test count) which the LLM fills before writing test cases. Parser-safe — `test_parser.py` splits on `**Class:**` and ignores the reasoning block. |
| `### 6. REGRESSION SCOPE` | Suites / risk classes |
| `### 7. RISK RANKING` | Table |

**In Kafka mode — full diff loaded from disk:**  
`QAWorker` reads `full_diff_path` from the diff payload and loads the file before calling `ContextTestAgent`, so the agent receives the actual git diff content (not an empty string).

**Empty LLM response guard:**  
`ContextTestAgent` raises `RuntimeError` if the LLM returns fewer than 200 characters (safety filter block, null response, or API error). `QAWorker` converts this to `TransientError` so BaseWorker retries with backoff (10s → 30s → 60s) then routes to DLQ — instead of silently writing a blank output file that breaks scaffold.

**Key files:**
- `platform/qacopilot/agents/context_test_agent.py` — cookbook injection + generation constraints template
- `platform/qacopilot/core/context_loader.py` — priority cookbook + `load_cookbook()`
- `platform/qacopilot/commands/qa.py`
- `platform/qacopilot/llm/router.py`
- `platform/qacopilot/workers/qa_worker.py` — Kafka consumer for this stage

---

## Stage 5 — Scaffold

### Normal usage (interactive — recommended)

```bash
cd /path/to/QACopilot
python main.py scaffold PG-XXXX --write --service merchant-status
```

(Prompt flow: interactive — choose stubs or full LLM implementation.)

### Non-interactive usage

```bash
python main.py scaffold PG-XXXX --write --no-implement --service merchant-status
python main.py scaffold PG-XXXX --write --implement --llm gemini --service merchant-status
```

**Flags:** `--write`, `--implement` / `--no-implement`, `--llm`, `--service`, `--from`, `--no-git`, **`--no-compile-gate`**, **`--max-repair-attempts`** (`0`–`2`, default `1`) — paths resolve to **`pgp_automation`** via `pgp_automation.root` in `configs/integrations.yaml` or `PGP_AUTOMATION_ROOT` env var.

**Compile gate (default ON with `--write`):** After Java + XML are written, `ScaffoldAgent` runs **`mvn -q test-compile`** in the `pgp_automation` module. On failure with `--implement`, it may **regenerate** new classes once (repair pass with compiler output in the LLM prompt). **PR is not raised** if compile still fails. Use `--no-compile-gate` only for local experiments.

**Metrics:** Each `--write` run appends a row to **`QACopilot/outputs/metrics.csv`**. Inspect with `python main.py metrics show` (see [USAGE.md](USAGE.md)).

**In orchestrator / Kafka mode:**  
`ScaffoldWorker` consumes `qacopilot.qa.plan.done` and runs scaffold automatically — `--full` mode only (needs context_test output). Basic QA plan output is skipped with a logged reason.

**Key files:**
- `platform/qacopilot/agents/scaffold_agent.py` — compile gate + repair + metrics row
- `platform/qacopilot/agents/test_impl_agent.py` — cookbook + forbidden-symbol lint + repair prompt
- `platform/qacopilot/commands/scaffold.py`
- `platform/qacopilot/commands/metrics_cmd.py` — `metrics show` / `metrics path`
- `platform/qacopilot/core/test_parser.py`, `java_generator.py`, `testng_xml_generator.py`, `pgp_git_client.py`, **`compile_gate.py`**, **`metrics.py`**
- `platform/qacopilot/workers/scaffold_worker.py` — Kafka consumer for this stage

**Outputs on disk (under monorepo `pgp_automation/`, not under QACopilot):**
- Java under `pgp_automation/src/test/java/scripts/`
- XML under `pgp_automation/testsuite/temp/`

---

## Stage 6 — Review / Implement

Same Java rules as **`QACopilot/configs/pgp-automation.mdc`** (bundled — always loaded in standalone mode; monorepo `.mdc` takes precedence if `PG_AUTOMATION_MONOREPO_ROOT` is set).

```java
@Owner("QA")
public class MyServiceTests extends PGPBaseTest {
    @Feature("PG-XXXX")
    @Test(groups = {"smoke", "regression", "pg-xxxx"}, description = "...")
    public void testSomethingReturnsExpected() throws Exception {
        Reporter.report.info("Step description");
        String mid = PropertyUtil.getInstance().getValue("settlement.test.mid");
        Response resp = new OrderSettlementStatusAPI(mid, bizType, bizId).execute();
        SoftAssertions softly = new SoftAssertions();
        softly.assertThat(resp.jsonPath().getString("body.status")).as("status").isEqualTo("SETTLED");
        softly.assertAll();  // MANDATORY — omitting this means assertions never execute
    }
}
```

---

## Stage 7 — Build & Run

```bash
cd "$PGP_AUTOMATION_ROOT"   # path set in configs/integrations.yaml or .env

mvn test-compile -q
mvn clean test -DsuiteXmlFile=testsuite/temp/PG-XXXX.xml
# Optional UI theme:
# mvn clean test -DsuiteXmlFile=testsuite/temp/PG-XXXX.xml -Dtheme=enhancedweb
```

Use the real path from your machine (`PGP_AUTOMATION_ROOT` in `.env` points at the **`pgp_automation`** Maven module).

---

## Stage 8 — Memory Update

```bash
cd /path/to/QACopilot
python main.py memory update merchant-status --llm gemini
```

Updates **`QACopilot/memory/<service>.md`** (loaded on future runs from this product root).

```bash
python main.py memory show merchant-status
```

In orchestrator mode: `MemoryWorker` consumes `qacopilot.scaffold.done` and runs this automatically (unless `--skip-memory` flag passed). It is the final stage — marks run `completed` in SQLite after writing memory.

**Key file:** `platform/qacopilot/workers/memory_worker.py`

---

## Stage 9 — Commit

```bash
cd "$PGP_AUTOMATION_ROOT"
git status
git add src/test/java/scripts/MyServiceTests.java testsuite/temp/PG-XXXX.xml
git commit -m "tests: PG-XXXX automation coverage for <feature>"
```

---

## Orchestrator Mode — Full Reference

### Start the stack

```bash
# Terminal 0 — Kafka (optional but recommended)
colima start
docker start qacopilot-kafka   # first time: docker run -d --name qacopilot-kafka -p 9092:9092 apache/kafka:3.7.0

# Terminal 1 — Workers
cd /path/to/QACopilot && source .venv/bin/activate
python main.py workers start

# Terminal 2 — Orchestrator (also starts DLQ consumer automatically)
python main.py serve
```

### Trigger a run

```bash
# CLI — polls until done, shows stage-by-stage progress
python main.py run PG-XXXX --llm claude

# CLI options
python main.py run PG-XXXX --full                    # deep context-test + scaffold (Kafka workers)
python main.py run PG-XXXX --full --max-repair-attempts 2   # scaffold repair passes (0–2, default 1)
python main.py run PG-XXXX --full --no-compile-gate  # skip mvn test-compile after scaffold (not for prod)
python main.py run PG-XXXX --skip-memory             # skip memory update
python main.py run PG-XXXX --service merchant-status # service override
python main.py run PG-XXXX --direct                  # bypass orchestrator — no scaffold; flags above ignored

# REST API (optional scaffold tuning — defaults match CLI)
curl -X POST http://127.0.0.1:8000/workflow \
  -H "Content-Type: application/json" \
  -d '{"jira_id":"PG-XXXX","llm":"claude","full":true,"skip_memory":false,"max_repair_attempts":2,"compile_gate_enabled":true}'

# Browser
open http://127.0.0.1:8000/ui
```

### Check status

```bash
# REST
curl http://127.0.0.1:8000/workflow/<run_id> | python3 -m json.tool
curl http://127.0.0.1:8000/workflow/<run_id>/events | python3 -m json.tool
curl http://127.0.0.1:8000/workflow/<run_id>/artifacts | python3 -m json.tool

# SQLite
sqlite3 outputs/qacopilot.db \
  "SELECT stage, status, error FROM workflow_events WHERE run_id='<run_id>';"

# Browser — auto-polls every 3s
open http://127.0.0.1:8000/ui
```

### Handle failures

```bash
# Retry a failed run (from the beginning)
curl -X POST http://127.0.0.1:8000/workflow/<run_id>/retry

# DLQ — list dead events (exceeded max retries)
curl http://127.0.0.1:8000/dlq | python3 -m json.tool

# DLQ — requeue a dead event back to its input topic
curl -X POST http://127.0.0.1:8000/dlq/<dlq_id>/requeue

# Or use the DLQ tab in the browser UI
open http://127.0.0.1:8000/ui
```

### Run artifacts (orchestrator mode)

```
outputs/runs/<run_id>/
├── run_meta.json     ← run status, started_at, completed_at, stage map
├── jira.json         ← ticket data (key, summary, branch, components)
├── diff.json         ← changed files, stat, LLM summary, full_diff_path
├── qa_plan.json      ← generated plan / context_test output path
├── scaffold.json     ← Java files written, branch name, pr_url (--full only)
└── memory.json       ← updated memory file path

outputs/diffs/
└── full_diff_{ticket}_{ts}.txt  ← raw git diff (written by DiffWorker, read by QAWorker)
```

---

## Complete Command Sequence

### CLI Mode

```bash
cd /path/to/QACopilot
source .venv/bin/activate

python main.py jira analyze PG-XXXX
python main.py repo checkout merchant-status dev_PG-XXXX
python main.py diff PG-XXXX --service merchant-status --llm gemini
python main.py qa plan PG-XXXX --service merchant-status --full --llm gemini

python main.py scaffold PG-XXXX --service merchant-status          # dry-run
python main.py scaffold PG-XXXX --write --service merchant-status  # writes files

# Build (from pgp_automation directory — path from configs/integrations.yaml)
cd "$PGP_AUTOMATION_ROOT"
mvn test-compile -q
mvn clean test -DsuiteXmlFile=testsuite/temp/PG-XXXX.xml

cd /path/to/QACopilot
python main.py memory update merchant-status --llm gemini

cd "$PGP_AUTOMATION_ROOT"
git add src/test/java/scripts/ testsuite/temp/PG-XXXX.xml
git commit -m "tests: PG-XXXX <short description>"
```

### Orchestrator Mode (recommended)

```bash
cd /path/to/QACopilot
source .venv/bin/activate

# One command — runs all stages, shows live progress
python main.py run PG-XXXX --llm claude --full
# Optional: scaffold compile repair + gate (orchestrator/Kafka only; also on POST /workflow JSON)
python main.py run PG-XXXX --llm claude --full --max-repair-attempts 2

# Or use browser UI for full visibility
open http://127.0.0.1:8000/ui

# After pipeline completes — human steps:
cd "$PGP_AUTOMATION_ROOT"
mvn test-compile -q
mvn clean test -DsuiteXmlFile=testsuite/temp/PG-XXXX.xml
git add src/test/java/scripts/ testsuite/temp/PG-XXXX.xml
git commit -m "tests: PG-XXXX <short description>"
```

---

## LLM Fallback Strategy

```bash
--llm claude
--llm gemini
--llm openai
--llm ollama    # local; OLLAMA_HOST / configs/llm.yaml
```

**Manual context_test file:** place under **`QACopilot/outputs/context_test/`**, then:

```bash
python main.py scaffold PG-XXXX --write --no-implement \
  --from outputs/context_test/context_test_PG-XXXX_manual.md --no-git

python main.py scaffold PG-XXXX --write --implement --llm gemini --service merchant-status \
  --from outputs/context_test/context_test_PG-XXXX_manual.md --no-git
```

---

## Key Directories & Files (QACopilot layout)

```
QACopilot/                             # standalone product root
├── main.py                            # CLI entry (adds platform/ to path)
├── requirements.txt                   # top-level pip install shortcut
├── .env / .env.example
├── configs/
│   ├── services.yaml                  # service → clone_url, local_path, base_branch
│   ├── integrations.yaml              # jira url, checkout_root, pgp_automation.root, allure
│   ├── llm.yaml                       # default LLM + models
│   ├── kafka.yaml                     # Kafka broker, topics, consumer groups, retry config
│   └── pgp-automation.mdc             # bundled Java pattern rules (standalone mode)
├── platform/
│   ├── requirements.txt               # same as top-level requirements.txt
│   ├── main.py                        # alternate entry
│   └── qacopilot/
│       ├── cli.py                     # Typer app registration
│       ├── agents/                    # jira, repo, pr, context_test, scaffold, test_impl, memory, coverage, allure
│       ├── commands/                  # jira, repo, diff, qa, scaffold, metrics_cmd, memory, allure, run, serve, workers_cmd
│       ├── core/                      # config, context_loader, compile_gate, metrics, jira_client, git_client, pgp_git_client
│       │                              # kafka_config, run_state, test_parser, java_generator, testng_xml_generator
│       ├── events/
│       │   └── schema.py              # QACopilotEvent dataclass — canonical Kafka event
│       ├── workers/                   # Kafka consumer/producer workers (Phase 3)
│       │   ├── base_worker.py         # retry loop, DLQ routing, idempotency
│       │   ├── jira_worker.py
│       │   ├── repo_worker.py
│       │   ├── diff_worker.py
│       │   ├── qa_worker.py
│       │   ├── scaffold_worker.py
│       │   └── memory_worker.py
│       ├── orchestrator/              # FastAPI orchestrator (Phase 2–4)
│       │   ├── app.py                 # FastAPI app + all endpoints
│       │   ├── state.py               # SQLite CRUD (workflow_runs, workflow_events, dlq_events)
│       │   ├── publisher.py           # Kafka producer — publishes workflow.requested
│       │   ├── runner.py              # PipelineRunner — direct fallback thread
│       │   └── dlq_consumer.py        # DLQ Kafka consumer + requeue logic (Phase 4)
│       ├── static/
│       │   └── index.html             # Alpine.js + Tailwind UI — GET /ui; light gradient theme, failed-run error preview in list (Phase 4)
│       └── llm/                       # router + providers (claude, openai, gemini, ollama, offline)
├── memory/                            # per-service .md files (updated by memory_worker / memory cmd)
├── outputs/
│   ├── metrics.csv                    # one row per scaffold --write (compile / repair / quality)
│   ├── runs/                          # orchestrator mode artifacts
│   │   └── <run_id>/
│   │       ├── run_meta.json
│   │       ├── jira.json
│   │       ├── diff.json
│   │       ├── qa_plan.json
│   │       ├── scaffold.json
│   │       └── memory.json
│   ├── qacopilot.db                   # SQLite — workflow_runs, workflow_events, dlq_events
│   ├── context_test/                  # CLI mode: qa plan --full output
│   ├── diffs/                         # full_diff_{ticket}_{ts}.txt — raw git diff (Kafka mode, written by DiffWorker)
│   ├── diff_summary/                  # CLI mode: diff command output
│   └── qa_plan/                       # CLI mode: qa plan (basic) output
├── docs/
│   ├── PG_MerchantStatus_TestCookbook.md  # PG + merchant-status test patterns (LLM + humans)
│   ├── USAGE.md
│   ├── DEPENDENCIES.md
│   ├── OrchestratorCommands.md
│   ├── Architecture_phasewise.md
│   ├── Architecture_phasewise_Hinglish.md
│   └── OverallFlow.md                 # this file
├── .cursor/subagents/                 # Cursor agent prompts
└── .claude/commands/ + skills/        # Claude Code hooks

# Outside QACopilot — configured via integrations.yaml or env vars:
pgp_automation/                        # pgp_automation.root in integrations.yaml or PGP_AUTOMATION_ROOT
├── src/test/java/scripts/             # scaffold writes Java here
└── testsuite/temp/                    # scaffold writes TestNG XML here

~/pgRepos/<service>/                   # service repos — never inside QACopilot
```

---

## Context Loading Order (All LLM Calls)

`context_loader.load_context()` merges:

1. **`QACopilot/docs/PG_MerchantStatus_TestCookbook.md`** — listed first in the priority file list (PG + merchant-status generation contract)
2. **`QACopilot/PROJECT_CONTEXT.md`**, **`QACopilot/CLAUDE.md`**, optional root `.md` stubs
3. **`QACopilot/configs/pgp-automation.mdc`** — bundled Java pattern rules (standalone mode)
4. **Monorepo** (only if `PG_AUTOMATION_MONOREPO_ROOT` set): same files + monorepo `.mdc` (takes precedence over bundled)
5. **`QACopilot/memory/*.md`**, **`QACopilot/docs/*.md`** (scan picks up remaining docs; cookbook may appear twice — deduped in priority pass where applicable)
6. **`~/.claude/**/*.md`**

Har LLM call se pehle yahi order follow hota hai taaki Java patterns sahi rahein. **Context-test** and **test-impl** additionally call **`load_cookbook()`** so the full cookbook is always present even when the concatenated context string is truncated.

---

## Allure & extras

```bash
python main.py allure latest
python main.py allure analyze current.zip prev.zip UPI_Suite
python main.py coverage merchant-status --llm gemini
```

`allure.analyzer_root` / `ALLURE_ANALYZER_ROOT` — see `configs/integrations.yaml` and `docs/USAGE.md`.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `Jira fetch failed` | `JIRA_EMAIL`, `JIRA_TOKEN`, `JIRA_BASE_URL` (or `integrations.yaml` jira.url) |
| `410 Gone` on Jira search | QACopilot uses `POST /rest/api/3/search/jql` — upgrade if you forked old client |
| `Could not resolve pgp_automation root` | Set `PGP_AUTOMATION_ROOT` in `.env` or `pgp_automation.root` in YAML |
| `No context-test output found` | Run `qa plan --full` first, or `--from` manual markdown under `outputs/context_test/` |
| `No test cases parsed` | Section 5 format: `**Class:**` / `**Method:**` — each test case needs its own `**Class:**` line, separated by `---` |
| `Scaffold skipped — no test cases parsed` but QA plan file is nearly empty (< 200 chars) | LLM returned null/blocked response — check DLQ, requeue the `qa_plan` event; consider switching `--llm` provider |
| `QA worker stage failed` repeatedly | Empty LLM response detected — will retry with backoff then DLQ; check `GET /dlq` for error details |
| `Repo not found` | `repo clone merchant-status` or fix `local_path` in `services.yaml` |
| `git fetch failed` | VPN / credentials; repos only under **checkout_root**, never inside QACopilot |
| `mvn` errors | Run commands from **`pgp_automation`** directory, not `QACopilot/` |
| Scaffold PR skipped — compile gate failed | Fix Java per `mvn` output; or run with `--no-compile-gate` only for experiments; check `outputs/metrics.csv` and `python main.py metrics show` |
| Forbidden symbol in generated test | LLM output contained `executePaymentFlow` / `validateResponse(` / etc. — falls back to stub; tighten ticket MD or cookbook; re-run `--implement` |
| `Kafka is disabled` | Set `enabled: true` in `configs/kafka.yaml` and start Kafka via Docker |
| `Worker not consuming` | Check `docker ps | grep kafka`; run `python main.py workers list` to verify topics |
| `Run stuck in 'queued'` | Workers not running — `python main.py workers start` in a separate terminal |
| `Run stuck in 'running'` | Check worker logs; artifact missing → worker crashed mid-LLM; requeue from DLQ |
| `DLQ events piling up` | Check error in `GET /dlq`; fix root cause then `POST /dlq/{id}/requeue` |
| `GET /ui → 404` | `platform/qacopilot/static/index.html` missing — check file exists |
| Orchestrator not reachable | `python main.py serve` not running; `run` command will fall back to direct mode |

---

## Standalone vs Monorepo Mode

QACopilot runs in two modes — no code changes required, only config:

| | Standalone | Monorepo-integrated |
|---|---|---|
| **Setup** | Copy `QACopilot/` anywhere | Place inside `pg_automation/` |
| **Java patterns** | `configs/pgp-automation.mdc` (bundled) | Monorepo `.mdc` (auto-detected) |
| **Context docs** | `QACopilot/PROJECT_CONTEXT.md` | Both QACopilot + monorepo docs |
| **pgp_automation path** | Set `pgp_automation.root` in `integrations.yaml` | Auto-detected as sibling |
| **`PG_AUTOMATION_MONOREPO_ROOT`** | Not set | Optional override |
