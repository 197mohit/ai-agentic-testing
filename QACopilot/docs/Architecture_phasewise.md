# QACopilot — Kafka-Driven Architecture (As Built)

_Last updated: 2026-05-26 — Phase 10: branch extraction fixes, scaffold deadlock, forbidden-token conditional, worker crash-restart; Phase 12: 9-fix deep reliability audit; Phase 13: PR-First Change Analysis (PRReader, PRSufficiency, ChangeContext, metrics.csv); Phase G: hybrid merging; Phase F: UI observability; Phase 14: Enterprise Hardening Fix Groups C–K (Jenkins timeout, PRReader resilience, observability, batch gaps, concurrency safety, LLM timeout, data integrity, scaffold PR idempotency); Phase 15: P-OPT-1–8 token efficiency + direct-mode UI + Vite IPv4 fix; RAG Phases 2–5: retrieval-grounded context, coverage graph, self-improving retrieval, prefetch cache + 4-level compile repair; 2026-05-26: Codion branding (PR title, commit msg, Jira comments), stage display labels (UI + CLI), poller two-pass + POLLER_EXTRA_EPIC_ASSIGNEES, QAWorker test_cases_reviewed artifact, ReadTimeout fix; PRMergeWaitWorker (PR merge gate) inserted between scaffold.done → pr.merged → JenkinsWorker; get_pr_state() + parse_server_pr_url() added to bitbucket_client._

---

## Why Kafka

The original CLI was sequential with no state — if a stage crashed, the whole run was lost. The Kafka architecture solves this by:

| Problem | Solution |
|---|---|
| LLM calls block 60–120s | Workers run in dedicated threads; one slow run doesn't starve others |
| No crash recovery | Every stage artifact saved to `outputs/runs/<run_id>/<stage>.json` |
| No async status | SQLite + REST API + UI polling instead of blocking CLI |
| No retry on transient failures | BaseWorker retry loop with exponential backoff → DLQ |
| No observability | Every stage event written to SQLite; UI shows real-time pipeline state |

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│          Alpine.js UI — GET /ui (light gradient theme)       │
│  New Run · Runs (failed = error preview) · Detail · DLQ    │
└────────────────────┬────────────────────────────────────────┘
                     │ HTTP  POST /workflow
                     ▼
┌─────────────────────────────────────────────────────────────┐
│          FastAPI Orchestrator  (python main.py serve)        │
│                                                              │
│  POST /workflow          → create run, publish event         │
│  GET  /workflow          → list recent runs                  │
│  GET  /workflow/{run_id} → status + current stage            │
│  GET  /workflow/{run_id}/events    → full event log          │
│  GET  /workflow/{run_id}/artifacts → stage JSON artifacts    │
│  POST /workflow/{run_id}/retry     → re-run failed run       │
│  GET  /dlq               → list dead events                  │
│  POST /dlq/{id}/requeue  → republish to input topic          │
│                                                              │
│  Fallback: PipelineRunner thread when Kafka disabled         │
└────────────────────┬───────────────────┬────────────────────┘
                     │ publish            │ state updates
                     ▼                   ▼
           Kafka (127.0.0.1:9092)    SQLite (outputs/qacopilot.db)
                     │                   ▲
                     │                   │ every stage
                     ▼                   │
┌─────────────────────────────────────────────────────────────┐
│                    Worker Pipeline                            │
│                                                              │
│  qacopilot.workflow.requested                                 │
│         │                                                     │
│         ▼  [jira-worker]                                     │
│  qacopilot.jira.fetched                                       │
│         │                                                     │
│         ▼  [repo-worker]                                     │
│  qacopilot.repo.ready                                         │
│         │                                                     │
│         ▼  [diff-worker]                                     │
│  qacopilot.diff.done                                          │
│         │                                                     │
│         ▼  [qa-worker]   (basic or --full context-test)      │
│  qacopilot.qa.plan.done                                       │
│         │                                                     │
│         ▼  [scaffold-worker]  (--full mode only)             │
│  qacopilot.scaffold.done                                      │
│         │                                                     │
│         └──▶  [jenkins-worker] (deployment, auto after PR)   │
│                qacopilot.deployment.started                   │
│                qacopilot.suite.execution.started              │
│                qacopilot.deployment.completed / .failed       │
│                         │                                     │
│                         ▼  [memory-worker]                   │
│                  qacopilot.memory.updated                     │
│                                                               │
│  qacopilot.deployment.requested  ◄── CLI / UI manual trigger │
│         │                                                     │
│         ▼  [ManualDeploymentWorker]                           │
│  qacopilot.deployment.completed                               │
│                                                               │
│  qacopilot.dlq  ◄── any worker failure                       │
│         │                                                     │
│         ▼  [DLQConsumer — inside orchestrator process]        │
│  SQLite dlq_events table                                      │
└─────────────────────────────────────────────────────────────┘
                     │ file artifacts
                     ▼
         outputs/runs/<run_id>/<stage>.json
```

---

## Phase 1 — Correlation + Output Persistence  ✅ Done

**Goal:** Give every run a `run_id`; persist each stage output to disk so crashes don't lose work.

**Files:**
```
platform/qacopilot/core/run_state.py
platform/qacopilot/commands/run.py
```

**What it does:**

- `create_run(ticket_id, llm, options)` → writes `outputs/runs/<run_id>/run_meta.json`, returns `run_id`
- `save_artifact(run_id, stage, data)` → writes `outputs/runs/<run_id>/<stage>.json`
- `load_artifact(run_id, stage)` → reads artifact; returns `None` if not found (idempotency hook)
- `fail_run(run_id, stage, error)` / `complete_run(run_id)` → updates `run_meta.json`
- `python main.py run PG-2157` — full pipeline CLI with run_id, writes all artifacts, falls back to direct mode if orchestrator is unreachable

**Run directory structure:**
```
outputs/runs/<run_id>/
├── run_meta.json     # status, started_at, completed_at, stage map
├── jira.json
├── diff.json
├── qa_plan.json
└── memory.json
```

---

## Phase 2 — FastAPI Orchestrator + SQLite State  ✅ Done

**Goal:** Replace the blocking CLI with an async REST API; track all runs in SQLite.

**Files:**
```
platform/qacopilot/orchestrator/
├── app.py        # FastAPI app + lifespan + all endpoints
├── state.py      # SQLite CRUD (workflow_runs, workflow_events, dlq_events)
├── publisher.py  # Kafka producer — publishes workflow.requested
└── runner.py     # PipelineRunner — direct (non-Kafka) fallback thread
platform/qacopilot/commands/serve.py   # python main.py serve
```

**SQLite tables:**
```sql
CREATE TABLE workflow_runs (
    run_id        TEXT PRIMARY KEY,
    jira_id       TEXT NOT NULL,
    service       TEXT,
    status        TEXT DEFAULT 'queued',   -- queued | running | completed | failed
    current_stage TEXT,
    started_at    TEXT,
    updated_at    TEXT,
    error         TEXT,
    config        TEXT   -- JSON: llm, full, skip_memory, max_repair_attempts, compile_gate_enabled, base, environment
);

CREATE TABLE workflow_events (
    event_id    TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,
    event_type  TEXT,
    stage       TEXT,
    status      TEXT,   -- started | completed | failed
    timestamp   TEXT,
    payload     TEXT,   -- JSON
    error       TEXT
);
```

**Routing logic in `POST /workflow`:**
1. `create_run()` in `run_state.py` (file layer)
2. `db.create_run()` in `state.py` (SQLite layer)
3. If Kafka enabled → `WorkflowPublisher.publish_workflow_requested()` → mode: `kafka`
4. If Kafka disabled → `PipelineRunner.run_in_thread()` → mode: `direct`

**Start:**
```bash
python main.py serve                  # default: 127.0.0.1:8000
python main.py serve --port 9000      # custom port
python main.py serve --reload         # dev mode
```

---

## Phase 3 — Kafka Workers  ✅ Done

**Goal:** Convert every agent into an independent Kafka consumer/producer so stages run asynchronously and can be retried independently.

**Files:**
```
platform/qacopilot/workers/
├── base_worker.py      # retry loop, DLQ routing, idempotency
├── jira_worker.py
├── repo_worker.py
├── diff_worker.py
├── qa_worker.py
├── scaffold_worker.py
└── memory_worker.py

platform/qacopilot/events/schema.py   # QACopilotEvent dataclass
platform/qacopilot/core/kafka_config.py
configs/kafka.yaml
platform/qacopilot/commands/workers_cmd.py  # python main.py workers start
```

**Kafka configuration (`configs/kafka.yaml`):**
```yaml
enabled: true
broker:
  bootstrap_servers: "127.0.0.1:9092"

topics:
  workflow_requested: "qacopilot.workflow.requested"
  jira_fetched:       "qacopilot.jira.fetched"
  repo_ready:         "qacopilot.repo.ready"
  diff_done:          "qacopilot.diff.done"
  qa_plan_done:       "qacopilot.qa.plan.done"
  scaffold_done:      "qacopilot.scaffold.done"
  memory_updated:     "qacopilot.memory.updated"
  dlq:                "qacopilot.dlq"

consumer_groups:
  jira: "jira-workers"
  repo: "repo-workers"
  diff: "diff-workers"
  qa:   "qa-workers"
  scaffold: "scaffold-workers"
  memory:   "memory-workers"
  orchestrator: "orchestrator"

retry:
  max_retries: 3
  backoff_seconds: [10, 30, 60]
```

**Topic chain:**

| Topic | Producer | Consumer | Stage artifact |
|---|---|---|---|
| `qacopilot.workflow.requested` | Orchestrator | JiraWorker | — |
| `qacopilot.jira.fetched` | JiraWorker | RepoWorker | `jira.json` |
| `qacopilot.repo.ready` | RepoWorker | DiffWorker | `repo.json` (implicit) |
| `qacopilot.diff.done` | DiffWorker | QAWorker | `diff.json` |
| `qacopilot.qa.plan.done` | QAWorker | ScaffoldWorker | `qa_plan.json` |
| `qacopilot.scaffold.done` | ScaffoldWorker | MemoryWorker + JenkinsWorker | `scaffold.json` |
| `qacopilot.memory.updated` | MemoryWorker | — | `memory.json` |
| `qacopilot.deployment.requested` | CLI/UI or ManualDeploymentWorker | ManualDeploymentWorker | — |
| `qacopilot.deployment.started` | JenkinsWorker | — | `deployment.json` (partial) |
| `qacopilot.suite.execution.started` | JenkinsWorker | — | — |
| `qacopilot.suite.execution.completed` | JenkinsWorker | — | — |
| `qacopilot.suite.execution.failed` | JenkinsWorker | — | — |
| `qacopilot.deployment.completed` | JenkinsWorker | — | `deployment.json` |
| `qacopilot.deployment.failed` | JenkinsWorker | — | `deployment.json` |
| `qacopilot.dlq` | Any worker (failure) | DLQConsumer | `dlq_events` table |

**Partition key = `run_id`** — guarantees ordering per workflow. Start with 1 partition per topic.

**Event schema (`events/schema.py`):**
```python
@dataclass
class QACopilotEvent:
    event_type: str        # e.g. "workflow.requested"
    jira_id: str           # e.g. "PG-4737"
    run_id: str            # uuid4 — correlation ID
    event_id: str          # uuid4 — unique per event
    timestamp: str         # UTC ISO-8601
    service: str           # e.g. "upi-psp-processor"
    stage: str             # current pipeline stage name
    status: str            # ok | failed | skipped
    payload: Dict          # stage output data
    metadata: Dict         # llm, full, skip_memory, base, max_repair_attempts, compile_gate_enabled, …
    error: Optional[str]
    retry_count: int       # incremented on TransientError
```

**BaseWorker (`workers/base_worker.py`) — implemented behaviour:**

```
for each Kafka message:
  1. Deserialize → QACopilotEvent
  2. Idempotency check: load_artifact(run_id, stage_name)
       → if exists: re-emit success event, commit, skip
  3. Retry guard: if retry_count >= max_retries → DLQ, commit, skip
  4. db.add_event(run_id, "stage.started", ...)
  5. result = self.process(event)   ← subclass implements this
  6. save_artifact(run_id, stage_name, result)
  7. db.add_event(run_id, "stage.completed", ...)
  8. emit next event → topic_out
  9. commit offset

  on TransientError:
     retry_count += 1
     sleep backoff[retry_count - 1]   (10s → 30s → 60s)
     republish to topic_in (same consumer group re-reads it)

  on any other Exception:
     emit to qacopilot.dlq
     fail_run(run_id, stage, error)
     db.update_run(status="failed")
```

**Start all workers:**
```bash
# Requires Kafka running first:
docker run -p 9092:9092 apache/kafka:3.7.0

python main.py workers start           # all 6 workers in threads
python main.py workers start --worker jira   # single worker
python main.py workers list            # show topics + enabled status
```

---

## Phase 4 — DLQ Consumer + UI  ✅ Done

**Goal:** Visibility into failed events; requeue without manual Kafka commands; browser UI for status polling.

**Files:**
```
platform/qacopilot/orchestrator/dlq_consumer.py   # NEW
platform/qacopilot/static/index.html               # NEW — Alpine.js UI
platform/qacopilot/orchestrator/state.py           # dlq_events table added
platform/qacopilot/orchestrator/app.py             # /dlq + /ui routes added
```

### DLQ Consumer (`orchestrator/dlq_consumer.py`)

Started automatically in FastAPI lifespan (`app.py`) when Kafka is enabled — no extra command.

**Behaviour:**
1. Subscribes to `qacopilot.dlq`
2. For each dead event: deserializes `QACopilotEvent`, writes to `dlq_events` SQLite table
3. Commits offset after persisting

**Requeue logic (`requeue_event(dlq_id)`):**
- Loads event JSON from `dlq_events`
- Resets `retry_count = 0`, `status = "ok"`, `error = None`
- Determines target topic from `stage → topic_in` map:

| Stage that failed | Republish to | Notes |
|---|---|---|
| `jira` | `qacopilot.workflow.requested` | |
| `repo` | `qacopilot.jira.fetched` | |
| `diff` | `qacopilot.repo.ready` | |
| `qa_plan` | `qacopilot.diff.done` | |
| `scaffold` | `qacopilot.qa.plan.done` | ScaffoldWorker idempotency-skips if artifact exists |
| `memory` | `qacopilot.scaffold.done` | |
| `deployment` | `qacopilot.deployment.requested` | For ManualDeploymentWorker (CLI/UI). Automated failures have stage=`scaffold` in DLQ (ScaffoldWorker set it on emit) and route through `qa_plan_done` → idempotent skip → JenkinsWorker |

- Publishes to target topic, marks `dlq_events.status = "requeued"`

### SQLite `dlq_events` table

```sql
CREATE TABLE dlq_events (
    dlq_id      TEXT PRIMARY KEY,
    event_id    TEXT,
    run_id      TEXT NOT NULL,
    jira_id     TEXT,
    stage       TEXT,
    error       TEXT,
    status      TEXT DEFAULT 'dead',   -- dead | requeued
    received_at TEXT,
    event_json  TEXT                   -- full QACopilotEvent JSON for requeue
);
```

### New API endpoints

```
GET  /dlq                    → list dead events (limit=50)
POST /dlq/{dlq_id}/requeue   → republish to correct input topic
GET  /ui                     → Alpine.js dashboard HTML
```

### Alpine.js UI (`static/index.html`)

Served at `http://127.0.0.1:8000/ui`. Single HTML file, no build step, loads Alpine.js + Tailwind from CDN. **Look:** bright **gradient** background (sky / amber / cyan), **white frosted** panels, sky accents — tuned for readability in daylight.

**Features:**
- **New Run form** — ticket, service, LLM, `--full`, `--skip-memory`, **`max_repair_attempts`**, **`compile_gate_enabled`** (no-compile-gate checkbox)
- **Runs list** — live status dot (pulses blue when running); **failed** runs show a **one-line truncated** `workflow_runs.error` preview; **full error** on row hover (`title`) or in the detail panel; click row for detail
- **Run detail panel** — stage events timeline, pipeline progress bar (jira→repo→diff→qa_plan→scaffold→memory), error display, retry button
- **3-second polling** for active runs — stops automatically when run reaches `completed` or `failed`
- **DLQ tab** — dead events with stage, error, received time, requeue button; shows live count in tab label
- **Background refresh** — runs list every 5s, DLQ count every 15s

---

## Running the Full Stack

```bash
# 1. Start Kafka (one-time, leave running)
docker run -p 9092:9092 apache/kafka:3.7.0

# 2. Start workers (terminal 1)
cd QACopilot
python main.py workers start

# 3. Start orchestrator (terminal 2) — also starts DLQ consumer
python main.py serve

# 4. Trigger a run (any of these)
python main.py run PG-2157 --llm claude --full --max-repair-attempts 2   # CLI (polls until done)
curl -X POST http://127.0.0.1:8000/workflow \
  -H 'Content-Type: application/json' \
  -d '{"jira_id":"PG-2157","llm":"claude","full":true,"max_repair_attempts":2,"compile_gate_enabled":true}'
open http://127.0.0.1:8000/ui                    # Browser UI (same fields on New Run form)
```

**Without Kafka** (direct mode — Phase 2 fallback):
```bash
# Set enabled: false in configs/kafka.yaml
python main.py serve
python main.py run PG-2157   # routes through orchestrator in-process
```

---

## Reliability Fixes (2026-05-03)

Two bugs discovered from live run `f913a9f2` (PG-4027) — scaffold stage skipped because QA plan output was empty.

### Fix 1 — Empty LLM Response Guard (`agents/context_test_agent.py`)

**Root cause:** Gemini (and other providers) can return `resp.text = None` on safety-filter blocks or null API responses. The code silently converted `None → ""` and wrote a 2-line file (just the heading). The scaffold parser found zero test cases and skipped.

**Fix:**
```python
# After llm.complete():
if not resp.text or len(resp.text.strip()) < 200:
    raise RuntimeError(
        f"LLM returned empty/near-empty response for {issue.key} "
        f"(provider={resp.provider}, len={len(resp.text.strip())}). "
        "Possible: safety filter block, null response, or API error."
    )
```

**QAWorker now wraps `ctx_agent.analyze()` in `try/except → TransientError`** so BaseWorker retries with exponential backoff (10s → 30s → 60s) before routing to DLQ — instead of silently succeeding with a broken empty file.

### Fix 2 — Full Diff Not Reaching QA Agent (`workers/diff_worker.py` + `workers/qa_worker.py`)

**Root cause:** `DiffWorker` uses `full_diff` internally for its own LLM summary, but never included it in the Kafka payload (too large for Kafka messages). `QAWorker` always passed `full_diff=""` to `ContextTestAgent`, so the "Full Diff" section of the prompt was always blank.

**Fix — DiffWorker writes diff to disk:**
```python
# outputs/diffs/full_diff_{ticket}_{ts}.txt
diff_file = OUTPUTS_DIR / "diffs" / f"full_diff_{event.jira_id}_{ts}.txt"
diff_file.write_text(diff_data["full_diff"], encoding="utf-8")
# Kafka payload gets the path, not the content
return { ..., "full_diff_path": str(diff_file), ... }
```

**Fix — QAWorker reads it back before calling the agent:**
```python
full_diff_path = diff_payload.get("full_diff_path", "")
if full_diff_path and Path(full_diff_path).exists():
    full_diff = Path(full_diff_path).read_text(encoding="utf-8", errors="ignore")
# Falls back to "" gracefully if file missing (old payloads, skipped repo)
```

**Result:** `ContextTestAgent` now receives the actual diff content (up to `full_diff[:8000]` in the prompt). Section `### Full Diff (truncated)` is no longer blank.

### Files Changed

| File | Change |
|---|---|
| `agents/context_test_agent.py` | Empty response guard — raises `RuntimeError` if `len(text) < 200` |
| `workers/qa_worker.py` | Reads `full_diff` from disk path; wraps agent calls as `TransientError` |
| `workers/diff_worker.py` | Writes `full_diff` to `outputs/diffs/full_diff_{ticket}_{ts}.txt`; adds `full_diff_path` to payload |

### New Output File

```
outputs/diffs/
└── full_diff_{ticket}_{timestamp}.txt    ← raw git diff content (written by DiffWorker)
```

Referenced by `full_diff_path` in the `diff` stage artifact / Kafka payload. Read by `QAWorker` before calling `ContextTestAgent`.

---

## Scaffold quality gate + cookbook + metrics (2026-05)

**Goal:** Generated `pgp_automation` tests should compile on first delivery; track quality over time.

| Piece | Location | Behaviour |
|-------|----------|-----------|
| PG test cookbook | `QACopilot/docs/PG_MerchantStatus_TestCookbook.md` | Loaded **first** in `context_loader._priority_files()`; full text via `load_cookbook()` into **context-test** and **test-impl** prompts. |
| Context-test output | `agents/context_test_agent.py` | Cookbook at top of prompt; per-test-case **Allowed / Forbidden symbols**; fixed **Generation constraints** footer. |
| Test implementation | `agents/test_impl_agent.py` | Cookbook highest priority; regex ban on common hallucinations; optional **repair** prompt with Maven compiler tail. |
| Compile gate | `core/compile_gate.py` + `agents/scaffold_agent.py` | After `scaffold --write`, runs `mvn -q test-compile` in `pgp_automation` (skippable via `--no-compile-gate`). Repair loop for **new** classes when `--implement` + `--max-repair-attempts` > 0. **PR skipped** if compile still fails. |
| Metrics | `core/metrics.py` + `commands/metrics_cmd.py` | Appends one CSV row per `--write` to `outputs/metrics.csv`; CLI: `python main.py metrics show`. |
| Orchestrated scaffold | `orchestrator/app.py` → `publisher.py` → `scaffold_worker.py` | **`POST /workflow`** accepts `max_repair_attempts` (0–2, default 1) and `compile_gate_enabled` (default true); they are stored in run config, copied into each Kafka event’s **`metadata`**, and passed into **`ScaffoldAgent.run(...)`**. CLI **`run`** mirrors with **`--max-repair-attempts`** / **`--no-compile-gate`**. Not used for **`run --direct`** (no scaffold stage). |

**ScaffoldWorker** invokes the same **`ScaffoldAgent`** as the CLI; compile gate and repair counts follow the flags above whenever scaffold writes to disk.

---

## Phase 5 — Deployment Orchestration via JenkinMCP  ✅ Done

**Goal:** After scaffold raises a PR, auto-trigger a Jenkins deploy → TestNG suite execution cycle via JenkinMCP. No manual re-entry of context.

**Files:**
```
platform/qacopilot/
├── integrations/jenkinsmcp/
│   ├── __init__.py
│   └── client.py           # JenkinsMCPClient — adapts PipelineManager
├── parsers/
│   └── deployment_parser.py # NLP/regex → DeploymentPayload (no LLM needed)
├── agents/
│   └── jenkins_agent.py    # validate → deploy → poll → publish events
├── workers/
│   └── jenkins_worker.py   # JenkinsWorker + ManualDeploymentWorker
└── commands/
    └── deploy.py           # python main.py deploy PG-2157 --env qa12

configs/jenkins.yaml        # test_job, default_environment, timeouts
```

**Integration architecture (NO logic duplication):**

```
JenkinsWorker.process(scaffold.done event)
    │
    ├── skip if scaffold.skipped == True or pr_url missing
    │
    ├── resolve: service (event.service), service_branch (jira.json artifact),
    │            automation_branch = pgp_git.branch_name_for(jira_id),
    │            suite_xml = parsed from scaffold.json artifact → "temp/{jira_id}.xml",
    │            environment (event.metadata or jenkins.yaml default)
    │
    └── JenkinsAgent.run(payload)
            │
            └── JenkinsMCPClient.deploy_and_test()
                    │
                    └── JenkinMCP PipelineManager.start()   ← ALL Jenkins logic here
                            ├── deploy service (trigger_and_wait)
                            ├── run pgp-ondemand-regression (trigger_and_wait)
                            └── persist to JenkinMCP RunStore (runs.db)
```

**Credential sourcing:** QACopilot reads `JENKINS_URL`, `JENKINS_USER`, `JENKINS_API_TOKEN` from **JenkinMCP's own `.env`** file — never duplicated. Path resolved via `JENKINSMCP_ROOT` env var → `configs/jenkins.yaml` → sibling directory auto-detect.

**Suite XML path:** Scaffold generates `pgp_automation/testsuite/temp/PG-2157.xml`. The Jenkins test job receives `temp/PG-2157.xml` (relative to pgp_automation testsuite root).

**Kafka config additions (`configs/kafka.yaml`):**
```yaml
topics:
  deployment_requested:     "qacopilot.deployment.requested"
  deployment_started:       "qacopilot.deployment.started"
  deployment_completed:     "qacopilot.deployment.completed"
  deployment_failed:        "qacopilot.deployment.failed"
  suite_execution_started:  "qacopilot.suite.execution.started"
  suite_execution_completed:"qacopilot.suite.execution.completed"
  suite_execution_failed:   "qacopilot.suite.execution.failed"

consumer_groups:
  deployment: "deployment-workers"
```

**New CLI commands:**
```bash
python main.py deploy PG-2157 --env qa12                        # auto from artifacts
python main.py deploy --service theia --env qa12 \
    --branch RU_2_Feb_2026 --suite merchantstatus.xml           # explicit flags
python main.py deploy "deploy theia on qa12 using RU_2_Feb_2026"  # NLP
python main.py deploy status PG-2157                             # status check
python main.py workers start --worker deployment                  # Kafka worker mode
```

**New artifact:** `outputs/runs/<run_id>/deployment.json`
```json
{
  "pipeline_run_id": "...",
  "service": "theia", "environment": "qa12",
  "deploy_result": "SUCCESS",
  "suite_result": "SUCCESS",
  "suite_build_url": "http://jenkins:8080/job/pgp-ondemand-regression/456/"
}
```

**New `configs/jenkins.yaml`:**
```yaml
jenkinsmcp:
  root: ""   # auto-detected as ../JenkinMCP, or set JENKINSMCP_ROOT

jenkins:
  test_job: "pgp-ondemand-regression"
  default_environment: "qa12"
  valid_environments: [qa1..qa12, preprod, uat]
  deploy_timeout: 1800
  suite_timeout:  3600
  queue_timeout:  300
  poll_interval:  30
```

---

## Bug Fixes & Hardening (2026-05-07)

Comprehensive audit covering all phases. Every hardcoded value identified and made configurable.

### Fix 1 — Dynamic `BASE_BRANCH` in `pgp_git_client.py`

**Root cause:** `BASE_BRANCH = "release_qa"` was a module-level string constant — not overridable without code change.

**Fix:**
- Added `get_pgp_automation_base_branch()` to `core/config.py`:
  - Resolution order: `PGP_AUTOMATION_BASE_BRANCH` env var → `integrations.yaml pgp_automation.base_branch` → `"release_qa"` fallback
- Added `base_branch: release_qa` to `configs/integrations.yaml` under `pgp_automation:`
- `pgp_git_client.BASE_BRANCH` now calls `get_pgp_automation_base_branch()` at import time

**Files:** `core/config.py`, `core/pgp_git_client.py`, `configs/integrations.yaml`

---

### Fix 2 — `"release_qa"` Hardcoded in Jira PR-skip Comment (`scaffold_helpers.py`)

**Root cause:** `_notify_pr_skipped()` built a Jira comment body with the literal string `"release_qa"` — would show wrong branch if base branch changed.

**Fix:** Added `base_branch: str` parameter to `_notify_pr_skipped()`; call site passes `pgp_git.BASE_BRANCH`.

**File:** `workers/scaffold_helpers.py`

---

### Fix 3 — `automation_branch` Hardcoded as `f"{jira_id}-branch"` (Three Places)

**Root cause:** `jenkins_worker.py`, `commands/deploy.py` (×2), and `parsers/deployment_parser.py` all constructed the automation branch name independently as `f"{jira_id}-branch"`, bypassing `BRANCH_SUFFIX` constant in `pgp_git_client.py`. Any future change to the suffix would silently diverge.

**Fix:** All four sites now call `pgp_git.branch_name_for(jira_id)` (or `branch_name_for()` imported from that module). `deployment_parser.py` falls back to `f"{jira_id}-branch"` only if the import fails.

**Files:** `workers/jenkins_worker.py`, `commands/deploy.py`, `parsers/deployment_parser.py`

---

### Fix 4 — Dead Loop in `jenkins_worker.py` Suite XML Path Extraction

**Root cause:** A `for marker in ("testsuite/", "testsuite\\")` loop used the loop variable `marker` in its description but both iterations called `.find("testsuite/")` with a hardcoded string — `marker` was never used. The first iteration would always find the path and `break`; the second iteration was unreachable dead code.

**Fix:** Replaced with a simple `if/else`:
```python
normalized = xml_path.replace("\\", "/")
idx = normalized.find("testsuite/")
if idx != -1:
    suite_xml = normalized[idx + len("testsuite/"):]
else:
    suite_xml = f"temp/{os.path.basename(xml_path)}"
```

**File:** `workers/jenkins_worker.py`

---

### Fix 5 — `base` and `environment` Lost on Retry (`orchestrator/app.py`)

**Root cause:** `POST /workflow` handler saved `config` dict to SQLite without `base` or `environment`. When `POST /workflow/{run_id}/retry` ran, it reconstructed `PipelineRunner` without `base`, so retried runs used a wrong diff base branch.

**Fix:** `base` and `environment` now included in the config dict at run creation time; `retry_workflow` passes `base=config.get("base")` to `PipelineRunner`.

**File:** `orchestrator/app.py`

---

### Fix 6 — Service Name Not Normalized for JenkinMCP in `commands/deploy.py`

**Root cause:** When building `DeploymentPayload` from run artifacts, `jira_art.get("components", [None])[0]` returned raw Jira component names like `"Merchant Status"`. JenkinMCP's `services.json` uses kebab-case keys (`"merchant-status"`), so the lookup would silently fail.

**Fix:** Try `jira_art.get("service", "")` first — the Kafka path already normalizes it in `JiraWorker`. If empty, apply `.lower().replace(" ", "-")` to `components[0]` as fallback.

**File:** `commands/deploy.py`

---

### Fix 7 — `QACopilotEvent.from_json()` Brittle Against Schema Evolution (`events/schema.py`)

**Root cause:** `cls(**json.loads(data))` raised `TypeError: __init__() got an unexpected keyword argument` when the JSON contained any field not in the current dataclass — common during schema evolution or if old events are replayed from the DLQ after a field removal.

**Fix:**
```python
known = {f.name for f in fields(cls)}
return cls(**{k: v for k, v in d.items() if k in known})
```

**File:** `events/schema.py`

---

### Files Changed Summary — Round 1 (2026-05-07)

| File | Change |
|------|--------|
| `core/config.py` | Added `get_pgp_automation_base_branch()` — env var → integrations.yaml → fallback |
| `core/pgp_git_client.py` | `BASE_BRANCH` now calls `get_pgp_automation_base_branch()` at import |
| `configs/integrations.yaml` | Added `pgp_automation.base_branch: release_qa` |
| `workers/scaffold_helpers.py` | `_notify_pr_skipped()` accepts `base_branch` param instead of hardcoding |
| `workers/jenkins_worker.py` | `branch_name_for()` instead of `f"{jira_id}-branch"`; dead loop → if/else |
| `commands/deploy.py` | `branch_name_for()` in two places; service name kebab-normalization |
| `parsers/deployment_parser.py` | `branch_name_for()` with fallback for NLP path |
| `orchestrator/app.py` | `base` + `environment` persisted in config; `base` forwarded on retry |
| `events/schema.py` | `from_json()` strips unknown fields before construction |

---

## Bug Fixes & New Features (2026-05-07 Round 2)

### Feature — `claudecode` LLM Provider (Claude Pro subscription, no API key)

New provider that routes LLM calls through the `claude --print` CLI using the logged-in Claude Code session. Works with Claude Pro and Teams subscriptions without an `ANTHROPIC_API_KEY`.

**Implementation:**
- `llm/claudecode_provider.py` — new `ClaudeCodeProvider` class
- `llm/router.py` — registered `claudecode`; no API key check needed
- `configs/llm.yaml` — `provider: claudecode` set as default

**How it works:** Spawns `claude --print --model <model> --output-format json` as a subprocess, passes the prompt via **stdin** (not CLI args — avoids OS `ARG_MAX` limits for large 50KB+ prompts), parses JSON response for text + token counts.

```bash
# Use via CLI override:
python main.py qa plan PG-2157 --llm claudecode

# Or set as permanent default in configs/llm.yaml:
llm:
  provider: claudecode
```

Available models (match your subscription): `claude-sonnet-4-6`, `claude-opus-4-7`, `claude-haiku-4-5-20251001`

---

### Fix — `kafka_config.py` Descriptive KeyError Messages

**Root cause:** `get_topic(name)` and `get_consumer_group(name)` used bare `dict["key"]` indexing. If a topic or group name was missing from `kafka.yaml`, the error was `KeyError: 'deployment_foo'` with no context.

**Fix:** Both functions now raise `KeyError` with the full available key list:
```
KeyError: "Topic 'deployment_foo' not found in kafka.yaml under 'topics:'. Available: [...]"
```

**File:** `core/kafka_config.py`

---

### Fix — `kafka.yaml` YAML Syntax Error

**Root cause:** `suite_execution_completed:"qacopilot..."` — missing space after `:`. YAML block mappings require `key: value` (space after colon); without it the parser fails on the next line.

**Fix:** Added space: `suite_execution_completed: "qacopilot.suite.execution.completed"`

**File:** `configs/kafka.yaml`

---

### Files Changed Summary — Round 2

| File | Change |
|------|--------|
| `llm/claudecode_provider.py` | New provider — stdin-based subprocess to `claude --print --output-format json` |
| `llm/router.py` | Registered `claudecode`; no key check for it |
| `configs/llm.yaml` | Default provider changed to `claudecode`; added `claudecode` block |
| `core/kafka_config.py` | `get_topic()` / `get_consumer_group()` give descriptive `KeyError` with available keys |
| `configs/kafka.yaml` | Fixed missing space in `suite_execution_completed:` YAML key |

---

## Bug Fixes & Hardening (2026-05-07 Round 3)

### Problem 1: LLM generates illegal Java characters (backtick, em-dash, curly quotes)
**Root cause:** Claude (claudecode) outputs markdown-style inline code using backticks and typographic punctuation (em-dash `—`, curly quotes `""`). These are illegal outside Java string/char literals and cause `javac` to fail with `illegal character: '`'` and `illegal character: '—'`.

**Fix (`test_impl_agent.py`):**
- Added `_JAVA_CHAR_FIXES` table and `_sanitize_java_chars(text)` function
- Called from `_clean_response` — strips illegal chars before any validation or disk write
- Added Rule 9 to the LLM prompt: "ASCII only — no backticks, em-dashes, curly quotes"

Replacements: `—` → `-`, `–` → `-`, `'`/`'` → `'`, `"`/`"` → `"`, `` ` `` → removed, `…` → `...`

### Problem 2: MemoryWorker idempotency skips run completion
**Root cause:** When a worker restarts after a crash, it re-consumes uncommitted Kafka offsets. The `_handle` idempotency path re-emits and returns early — it never calls `db.update_run(status="completed")`. Runs processed via the idempotent path stay stuck as "running" in the DB forever.

**Fix (`base_worker.py`, `memory_worker.py`):**
- Added `_on_stage_done(event, payload)` hook to `BaseWorker` (no-op by default)
- `_handle` calls `self._on_stage_done(event, payload)` in **both** normal and idempotent paths
- `MemoryWorker` overrides `_on_stage_done` to call `complete_run()` + `db.update_run(status="completed")`
- Removed the inline `complete_run` / `db.update_run` calls from `MemoryWorker.process()` (moved to hook)

### Files Changed Summary — Round 3

| File | Change |
|------|--------|
| `agents/test_impl_agent.py` | `_JAVA_CHAR_FIXES`, `_sanitize_java_chars`, called from `_clean_response`; Rule 9 in prompt |
| `workers/base_worker.py` | `_on_stage_done` hook called in normal + idempotent paths |
| `workers/memory_worker.py` | Override `_on_stage_done` to mark run complete (was inline in `process()`) |

---

## LLM Model Routing — claudecode Task Tiers (2026-05-08)

When using the `claudecode` provider (Claude Pro/Teams subscription), each agent picks a model based on task complexity instead of sending everything to Sonnet.

### Tier Map

| Tier | Model | Used by |
|------|-------|---------|
| `heavy` | `claude-opus-4-7` | `ContextTestAgent` — deep diff analysis + structured test spec generation |
| `medium` | `claude-sonnet-4-6` | `TestImplAgent` — Java test code generation + repair passes |
| `light` | `claude-haiku-4-5-20251001` | `MemoryAgent`, `QAAgent`, `PRAgent`, `CoverageAgent`, `ContextAgent`, `DiffWorker`, direct diff summaries in `run.py` / `runner.py` |

### How It Works

`get_provider(override, task_tier)` in `llm/router.py`:
1. Reads `providers.claudecode.models.<tier>` from `configs/llm.yaml`
2. Falls back to `providers.claudecode.model` if tier not found
3. **Only applies to `claudecode`** — other providers (gemini, openai, ollama, claude) always use their single configured model

### Config (`configs/llm.yaml`)

```yaml
providers:
  claudecode:
    model: claude-sonnet-4-6   # fallback when no tier
    models:
      heavy: claude-opus-4-7
      medium: claude-sonnet-4-6
      light: claude-haiku-4-5-20251001
```

To change tier assignments, edit `models:` in `llm.yaml` — no code change needed.

---

## Bug Fixes & Hardening (2026-05-12 — Phase-Wide Analysis)

Full phase-by-phase audit of the live codebase. Five bugs fixed.

---

### Fix 1 — Memory/Deployment Parallel Terminal Race (`state.py`, `memory_worker.py`, `jenkins_worker.py`)

**Root cause:** `MemoryWorker._on_stage_done()` called `db.update_run(status="completed")` unconditionally. Both `MemoryWorker` and `JenkinsWorker` consume `scaffold.done` in parallel. If deployment fails (BaseWorker calls `db.update_run(status="failed")`), but memory finishes AFTER that, memory's unconditional write overwrites `"failed"` with `"completed"`. Run appears green in the UI despite a deployment failure.

Symmetrically, if deployment succeeded but memory had not yet finished, the run stayed `"running"` indefinitely because only memory ever set `status="completed"`.

**Fix — `try_complete_run()` added to `state.py`:**
```python
def try_complete_run(run_id: str) -> bool:
    """Set status='completed' only if not already 'failed' or 'completed'."""
    with _db() as conn:
        cur = conn.execute(
            "UPDATE workflow_runs SET status='completed', current_stage='done', updated_at=? "
            "WHERE run_id=? AND status NOT IN ('failed','completed')",
            (_now(), run_id),
        )
        return cur.rowcount > 0
```

**`MemoryWorker._on_stage_done()`** now calls `db.try_complete_run()` — no-op if deployment already failed.

**`JenkinsWorker._emit()`** now calls `db.try_complete_run()` when deployment succeeds — so if memory crashes or times out, the run still reaches `completed` rather than staying `running` forever.

```
Normal flow (deployment first):          deployment finishes → try_complete_run() → "completed"
                                         memory finishes  → try_complete_run() → rowcount=0, no-op ✓

Deployment failure:                      deployment fails → update_run(status="failed")
                                         memory finishes → try_complete_run() → rowcount=0, no-op ✓
                                         Run stays "failed" ✓

Memory crash (deployment succeeded):     deployment → try_complete_run() → "completed" ✓
                                         Run not stuck as "running" ✓
```

**Files:** `orchestrator/state.py`, `workers/memory_worker.py`, `workers/jenkins_worker.py`

---

### Fix 2 — ScaffoldWorker `max_repair_attempts` Not Capped (`workers/scaffold_worker.py`)

**Root cause:** `max_repair_attempts` was read directly from event metadata as an unconstrained integer. A caller could send `max_repair_attempts=99` (UI/API) and the scaffold compile-repair loop would run 99 LLM repair calls per stage, burning ~30+ minutes of API credits and blocking the worker.

**Fix:**
```python
# Before:
max_rep = int(event.metadata.get("max_repair_attempts", 1))

# After:
max_rep = min(max(0, int(event.metadata.get("max_repair_attempts", 1))), 2)
```

Hard cap at 2 — consistent with the UI's 0–2 dropdown and ScaffoldAgent's documented maximum.

**File:** `workers/scaffold_worker.py`

---

### Fix 3 — `typer.echo()` in `scaffold_agent.py` Worker Context (`agents/scaffold_agent.py`)

**Root cause:** Spec validator errors and the "[3/6] Calling LLM..." progress line used `typer.echo(..., err=True)`. This is fine for the CLI but silently swallowed in Kafka worker context (no stderr terminal) and would cause an `import typer` overhead in every scaffold run.

**Fix:** Replaced with `logger.warning()` / `logger.info()` using the module-level logger (resolved at call time, not module load).

```python
# Before:
import typer
typer.echo(f"  spec: {err}", err=True)
typer.echo(f"  ⚠ {n} case(s) skipped due to hard spec errors.", err=True)
typer.echo("[3/6] Calling LLM to generate full test implementations...")

# After:
_slog.warning("spec: %s", err)
_slog.warning("%d case(s) skipped due to hard spec errors.", len(spec_result.hard_errors))
_slog.info("[3/6] Calling LLM to generate full test implementations...")
```

**File:** `agents/scaffold_agent.py`

---

### Fix 4 — DLQ Routing Clarification for `deployment` Stage (`orchestrator/dlq_consumer.py`)

**Analysis:** The `_STAGE_TOPIC_IN` map had `"deployment": "deployment_requested"` with no comment. Analysis confirmed this is correct for `ManualDeploymentWorker` (which consumes `deployment.requested` for CLI/UI-triggered flows). For automated pipeline failures (JenkinsWorker consuming `scaffold.done`), the DLQ event's stage is `"scaffold"` (set by ScaffoldWorker on emit) — so routing goes through `qa_plan_done` → ScaffoldWorker (idempotent skip) → `scaffold_done` → JenkinsWorker. No code change required. Added a comment to clarify.

---

### Files Changed Summary — Phase Analysis (2026-05-12)

| File | Change |
|------|--------|
| `orchestrator/state.py` | Added `try_complete_run()` — conditional UPDATE that never clobbers `"failed"` |
| `workers/memory_worker.py` | `_on_stage_done()` uses `try_complete_run()` instead of unconditional update |
| `workers/jenkins_worker.py` | `_emit()` calls `try_complete_run()` on successful deployment |
| `workers/scaffold_worker.py` | `max_repair_attempts` capped at `min(max(0, n), 2)` |
| `agents/scaffold_agent.py` | Spec errors + progress logged via `logger` instead of `typer.echo` |
| `orchestrator/dlq_consumer.py` | Added comment explaining `"deployment"` routing for manual vs automated flows |

---

## Phase 6 — Java Version Resolution  ✅ Done

**Goal:** Every Jenkins deployment automatically uses the correct JDK for the service. Config-only upgrades — adding a new Java version or moving a service requires only `services.json` edits.

### How Jenkins selects the JDK

Jenkins deploy jobs expose a **`javaVersion` Active Choices dropdown** (build parameter) with values `java8` / `java17` / `java21`. QACopilot resolves the correct value from `services.json` and injects it as a build parameter — same job, JDK selected at trigger time.

```
params = {
  "Profile":      "qa12",
  "TheiaBranch":  "RU_2_Feb_2026",
  "javaVersion":  "java8",          ← injected by QACopilot
  "env_devops":   "pgp_qa12",       ← cascade-derived from Profile
  "env_qa":       "pgp_qa12",
  "env_namespace":"qa12",
  "account_id":   "929265682896",
}
```

For services that already have a dedicated Java-version-specific job (`deploy_jobs` in `services.json`), that job is preferred AND the `javaVersion` param is still injected.

---

### Config

**`JenkinMCP/jenkins-agent/services.json`** — `java_version` added per service (integer, not string):

| java_version | Services |
|---|---|
| 8 | theia, insta, payment-option-service, ff4j, ff4j-fatjar |
| 17 | mapping-service, communication-gateway, notification-queue, pgproxy-notification |
| 21 | merchant-status, refund-service, saved-card, subscription-service, link-based, api-gateway |
| _(not set)_ | All others — resolver WARNs and defaults to `default_java_version` from jenkins.yaml |

Services with a dedicated version-specific job also carry `deploy_jobs`:
```json
"subscription-service": {
  "java_version": 21,
  "deploy_job": "Preprod-BnR/subscription-service-e2e",
  "deploy_jobs": {
    "21": "Preprod-BnR/Subscription-job-java21"
  }
}
```

**`QACopilot/configs/jenkins.yaml`** — new fields:
```yaml
jenkins:
  supported_java_versions: [8, 11, 17, 21]   # reject any version outside this list at validation
  default_java_version: 17                    # fallback when service has no java_version
  java_param_name: "javaVersion"              # Jenkins build param name — matches UI dropdown
```

---

### New Files (QACopilot)

```
platform/qacopilot/
├── resolvers/
│   └── java_version_resolver.py   ← resolve(service) → int; as_jenkins_param() → {"javaVersion": "java8"}
└── validators/
    └── deployment_validator.py    ← service known + java supported + deploy job exists + env valid
```

---

### Resolution Flow

```
JenkinsWorker._build_payload()
  → reads java_version from event.metadata (if explicitly set by UI/API)
  → DeploymentPayload(java_version=N or None)

JenkinsAgent.run(payload)
  → if payload.java_version is None:
        JavaVersionResolver().resolve(service)  ← reads services.json → int (8/17/21)
  → DeploymentValidator.validate_all(service, java_version, env)
        fail-fast: service known? version supported? deploy job exists? env valid?
  → jmc.deploy_and_test(..., java_version=N)

JenkinsMCPClient.deploy_and_test()
  → pipeline.start(..., java_version=N)

PipelineManager._deploy_one(svc, state)
  → job = get_deploy_job_for_java(service, java_version)
         → deploy_jobs[str(version)] if declared (e.g. subscription java21 dedicated job)
         → else deploy_job                        (default job)
  → params = fill_reactive_params({Profile, Branch}, cascade_rules)
  → params["javaVersion"] = f"java{state.java_version}"   ← KEY STEP: param injection
  → trigger_and_wait(job, params)
```

---

### Param injection result per service

| Service | Deploy job selected | `javaVersion` param |
|---|---|---|
| theia | `Deploy-theia-service-e2e` (default) | `java8` |
| insta | `middleware+insta-service-e2e` | `java8` |
| merchant-status | `merchant-status-service-e2e` | `java21` |
| subscription-service | `Subscription-job-java21` ← dedicated | `java21` |
| mapping-service | `Deploy-mapping-service-e2e` | `java17` |
| middleware | `middleware+insta-service-e2e` | `java17` ← WARN, no config set |

---

### Future Java Upgrade (zero code change)

To move `merchant-status` from Java 21 → 23:
1. Add `23` to `jenkins.yaml supported_java_versions`
2. Change `"java_version": 21 → 23` in `services.json`
3. Jenkins will receive `javaVersion=java23` — dropdown must include that value on the job

To add a dedicated job for a service at a specific version:
```json
"theia": {
  "java_version": 8,
  "deploy_job": "Preprod-BnR/Deploy-theia-service-e2e",
  "deploy_jobs": {
    "11": "Preprod-BnR/Deploy-theia-java11"
  }
}
```
No code change. Resolver picks `deploy_jobs["11"]` when `java_version=11`.

---

## Phase 7 — Memory-after-Deployment Gate + Skipped Stages (2026-05-13)  ✅ Done

**Goal:** Guarantee that MemoryWorker always fires exactly once after a terminal deployment event (completed or failed), never in parallel with it. Add first-class support for skipped stages so the pipeline flows end-to-end even when deployment is skipped.

---

### Problem: Memory and Deployment Raced at scaffold.done

Before this phase both `memory-worker` and `jenkins-worker` subscribed to `scaffold.done`. Memory ran in parallel with deployment — so memory could start updating before the deployment result was known, and the run could be marked complete before Jenkins finished.

---

### New Pipeline Order (Kafka mode)

```
scaffold.done
    └── jenkins-worker
              ↓
    deployment_completed  OR  deployment_failed
              └── memory-worker
                        ↓
              memory.updated  →  run complete
```

MemoryWorker now subscribes to **both** `deployment_completed` and `deployment_failed`. It fires exactly once, after deployment reaches a terminal state.

**Files:**
- `workers/memory_worker.py` — `topic_in = [get_topic("deployment_completed"), get_topic("deployment_failed")]`
- `workers/jenkins_worker.py` — `_emit()` override (see below)

---

### JenkinsWorker `_emit()` Override — Skipped Deployment Gate Signal

When JenkinsWorker skips deployment (scaffold skipped, no pr_url, invalid payload, or DeploymentError), it must still publish a `deployment_completed` event so MemoryWorker fires.

```python
def _emit(self, event, payload, producer):
    if payload.get("skipped"):
        # No real deployment — publish gate signal so MemoryWorker can fire
        gate_event = _make_gate_event(event, payload)
        producer.produce(self.topic_out, value=gate_event.to_bytes(), ...)
    else:
        # Real deployment — JenkinsAgent already published via _publish callback
        # JenkinsWorker only updates run state
        db.try_complete_run(event.run_id)
```

Skip reasons written to `deployment.json`:
- `"scaffold_skipped"` — scaffold stage itself was skipped
- `"no pr_url in scaffold result"` — scaffold succeeded but PR not raised
- `"deployment_error"` — JenkinsAgent raised DeploymentError (still emits gate signal)

---

### Skipped Stages — First-Class Support

Any stage that returns `{"skipped": True, "reason": "..."}` from `process()` is treated as a first-class skip:

- `save_artifact()` in `run_state.py` detects `data.get("skipped") is True` and writes `"skipped"` to `run_meta.json` stages map
- `BaseWorker._handle()` emits `stage.skipped` to the DB event log (not `stage.done`) and still calls `_on_stage_done()` so the pipeline continues
- UI / CLI poll shows `⊘` icon for skipped stages
- Artifact file is still written — consumers can inspect the `reason` field

---

### BaseWorker Multi-Topic Subscribe

`topic_in` can now be `str` or `List[str]`:

```python
class MemoryWorker(BaseWorker):
    topic_in = [
        get_topic("deployment_completed"),
        get_topic("deployment_failed"),
    ]
```

`BaseWorker.subscription_topics()` normalises both forms. `_ingest_topic` is captured from `msg.topic()` so that TransientError republish goes to the exact topic that was consumed (not a hardcoded string).

---

### consumer_properties — Long-Poll Timeout for Deployment Worker

Jenkins polls can run 30–120 minutes. Kafka's default `max.poll.interval.ms` (5 min) kills the consumer before the poll completes.

**`configs/kafka.yaml`:**
```yaml
consumer_properties:
  deployment:
    max.poll.interval.ms: 7200000   # 2 hours
    session.timeout.ms: 120000
```

`get_consumer_extra_config(group_key)` in `kafka_config.py` reads `consumer_properties.<group_key>` and merges into the Kafka consumer config. `JenkinsWorker.group_key = "deployment"` picks this up automatically.

---

### Bug Fix 1 — DLQ Routing: `memory` stage must route to `deployment_completed`

**Before (wrong):** `"memory": "scaffold_done"` — requeuing a failed memory event would re-trigger the entire ScaffoldWorker → JenkinsWorker → MemoryWorker chain.

**After (correct):** `"memory": "deployment_completed"` — replays only the memory stage.

**File:** `orchestrator/dlq_consumer.py` → `_STAGE_TOPIC_IN`

---

### Bug Fix 2 — `complete_run()` Guarded by `try_complete_run()` Result

**Before (wrong):** `MemoryWorker._on_stage_done()` called `complete_run(run_id)` (file layer) unconditionally, then called `try_complete_run()` (DB layer). If deployment had already failed, `run_meta.json` would get `"completed"` while SQLite kept `"failed"` — file/DB inconsistency.

**After (correct):**
```python
def _on_stage_done(self, event, payload):
    updated = db.try_complete_run(event.run_id)
    if updated:
        complete_run(event.run_id)   # file layer only if DB transitioned
        logger.info("[%s] ── run complete ──", event.run_id[:8])
    else:
        logger.info("[%s] memory done — run already in terminal state", event.run_id[:8])
```

**File:** `workers/memory_worker.py`

---

### Files Changed Summary — Phase 7 (2026-05-13)

| File | Change |
|------|--------|
| `workers/memory_worker.py` | `topic_in` = `[deployment_completed, deployment_failed]`; `complete_run()` guarded by `try_complete_run()` result |
| `workers/jenkins_worker.py` | `_emit()` override publishes `deployment_completed` gate signal for skipped deployments |
| `workers/base_worker.py` | `topic_in: str | List[str]`; `_ingest_topic` from `msg.topic()`; `get_consumer_extra_config()` merged; `stage.skipped` event when payload is skipped |
| `core/run_state.py` | `save_artifact()` writes `"skipped"` to `run_meta.json` stages when `data.get("skipped") is True` |
| `configs/kafka.yaml` | `consumer_properties.deployment`: `max.poll.interval.ms: 7200000`, `session.timeout.ms: 120000` |
| `orchestrator/dlq_consumer.py` | DLQ routing: `"memory"` → `"deployment_completed"` (was `"scaffold_done"`); comment updated |

---

## Phase 8 — Deep-Audit Bug Fixes (2026-05-14)  ✅ Done

Full end-to-end reliability audit followed by targeted fixes. Eight bugs eliminated.

---

### Fix 1 — Gate Signal Not Flushed for Skipped Deployments (CRITICAL)

**Root cause:** `JenkinsWorker._emit()` skipped-deployment branch called `poll(0)` (non-blocking) after `produce()`. If the broker was briefly unavailable or the process crashed before the next periodic flush, the gate signal to `deployment_completed` was silently dropped and MemoryWorker never fired — run stuck in "running" forever.

**Fix:** Replaced `self._producer.poll(0)` with `self._producer.flush()` in the skipped branch, matching the pattern already used for JenkinsAgent's `_publish` callback messages.

**File:** `workers/jenkins_worker.py` — `_emit()`

---

### Fix 2 — Jenkins TimeoutError Started Parallel Pipelines (HIGH)

**Root cause:** `TimeoutError` raised by `JenkinsAgent.run()` was caught by the generic `except Exception` handler in `JenkinsWorker.process()` and re-raised as `TransientError`. BaseWorker retried by republishing to `scaffold.done`. Each retry called `jmc.deploy_and_test()` — starting a new Jenkins pipeline. After 3 retries: 3 parallel pipelines deploying to the same environment simultaneously. `deployment_failed` was also published multiple times (once per retry attempt).

**Fix:** Added an explicit `except TimeoutError` handler in `JenkinsWorker.process()` that returns `{"skipped": True, "reason": "jenkins timeout: ..."}`. This is a terminal outcome — no retry, gate signal still published via `_emit()`.

**File:** `workers/jenkins_worker.py` — `process()`

---

### Fix 3 — assertAll Regex Missed Whitespace Variants (HIGH)

**Root cause:** `_ASSERT_ALL_RE = re.compile(r"\bsoftly\.assertAll\(\)")` required zero whitespace inside `()`. LLMs commonly generate `softly.assertAll( )`. The CodeValidator's `MISSING_ASSERT_ALL` check silently passed, soft assertions went to PR, and at runtime all `softly.assertThat()` assertions never executed — tests appeared green.

**Fix:** `_ASSERT_ALL_RE = re.compile(r"\bsoftly\.assertAll\s*\(")` — matches the method call regardless of whitespace.

**File:** `core/code_validator.py`

---

### Fix 4 — Wrong Cookbook Injected for Non-merchant-status Services (HIGH)

**Root cause:** `load_cookbook(service)` fell back to `PG_TEST_COOKBOOK` (merchant-status cookbook) when a service had no skill directory. Refund-service, theia, insta, and any other service without a skill directory got merchant-status forbidden tokens and API patterns injected. Tests were generated for the wrong service model, silently.

**Fix:** When a *service* argument is provided but no skill exists, return `""` and log a WARNING. Only fall back to `PG_TEST_COOKBOOK` when called with no service argument (backward-compatible for existing callers).

**File:** `core/context_loader.py` — `load_cookbook()`

---

### Fix 5 — Repair Loop Cycled Between Two Errors (HIGH)

**Root cause:** The repair-loop fingerprint check compared only to the IMMEDIATELY PREVIOUS iteration (`if fp == last_fingerprint: break`). If the LLM alternated between two different compile errors (A→B→A→B), the fingerprint changed each iteration and the loop ran all `max_repair_attempts` without converging — wasting full API budget on a non-converging repair.

**Fix:** Replaced `last_fingerprint` single-value comparison with `seen_fingerprints: set`. The loop breaks if the current fingerprint was seen in ANY prior iteration, not just the last one.

**File:** `agents/scaffold_agent.py` — compile-repair loop

---

### Fix 6 — Retry Always Used Direct Mode, Never Deployed (MEDIUM)

**Root cause:** `POST /workflow/{run_id}/retry` always created a `PipelineRunner` (direct mode) regardless of Kafka state. Retried runs never went through JenkinsWorker. Users who retried a failed run that had originally gone through Kafka got a run that stopped before deployment — silently.

**Fix:** Retry now re-publishes to `workflow.requested` via `WorkflowPublisher` when Kafka is enabled, reusing the original config. Falls back to `PipelineRunner` only when Kafka is disabled or publish fails. Response includes `"mode": "kafka"` or `"mode": "direct"`.

**File:** `orchestrator/app.py` — `retry_workflow()`

---

### Fix 7 — Unbounded Diff File Write / Read (MEDIUM)

**Root cause:** `DiffWorker` wrote the full git diff to disk with no size check. `qa_worker` read the file entirely into memory. A 100 MB+ diff (large monorepo merge-squash) could exhaust disk space at write time and OOM the qa_worker process at read time.

**Fix:** Hard cap at 5 MB (`5 * 1024 * 1024` bytes). If the diff is larger, it is truncated with a WARNING log line showing the original and capped byte count. Write uses `write_bytes(encoded[:_DIFF_MAX_BYTES])` to cap at the encoded byte level.

**File:** `workers/diff_worker.py`

---

### Fix 8 — No Warning When QA Plan Runs Without Code Context (MEDIUM)

**Root cause:** When repo checkout was skipped (no valid branch found), `DiffWorker` emitted `{skipped: True, changed_files: []}` and `QAWorker` called `QAAgent` with an empty diff — generating tests purely from the Jira description with no code context. The run completed green with a useless QA plan. No signal to the user.

**Fix:** `QAWorker.process()` now logs a WARNING when `diff_payload.get("skipped")` is True or `changed_files` is empty, telling the operator to check branch checkout. The pipeline still continues (graceful degradation) but the warning is now visible in logs and the orchestrator event log.

**File:** `workers/qa_worker.py`

---

### Files Changed Summary — Phase 8 (2026-05-14)

| File | Change |
|------|--------|
| `workers/jenkins_worker.py` | `_emit()`: `poll(0)` → `flush()` for gate signal; new `except TimeoutError` returns skipped instead of TransientError |
| `core/code_validator.py` | `_ASSERT_ALL_RE`: `r"\bsoftly\.assertAll\(\)"` → `r"\bsoftly\.assertAll\s*\("` |
| `core/context_loader.py` | `load_cookbook()`: return `""` + WARNING when service has no skill, never inject merchant-status cookbook for other services |
| `agents/scaffold_agent.py` | Repair loop: `last_fingerprint` → `seen_fingerprints: set`; breaks on any repeated fingerprint |
| `orchestrator/app.py` | `retry_workflow()`: re-publishes to Kafka when enabled; PipelineRunner only as fallback |
| `workers/diff_worker.py` | Full diff write capped at 5 MB with WARNING log |
| `workers/qa_worker.py` | WARNING logged when diff is empty/skipped so operator knows QA plan has no code context |

---

---

## Phase 9 — Standalone / Remote Deployment Hardening (2026-05-14)

All issues that would break deployment on a remote server or container were identified and fixed.

### Issues Found and Fixed

| # | Issue | File | Fix |
|---|-------|------|-----|
| 1 | `bootstrap_servers` hardcoded in `kafka.yaml`, no env var override | `core/kafka_config.py` | `get_bootstrap_servers()` checks `KAFKA_BOOTSTRAP_SERVERS` env var first |
| 2 | `DB_PATH` set at module load from `PLATFORM_ROOT`, not configurable | `orchestrator/state.py` | `QACOPILOT_DB_PATH` env var checked at module load |
| 3 | `serve --host` defaults to `127.0.0.1` — rejects remote connections | `commands/serve.py` | Default changed to `0.0.0.0`; overridable via `QACOPILOT_HOST` env var |
| 4 | `get_checkout_root()` had no env var override — forced `~/pgRepos` | `core/config.py` | `GIT_CHECKOUT_ROOT` env var checked first |
| 5 | Workers startup log showed raw yaml value, not effective broker address | `commands/workers_cmd.py` | Now calls `get_bootstrap_servers()` so env var override is reflected |
| 6 | No Dockerfile | (new) | `Dockerfile` created — Python 3.11-slim + git, exposes 8000 |
| 7 | No docker-compose.yml | (new) | `docker-compose.yml` created — Kafka (KRaft) + orchestrator + workers |
| 8 | `.env.example` missing deployment env vars | `.env.example` | Added all 5 new env vars with documentation |

### Complete Env Var Reference

| Env Var | Default | Purpose |
|---------|---------|---------|
| `JIRA_BASE_URL` | — | Jira instance URL |
| `JIRA_EMAIL` | — | Jira auth email |
| `JIRA_TOKEN` | — | Jira API token |
| `BITBUCKET_USERNAME` | — | Bitbucket username |
| `BITBUCKET_APP_PASSWORD` | — | Bitbucket app password |
| `ANTHROPIC_API_KEY` | — | Claude LLM |
| `OPENAI_API_KEY` | — | OpenAI LLM |
| `GEMINI_API_KEY` | — | Gemini LLM |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server |
| `QACOPILOT_ORCHESTRATOR_API_KEY` | — | Bearer key for DELETE endpoints |
| `PGP_AUTOMATION_ROOT` | `<monorepo>/pgp_automation` | Maven module path |
| `PG_AUTOMATION_MONOREPO_ROOT` | auto-detected | Monorepo root |
| `ALLURE_ANALYZER_ROOT` | auto-detected | AllureAIAnalyzer path |
| **`KAFKA_BOOTSTRAP_SERVERS`** | from `kafka.yaml` | Kafka broker address |
| **`QACOPILOT_HOST`** | `0.0.0.0` | Orchestrator bind host |
| **`QACOPILOT_DB_PATH`** | `outputs/qacopilot.db` | SQLite DB path |
| **`GIT_CHECKOUT_ROOT`** | `~/pgRepos` | Service repo checkout dir |
| **`QACOPILOT_ORCHESTRATOR_URL`** | `http://127.0.0.1:8000` | Orchestrator URL for CLI/workers |

Bold = added in Phase 9.

### Docker Quickstart

```bash
# 1. Build and start all services
cp .env.example .env
# Fill in secrets in .env (JIRA_*, BITBUCKET_*, ANTHROPIC_API_KEY, etc.)
docker compose up -d

# 2. Check health
curl http://localhost:8000/health

# 3. Trigger a run
curl -X POST http://localhost:8000/workflow \
  -H 'Content-Type: application/json' \
  -d '{"jira_id": "PG-2157", "service": "merchant-status"}'

# 4. View logs
docker compose logs -f orchestrator
docker compose logs -f workers
```

### Volume Mounts (Persistence)

| Volume | Container path | Purpose |
|--------|---------------|---------|
| `qacopilot-data` | `/app/data` | SQLite DB (`qacopilot.db`) |
| `qacopilot-outputs` | `/app/outputs` | Run artifacts (jira.json, diff, qa_plan, scaffold, memory) |
| `qacopilot-memory` | `/app/memory` | Service memory markdown files |
| `repos` | `/app/repos` | Service repo clones (via `repo clone <service>`) |

To use host-mounted repos instead of the named volume:
```yaml
# In docker-compose.yml under workers.volumes:
- /path/to/your/pgRepos:/app/repos
```

### What Doesn't Containerize Automatically

| Item | Reason | Resolution |
|------|---------|-----------|
| `pgp_automation` Maven module | Java build tool — not in container | Mount via `PGP_AUTOMATION_ROOT` volume or skip scaffold on server |
| Jenkins credentials | Credentials are org-specific | Set `JENKINS_TOKEN` / `JENKINS_URL` via `.env` |
| Service repos | Not committed to this repo | Cloned via `python main.py repo clone <service>` after startup; persisted in `repos` volume |

---

## Phase A–E — Multi-Jira Batch Orchestration  ✅ Done

### Overview

Parallel orchestration of multiple Jira tickets in one atomic batch run.

```
POST /batch  →  N workflow.requested events (one per Jira, same batch_id)
               │
               ▼ (parallel — each Jira runs jira→repo→diff→qa independently)
        [jira-worker × N]  →  [repo-worker × N]  →  [diff-worker × N]  →  [qa-worker × N]
               │
               ▼ qa-worker routes batch runs → qacopilot.context.ready (not qa.plan.done)
        [context-barrier-worker]   ← one consumer, collects all N context.ready events
               │  (atomic SQLite barrier: fires only when all N contexts are resolved)
               ▼
        N × generation.requested   (one per ready run)
               │
               ▼ (ScaffoldWorker subscribes to both qa.plan.done AND generation.requested)
        [scaffold-worker × N]  →  [jenkins-worker × N]  →  [memory-worker × N]
```

### Phase A — Batch State (DB + REST)

**New tables:**
```sql
CREATE TABLE batch_runs (
    batch_id            TEXT PRIMARY KEY,
    name                TEXT,
    status              TEXT DEFAULT 'context_building',  -- context_building | generating | completed | failed
    total_count         INTEGER NOT NULL,
    context_ready_count INTEGER DEFAULT 0,
    on_context_failure  TEXT DEFAULT 'require_all',       -- require_all | best_effort
    config              TEXT,
    started_at          TEXT,
    updated_at          TEXT,
    error               TEXT
);

CREATE TABLE batch_run_members (
    batch_id          TEXT NOT NULL,
    run_id            TEXT NOT NULL,
    jira_id           TEXT NOT NULL,
    service           TEXT,
    context_status    TEXT DEFAULT 'pending',    -- pending | ready | failed
    generation_status TEXT DEFAULT 'pending',    -- pending | completed | failed
    PRIMARY KEY (batch_id, run_id)
);
```

**New REST endpoints:**
```
POST /batch                       → create batch, publish N workflow.requested events
GET  /batch                       → list batches (with status rollup)
GET  /batch/{batch_id}            → batch detail + all member run statuses
POST /batch/{batch_id}/retry      → retry a failed batch (resets + re-publishes all members)
```

**Failure policies (set at batch creation):**
- `require_all` — any context prep failure fails the entire batch immediately
- `best_effort` — proceed with Jiras that successfully built context; fail the rest

### Phase B — Barrier Synchronization

**New worker:** `ContextBarrierWorker`
- Subscribes to `qacopilot.context.ready`
- Calls `try_advance_batch_to_generation(batch_id, run_id)` — atomic SQLite barrier
- When all N members resolve: publishes `generation.requested` for each ready run
- Skipped returns emit nothing; barrier pending returns emit nothing

**`QAWorker._emit()` override:**
- `event.batch_id` set → routes to `qacopilot.context.ready` (barrier path)
- `event.batch_id` None → routes to `qacopilot.qa.plan.done` (single-Jira path, unchanged)

**`ScaffoldWorker.topic_in`** changed from string to list:
```python
topic_in = [get_topic("qa_plan_done"), get_topic("generation_requested")]
```

**New Kafka topics:**
```yaml
context_ready:        "qacopilot.context.ready"
generation_requested: "qacopilot.generation.requested"
```

### Phase C — Git Worktree Isolation

Same-service parallel Jiras get isolated working trees — no branch conflicts.

**`GitClient.for_service(service, run_id=None)`:**
- `run_id=None` (single-Jira) → uses shared `<checkout_root>/<service>` (unchanged)
- `run_id` set (batch) → creates `<checkout_root>/.worktrees/<run_id>/<service>` via `git worktree add --detach`

**`get_service_worktree_path(service, run_id)`** — new helper in `config.py`

**RepoWorker and DiffWorker** pass `run_id if event.batch_id else None` to agents

**MemoryWorker._on_stage_done()** calls `GitClient.remove_worktree()` + `git worktree prune` for batch runs

**Clone semaphore** in `repo_worker.py`:
```python
_CLONE_SEMAPHORE = threading.BoundedSemaphore(3)
```
Gates `agent.clone_service()` calls to prevent concurrent clone pile-up.

### Phase D — Branch Isolation + UI

**pgp_automation branch naming:**
- Single-Jira: `PG-1234-branch` (unchanged)
- Batch: `qacopilot/PG-1234-<batch_id[:8]>` (namespaced, unique per batch run)

**Batch UI** (`/ui/batches`, `/ui/batches/:batchId`):
- Batch list — name, status badge, progress bar, failure policy chip, duration, age
- Batch detail — stats cards, progress bar, per-member table (context status, run status, stage, PR/error), retry button (shown only when `status == 'failed'`)
- Create batch form — ticket textarea, name, service, LLM, env, failure policy toggle

### Phase E — Hardening

**Barrier timeout (`core/housekeeping.py`, `state.py`):**
- Background daemon thread ticks every 5 minutes (configurable: `HOUSEKEEPING_TICK_SECONDS`)
- `fail_stale_batches(timeout_seconds=7200)` — fails batches stuck in `context_building` > 2h
- Configurable: `BATCH_BARRIER_TIMEOUT_HOURS` env var

**Worktree periodic cleanup (same housekeeping thread, every ~1h):**
- Scans `<checkout_root>/.worktrees/` for run_id dirs
- Skips dirs where run is `queued`/`running`
- Removes stale worktrees via `GitClient.remove_worktree()` + prunes empty dirs
- Configurable: `WORKTREE_MAX_AGE_HOURS` env var

**LLM concurrency semaphore (`llm/router.py`):**
```python
_LLM_SEMAPHORE = threading.BoundedSemaphore(int(os.environ.get("LLM_MAX_CONCURRENCY", "5")))
```
Applied inside `_TokenCountingProxy.complete()` — gates all providers uniformly.

**`POST /batch/{batch_id}/retry`:**
- Only allowed when `batch.status == 'failed'`
- `reset_batch_for_retry()` — atomic reset: batch → `context_building`, members → `pending`, runs → `queued`
- Re-publishes Kafka events for all members; falls back to `PipelineRunner` when Kafka disabled
- Retry button visible in the Batch Detail UI

**Env vars added in Phase E:**
| Var | Default | Purpose |
|-----|---------|---------|
| `BATCH_BARRIER_TIMEOUT_HOURS` | `2` | Auto-fail batches stuck in context_building |
| `WORKTREE_MAX_AGE_HOURS` | `6` | Stale worktree cleanup age threshold |
| `HOUSEKEEPING_TICK_SECONDS` | `300` | Housekeeping loop frequency |
| `LLM_MAX_CONCURRENCY` | `5` | Max concurrent LLM API calls |

---

## Phase 13 — PR-First Change Analysis Strategy  ✅ Done (2026-05-15)

_DiffWorker now prefers Bitbucket/GitHub PR semantic data over raw git diff when PR data is sufficiently complete._

### Decision layer (`core/pr_sufficiency.py`)

Rule-based 0–1 scorer. No LLM involved — fast (< 1 ms), deterministic.

| Score range | Decision | What happens |
|------------|----------|-------------|
| ≥ 0.65 | `pr_analysis` | PR data only; git diff skipped entirely |
| ≥ 0.40 | `hybrid` | PR data + git diff merged |
| < 0.40 | `git_diff` | Pure git path (unchanged from before) |

**Signals (positive):**
| Signal | Weight |
|--------|--------|
| fetch_succeeded | +0.15 |
| changed_files_present | +0.25 |
| full_diff_present | +0.25 |
| state_merged | +0.10 |
| state_open | +0.05 |
| description_present (≥100 chars) | +0.08 |
| reviewer_comments | +0.05 |
| commit_messages_nontrivial | +0.04 |
| scoped_change (1–30 files) | +0.03 |

**Penalties / forced-zero:** DECLINED state → score=0; empty changed_files → score=0; mega-PR (>50 files) → −0.10; config-only files → −0.15; no diff + not merged → −0.20.

**Operator tuning:** Thresholds configurable in `configs/integrations.yaml` under `pr_first:` → `pr_analysis_threshold` / `hybrid_threshold`. Defaults: 0.65 / 0.40.

---

### New files

| File | Purpose |
|------|---------|
| `core/pr_reader.py` | Parse PR URLs (Server/Cloud/GitHub), fetch PR data, structured `PRData` + `ReviewComment` |
| `core/pr_sufficiency.py` | Confidence scorer — `score_or_fallback(pr, fetch_error) → ConfidenceResult` |
| `core/change_context.py` | Unified `ChangeContext` model — factories `from_pr()`, `from_git()`, `from_hybrid()`, `jira_only()` |
| `utils/metrics_writer.py` | Append-only `outputs/metrics.csv` — one row per diff decision for threshold tuning |

---

### PR URL resolution — three-tier lookup

1. Jira dev-status API (`/rest/dev-status/1.0/issue/detail`)
2. `_extract_pr_from_comments()` regex — Bitbucket Server, Cloud, GitHub, generic
3. **NEW**: Branch-to-PR reverse lookup via Bitbucket Cloud API — tries all candidate workspaces from `services.yaml`

Wired in both `jira_worker.py` (Kafka path) and `JiraAgent.fetch()` (CLI path).

---

### PromptBuilder: `_change_context_section()`

New section rendered only when `source in ("pr_analysis", "hybrid")`. Injects:
- PR title, state, author, merged_at
- PR description (≤1200 chars)
- Reviewer comments (≤5), unresolved count warning

Lives separately from `_diff_section()` — `_diff_section()` is unchanged.

---

### Pipeline wiring (end-to-end)

```
DiffWorker (builds ChangeContext)
  → to_diff_payload() [backward-compat + PR additive keys]
  → QAWorker (forwards all PR fields into ctx_agent.analyze())
  → ContextTestAgent (passes to diff_context dict)
  → PromptBuilder._change_context_section() (renders in LLM prompt)
```

`runner.py` Stage 2 (direct mode) mirrors `DiffWorker` PR-first path exactly.

---

### metrics.csv

Every diff decision appended to `outputs/metrics.csv`:
```
ts, run_id, jira_id, service, source, confidence, changed_files, pr_url, fallback_reason
```
Use this to observe `source` distribution over real runs and tune thresholds accordingly.

---

## Phase G — Hybrid Merging + Tuning  ✅ Done (2026-05-15)

### `_merge_contexts(pr, git)` — extracted helper (`core/change_context.py`)

Previously inline logic inside `from_hybrid()`. Now a named, testable module-level function with improved merging rules:

| Data | Rule |
|------|------|
| `changed_files` | PR list first (semantic/reviewed); git extras appended (catches files Bitbucket API may omit) |
| `full_diff` | `[PR DIFF]` primary + `[GIT DIFF — additional code-level detail]` secondary; graceful when either missing |
| `diff_stat` | PR stat preferred; both shown on separate lines when they differ |
| `commit_log` | PR commit messages preferred (structured); git log as fallback |
| `base_branch` | PR `base_branch` authoritative; git fallback |

### Operator-tunable thresholds (`configs/integrations.yaml`)

```yaml
pr_first:
  pr_analysis_threshold: 0.65   # score >= this → skip git diff
  hybrid_threshold: 0.40        # score >= this → merge PR + git
```

`pr_sufficiency.load_thresholds()` reads these at runtime (config is `@lru_cache` — warm on repeat calls). Sanity check: `hybrid < high < 1.0`; falls back to module defaults if malformed.

### Phase F — UI Observability  ✅ Done (2026-05-15)

1. `GET /workflow/{run_id}/artifacts` — `source`, `confidence`, `pr_title`, `fallback_reason` already emitted by `to_diff_payload()`; docs updated.
2. React diff stage card — shows `source`, `confidence`, `pr_title`, `fallback_reason`.
3. Run timeline — **Change Source badge** (`pr_analysis`/`hybrid`/`git_diff`/`jira_only`) + **Confidence bar** (0–100%) in diff stage entry.

---

## Phase 10 — Branch Extraction, Scaffold Deadlock, Forbidden Token & Worker Crash-Restart  ✅ Done (2026-05-15)

**Goal:** Fix four independent bugs that caused silent pipeline failures: branch lookup misses, scaffold worker deadlock, conditional forbidden-token bypass, and permanent worker death on any exception.

---

### Fix 1 — Branch extraction from Jira comments (`core/jira_client.py`)

`_extract_branch_from_comments()` was missing several real-world patterns used in Paytm Jira comments:

- **`{{feat/PG-5423}}` template syntax** — Paytm Codion bot wraps branch names in double braces. Added `\{\{([a-zA-Z0-9/_.\-]+)\}\}` as highest-priority pattern. Also added `_extract_double_brace_from_raw_json()` + `_extract_double_brace_branch()` as belt-and-suspenders scans of raw API JSON (ADF may strip braces during text extraction).
- **`branch - X` hyphen separator** — `branch[\s:=\-]+` now covers colon, equals, hyphen, space.
- **`"branch name is X"`** — `branch\s+name[\s:=is]+` adds `is` as a separator token.
- **Context keywords** — `checkout|on branch|created branch|raised PR for|working on` patterns added.
- **Paytm prefixes** — `tests/`, `fix/`, `refactor/`, `test/` added alongside existing `feature/`, `bugfix/`, `hotfix/`, `release/`.
- **Ticket-keyed branches** — `[A-Z]+-\d+[-_][a-zA-Z0-9/_.\-]{3,}` matches `PG-5850-fix`.
- **File-extension guard** — candidates ending in `.md`, `.xml`, `.java`, `.yaml` etc. are rejected (prevents matching QACopilot output filenames via `test/` prefix).
- **`_INVALID_BRANCH_WORDS`** expanded with `is`, `was`, `be`, `been`, `has`, `have`, `in`, `on`, `at`, `to`.

Branch resolution order: `_get_branch_from_dev_info()` → `_extract_branch_from_comments(comments)` → `_extract_branch_from_comments([description])` → `_extract_double_brace_branch()` → `_extract_double_brace_from_raw_json()`.

---

### Fix 2 — Scaffold nested filelock deadlock (`core/pgp_git_client.py` + `workers/scaffold_helpers.py`)

`scaffold_helpers.py` held `_repo_lock()` (filelock instance A), then called `pgp_git.setup_branch_for_ticket()` which also called `_repo_lock()` (filelock instance B, same file). On Linux, `flock()` is per-open-file-description — two different `open()` calls = two separate lock holders → deadlock. Workers were permanently stuck after consuming a Kafka message — log frozen at "setting up pgp_automation branch", lock held for 20 min, then silent death.

**Fix:** Extracted `_setup_branch_for_ticket_unlocked()` in `pgp_git_client.py` containing the git logic without a lock. `setup_branch_for_ticket()` remains public and wraps it with `_repo_lock()` for standalone callers. `scaffold_helpers.py` calls `_setup_branch_for_ticket_unlocked()` directly since it already holds the lock.

**Critical invariant:** Any new code path inside `scaffold_helpers.py` that needs git operations MUST call the `_unlocked` variant directly. Never call `setup_branch_for_ticket()` from inside `_repo_lock()`.

---

### Fix 3 — Forbidden token `apply_if_also_present` ignored (`core/service_skill.py` + `agents/test_impl_agent.py`)

`forbidden-tokens.yaml` supports conditional entries: `apply_if_also_present: "other.token"` means the ban only fires when both tokens appear in the same file. This was completely ignored — all tokens were treated as unconditional.

**Result:** `body.resultInfo.resultStatus` was banned for merchant-status but the condition (`apply_if_also_present: "txnStatus.getResponse"`) was stripped. Valid GetPaymentStatus usage was flagged → all tests fell back to stubs → `methods_added=0` → no commit → no PR → deployment skipped silently.

**Fix:**
- `service_skill.py`: Added `forbidden_token_entries()` returning full entry dicts. `forbidden_tokens()` returns only entries WITHOUT `apply_if_also_present`.
- `test_impl_agent.py`: `_scan_forbidden()` rewrites — unconditional global tokens checked flat; service tokens checked via `forbidden_token_entries()` with guard: if `apply_if_also_present` is set and the guard token is NOT in the source, the token is not flagged.

---

### Fix 4 — Worker crash-restart loop (`workers/base_worker.py`)

`BaseWorker.run()` had `try/finally` around the Kafka poll loop — any unhandled exception escaped the loop, ran `consumer.close()` in `finally`, and let the exception propagate to the thread. Thread death → main process exited. No retry, no supervisor.

**Fix:** Added outer `while True` restart loop around the entire subscribe+poll block. On any exception: log error, close consumer (best-effort), sleep `backoff` seconds, reinitialise a fresh `Consumer`, re-subscribe, resume polling. `backoff` starts at 5s, doubles on each crash, caps at 120s.

**Critical invariant:** Do not add `sys.exit()` or bare `raise` inside worker `process()` methods — use `TransientError` (Kafka retry) or return `{"skipped": True}` (graceful skip). The crash-restart loop is a last-resort safety net, not a substitute for proper error handling.

---

## Phase 12 — Deep Reliability Audit  ✅ Done (2026-05-15)

**Goal:** Systematic audit of the full platform — nine bugs fixed across core worker infrastructure, state management, and API surface.

---

### Fix 1 — `auto.offset.reset: "latest"` on crash-restart (`workers/base_worker.py`)

The `run()` outer restart loop re-created the Kafka consumer with `auto.offset.reset: "latest"`. Any message published while the worker was down was permanently lost. **Fix:** Changed to `"earliest"`. Idempotency guards (`load_artifact` check) absorb any duplicate redeliveries.

---

### Fix 2 — `time.sleep(delay)` blocks consumer thread during retry backoff (`workers/base_worker.py`)

`TransientError` handler called `time.sleep(delay)` (up to 60s). This blocked the consumer thread — Kafka's `max.poll.interval.ms` timer counts time between `poll()` calls, so sleeping caused consumer group eviction + message redelivery to another consumer.

**Fix:** Replaced with a 1-second tick loop that calls `self._consumer.poll(0)` between sleeps:
```python
_deadline = time.monotonic() + delay
while time.monotonic() < _deadline:
    self._consumer.poll(0)  # resets max.poll.interval.ms timer
    _remaining = _deadline - time.monotonic()
    if _remaining > 0:
        time.sleep(min(1.0, _remaining))
```

---

### Fix 3 — DiffWorker missing `max.poll.interval.ms` override (`configs/kafka.yaml`)

DiffWorker had no explicit `consumer_properties` entry — used Kafka's default 5-minute `max.poll.interval.ms`. **Fix:** Added:
```yaml
diff:
  max.poll.interval.ms: 600000    # 10 min
  session.timeout.ms: 60000
```

---

### Fix 4 — Dual-store status inconsistency (`core/run_state.py`)

`create_run()` in the file-layer wrote `"status": "running"` to `run_meta.json` while SQLite `state.create_run()` wrote `"queued"`. UI reads SQLite — they disagreed until JiraWorker started. **Fix:** Changed `run_state.create_run()` to write `"status": "queued"`.

---

### Fix 5 — Non-atomic `_write_json()` (`core/run_state.py`)

`_write_json()` called `path.write_text()` directly. A crash mid-write left a partial JSON file. **Fix:** Atomic write via temp file + rename — `tmp.replace(path)` maps to `rename()` syscall (atomic on POSIX and Windows Python 3.3+).

---

### Fix 6 — `_fired_runs` memory leak in ContextBarrierWorker (`workers/context_barrier_worker.py`)

`_emit()` called `discard()` on `_fired_runs` after the idempotency check. If an exception occurred before `_emit()` was called, the entry leaked forever. **Fix:** Moved `discard()` to the very start of `_emit()`, always cleaning up regardless of path.

---

### Fix 7 — Batch abort leaves orphaned FS run directories (`orchestrator/app.py`)

Kafka publish failure in `POST /batch` called `db.update_run(status="failed")` for queued runs but did NOT call `delete_run_directory()`. **Fix:** Added `delete_run_directory()` for every aborted run AND `db.update_run(run_id, status="failed")` for the current run.

---

### Fix 8 — Silent base-branch fallback in RepoWorker (`workers/repo_worker.py`)

When a feature branch didn't exist remotely, RepoWorker fell back to `base_branch` and returned `skipped: False`. DiffWorker then ran `git diff base_branch..base_branch` → empty diff → shallow tests with no error surfaced.

**Fix:** Feature-branch-not-found now returns `skipped: True` with a descriptive reason. Run event log shows `repo: skipped` so the operator knows.

---

### Fix 9 — No force-delete for runs stuck in "running" (`orchestrator/app.py`)

`DELETE /workflow/{run_id}` blocked deletion of runs with `status == "running"`. If a Kafka broker died, all active runs stayed permanently stuck with no way to clean them up.

**Fix:** Added `?force=true` query parameter that bypasses the running guard. Requires `QACOPILOT_ORCHESTRATOR_API_KEY` auth. Logs a warning with the forced deletion context. Use only when Kafka is confirmed dead and the run has no live worker.

---

## Phase 14 — Enterprise Hardening (Fix Groups C–K)  ✅ Done (2026-05-16)

**Goal:** Full audit and hardening pass across the orchestrator pipeline. Nine fix groups across 11 files.

---

### Fix Group C — Jenkins TimeoutError → Failure (not Skipped)

**File:** `workers/jenkins_worker.py`

`JenkinsWorker.process()` caught `TimeoutError` and returned `{"skipped": True}`. `BaseWorker._emit()` treats skipped runs as completed → run stayed "completed" after a pipeline timeout.

**Fix:** `TimeoutError` now returns `{"skipped": False, "success": False, "status": "TIMEOUT", "error": "..."}`. `_emit()` marks the run **failed**. `ManualDeploymentWorker` also gained an explicit `except TimeoutError`.

**Critical invariant:** Jenkins `TimeoutError` is always terminal — never `TransientError`. Two Jenkins pipelines running in parallel to the same environment corrupt state.

---

### Fix Group E — PRReader Resilience + Scoring Correctness

**Files:** `core/pr_reader.py`, `core/pr_sufficiency.py`, `core/change_context.py`, `core/prompt_builder.py`

- **E1 — PRReader retry loop:** `read()` retries once (3s backoff) on `Timeout`, `ConnectionError`, HTTP 429/503 before propagating.
- **E2 — Case-insensitive state comparison:** `score()` now calls `pr.state.upper()` and compares against `"OPEN"`, `"MERGED"`, `"DECLINED"`. Bitbucket Server and Cloud return different cases.
- **E3 — Bitbucket Cloud `reviewer_comments_resolved_unknown` flag:** Cloud API doesn't expose resolved status. `PRData` and `ChangeContext` carry `reviewer_comments_resolved_unknown: bool`. PromptBuilder renders a note when True.

---

### Fix Group F — Observability Improvements

**Files:** `core/prompt_builder.py`, `core/service_skill.py`, `core/context_loader.py`

- **F1:** `_diff_section()` logs INFO with original vs truncated char count when budget is exceeded.
- **F2:** `service_skill.py _read()` logs WARNING (not DEBUG) when `cookbook.md` or `flows.md` is absent.
- **F3:** `context_loader.mine_test_examples()` logs DEBUG with top-5 `(filename, score)` pairs after ranking.

---

### Fix Group G — Batch State Machine Gaps

**Files:** `orchestrator/state.py`, `orchestrator/dlq_consumer.py`

- **G1:** `fail_stale_batches()` and `fail_stale_generating_batches()` now `UPDATE workflow_runs SET status='failed'` within the same transaction as the batch update. Individual run rows no longer stay "running" after batch timeout.
- **G2:** DLQ dedup key changed to `event.event_id` (was `uuid4()`). `INSERT OR IGNORE` is now idempotent on crash+restart.
- **G3:** After `add_dlq_event()`, DLQConsumer calls `db.fail_batch_member_for_run(event.run_id)` to unblock the context barrier.

---

### Fix Group H — Concurrency + Logging Safety

**Files:** `core/git_client.py`, `agents/repo_agent.py`

- **H1 — Worktree TOCTOU race:** `GitClient.for_service()` catches `RuntimeError` from `add_worktree()`, checks if `worktree_path.exists()` (race winner created it), and reuses silently.
- **H2 — `typer.echo()` removed from daemon thread:** `repo_agent.sync()` replaced `typer.echo()` with `logger.warning()` — `typer.echo()` is not thread-safe.

---

### Fix Group I — LLM Timeout + Memory File Safety

**Files:** `workers/diff_worker.py`, `workers/memory_worker.py`

- **I1:** `llm.complete(prompt)` runs inside `ThreadPoolExecutor` with `result(timeout=120)`. `TimeoutError` → `TransientError`. Without this, a stalled LLM call blocks the consumer thread indefinitely.
- **I2:** Filelock timeout increased 120s → 300s (memory updates with large LLM context take 2–4 min). `_on_stage_done()` now calls `complete_run()` unconditionally after `try_complete_run()` — even when it returns `False` — ensuring `run_meta.json` stays in sync with DB.

---

### Fix Group J — Data Integrity

**Files:** `events/schema.py`, `orchestrator/dlq_consumer.py`

- **J1:** `from_json()` raises `ValueError` if `run_id`, `jira_id`, or `event_type` are absent or empty. Previously, a missing `run_id` silently generated a new UUID — all run correlation broke silently.
- **J2:** `requeue_event()` now increments `retry_count` instead of resetting to 0. Resetting allowed an infinite DLQ cycle (auto-retry → DLQ → reset → auto-retry → ...).

---

### Fix Group K — Scaffold PR Idempotency

**Files:** `agents/scaffold_agent.py`, `core/bitbucket_client.py`

On Kafka re-delivery of `scaffold_done`, `_commit_push_pr()` would re-run git commit + push + `create_pr()`, potentially creating a duplicate PR.

**Fix (two-part):**
1. `bitbucket_client.py` — Added `_lookup_server_pr_by_branch()` (Bitbucket Server REST API) and `find_open_pr_for_branch(remote_url, branch)`.
2. `scaffold_agent.py _commit_push_pr()` — Before the commit block, calls `find_open_pr_for_branch()`. If an open PR exists → returns `(existing_url, None)` immediately, no git operations.

---

## Phase 15 — Token Efficiency + UI Visibility  ✅ Done (2026-05-17)

**Goal:** Eight layered LLM token optimizations + two infra fixes (direct-mode UI visibility, Vite IPv4 proxy).

---

### P-OPT-1 — Class-level batch generation (`agents/test_impl_agent.py`)

`_generate_class_batch()` sends all methods of one class in a single LLM call using delimiter format:
```
// ===BEGIN:MethodName===
<method>
// ===END:MethodName===
```
`_parse_batch_response()` extracts per-method blocks, runs forbidden-token + code-validation checks. Methods that fail validation return `None` — caller falls back to per-method generation.

**Activation:** `len(class_cases) > 1 and not compile_error`. Repair passes always fall back to per-method (error context is method-specific and must not be shared).

**Impact:** N methods in one class = N-1 fewer full static-context transmissions per class — the single biggest token reduction.

---

### P-OPT-2 — Shared `ImplPromptPrefix` across repair passes (`agents/scaffold_agent.py`, `agents/test_impl_agent.py`)

`generate_implementations()` accepts `prefix: Optional[ImplPromptPrefix] = None`. In `_run_compile_gate()`, `repair_prefix` is built ONCE before the while loop and passed to every `generate_implementations()` call. Without this, each repair iteration re-read cookbook, mined examples, loaded Java sources — rebuilding identical context 2–3× per ticket.

**Critical:** Never pass `prefix=repair_prefix` for the INITIAL generation call — let P-OPT-8 cache handle it.

---

### P-OPT-3 — Targeted repair: strip only failing methods (`agents/scaffold_agent.py`)

In `_run_compile_gate()` repair loop, `strip_methods_for_repair(gf.path, failing_method_names)` strips only the failing methods. Previously, new files were deleted (`gf.path.unlink()`) and all methods regenerated — including 3–5 passing methods alongside 1–2 failing ones.

---

### P-OPT-5 — Spec pre-checks before LLM call (`agents/test_impl_agent.py`)

Before each LLM call, warns (non-blocking) when:
1. Spec text contains a forbidden token — almost always copied verbatim into generated code, causing near-certain stub fallback
2. `api_under_test` is not in the skill index — `_api_names` set built once per `generate_implementations()` call from `java_api_index()`

---

### P-OPT-6 — Scoped compile error context per method (`agents/test_impl_agent.py`)

`_subset_error_for_method(compile_error, method_name)` returns only lines that mention the method + 2-line context window. Falls back to full tail for import errors. Caps output at `REPAIR_COMPILE_ERROR_TAIL_CHARS`.

**Impact:** A 4-class file generates 4 sets of errors. Sending all errors for every method repair wasted 60–80% of repair prompt budget on irrelevant noise.

---

### P-OPT-7 — Token budget warnings (`core/token_tracker.py`)

Thresholds per stage: 50,000 input tokens → `logger.warning` (once per stage); 150,000 → `logger.error` (once per stage). Flags reset in `start()`, checked in `record()`. Never blocks generation.

---

### P-OPT-8 — In-process `ImplPromptPrefix` cache (`core/impl_prompt_prefix.py`)

```python
_PREFIX_CACHE: dict = {}   # {key: {"prefix": ImplPromptPrefix, "ts": float}}
_PREFIX_CACHE_TTL = 300    # seconds
```

Cache key: `f"{service}:{tier}:{md5(diff[:200] + '|' + sorted_files)[:8]}"` — includes diff fingerprint so different diffs always get fresh context. Bypassed when `compile_error` is set (repair prefixes are error-specific). Eviction: oldest entry removed when cache exceeds 20 entries.

---

### Direct-mode UI visibility (`commands/run.py`)

`_run_direct()` created runs in the filesystem but NOT in SQLite. UI reads SQLite exclusively → direct-mode runs were invisible.

**Fix:** Added `_db_sync(run_id, **kwargs)` helper (never raises) and explicit `_odb.create_run()` + `_odb.update_run(status="running", current_stage="jira")` at pipeline start. Every stage transition, failure, and completion mirrors to SQLite via `_db_sync()`.

**Rule:** Any new stage added to `_run_direct()` must call `_db_sync(run_id, current_stage="<stage>")` at entry and `_db_sync(run_id, status="failed", ...)` on failure.

---

### Vite IPv4 proxy fix (`frontend/vite.config.ts`)

Changed all proxy targets from `http://localhost:8000` → `http://127.0.0.1:8000`. On macOS, Node.js resolves `localhost` to `::1` (IPv6); FastAPI server binds `127.0.0.1` (IPv4) → `ECONNREFUSED ::1:8000` appeared as "Offline" badge in the UI.

Added missing `/batch` proxy route for batch API endpoints.

**Rule:** Never use `localhost` in Vite proxy targets — always `127.0.0.1`.

---

## RAG Platform — Phases 2–5 (Retrieval-Augmented Generation)  ✅ Done (2026-05-18)

**Goal:** Build a full retrieval-first, retrieval-grounded, low-hallucination platform. Four phases layered on top of the Kafka pipeline: retrieval-grounded context, coverage graph, self-improving retrieval, and prefetch cache with 4-level compile repair.

---

### RAG Phase 2 — Retrieval-Grounded Context

**`retrieval/context_assembler.py`:** `RetrievedContext` dataclass + `RetrievalContextAssembler` class. `assemble()` calls the retriever in parallel (5 threads), budget-caps each section (cookbook 2000 tok, java_api 1500 tok, examples 1500 tok), sets `fallback_used=True` when ES empty.

**`core/impl_prompt_prefix.py`:** RAG retrieval block fires before file-based fallbacks. Populates `cookbook_block`, `java_api_sources`, `examples` from retrieval; only file-loads what retrieval left empty. `ImplPromptPrefix` gains `retrieval_chunk_count: int` and `retrieval_avg_compile_weight: float`.

**`core/prompt_builder.py`:** `build_retrieval_grounded_prompt()` — uses retrieval context for cookbook + forbidden section; falls back to `build()` when retrieval disabled or empty.

**`agents/context_test_agent.py`:** Wraps `build()` with retrieval-grounded path when `RetrievalConfig.is_enabled()`.

---

### RAG Phase 3 — Coverage Graph

**`retrieval/coverage_graph.py`:** ES-backed knowledge graph of testable scenarios.
- `CoverageNode` dataclass with `to_doc()` / `_hit_to_node()`.
- `CoverageOntologyExtractor._PROMPT` extracts JSON from flows.md via LLM.
- `CoverageGraphManager`: `populate_from_flows()`, `get_coverage_gaps()`, `mark_scenario_covered()`, `mark_scenario_covered_async()`, `detect_duplicates()`.
- `get_manager()` — double-checked locking singleton.

**`retrieval/es_client.py`:** Added `doc_exists()` and `update_doc()`.

**`agents/context_test_agent.py`:** Fetches coverage gaps + duplicate warnings, prepends to `effective_output_format`.

**`agents/scaffold_agent.py`:** After compile success, calls `mark_scenario_covered_async()` for each test case.

**`commands/skill.py`:** `skill index --coverage` flag calls `CoverageGraphManager.populate_from_flows()`.

---

### RAG Phase 4 — Self-Improving Retrieval

**`retrieval/learned_indexer.py`:** Three fire-and-forget async indexers: `index_forbidden_candidate_async()`, `index_cookbook_patch_async()`, `index_overlay_additions_async()`. Non-canonical learned chunks use `compile_success_weight=0.30` (canonical ≥ 0.50).

**`retrieval/retriever.py`:** Removed `_term_filter("canonical", True)` filter — non-canonical chunks now included in retrieval; `compile_success_weight` sort keeps canonical first. Added `_sparse_log` tracker + `get_sparse_services(threshold)`.

**`llm/router.py`:** `get_provider_with_retrieval_signal()` — downgrades tier when `chunk_count ≥ 4 and avg_weight > 0.65` (heavy→medium, medium→light). Never upgrades.

**`agents/test_impl_agent.py`:** Uses `get_provider_with_retrieval_signal()` for model selection.

**`skill_learning/*`:** `skill_forbidden_learner`, `skill_cookbook_patcher`, `skill_patch_proposer` each call async indexers after writing outputs. **2026-06-07 fix:** `skill_patch_proposer` now stores `chunk_ids` field in each overlay entry (computed via `chunk_java_file` at write-time, ES-independent). `skill_overlay_pruner` now calls `es_client.delete_doc()` for pruned entries using stored chunk_ids (P6 ES cleanup). `skill_auto_promoter` now calls `es_client.update_doc(compile_success_weight=1.0)` for auto-promoted entries (P7 ES sync). `es_client.delete_doc()` added. Legacy entries without chunk_ids backfilled on first pruner run via `_backfill_chunk_ids()`.

**`orchestrator/app.py`:** `/retrieval/stats` adds `coverage_graph` index size + `sparse_services`.

---

### RAG Phase 5 — Prefetch Cache + 4-Level Compile Repair

**`retrieval/prefetch_cache.py`** (new):
- Process-level in-memory cache: `(service, md5(query[:600])[:12])` → `(RetrievedContext, timestamp)`.
- TTL 600s, max 100 entries (oldest evicted).
- `put(service, query_text, ctx)`, `get(service, query_text)`, `stats()`.

**`workers/retrieval_enrichment_worker.py`** (new):
- `topic_in = get_topic("diff_done")`, separate consumer group `"retrieval_enrichment"`.
- `process()`: extracts service + diff text, calls `RetrievalContextAssembler.assemble()` with 2s timeout, stores result in prefetch cache.
- Optional — pipeline works identically without it; downstream workers fall back to inline retrieval.

**`retrieval/context_assembler.py`:** `assemble()` checks `prefetch_cache.get(service, query_text)` BEFORE ES query (skipped when `compile_errors` set — repair contexts must not be reused).

**`agents/scaffold_agent.py`** — 4-level compile repair:
- Cap raised: `min(max(0, max_repair_attempts), 4)` (was 2). `_LLM_REPAIR_CAP = 2`.
- **Level 1-2** (repair_iter ≤ 2): existing LLM targeted-method repair, unchanged.
- **Level 3** (repair_iter == 3): `_attempt_import_injection()` — extracts unknown class symbols from error text, queries ES java_api_chunks for fully-qualified names, injects missing `import` statements. No LLM.
- **Level 4** (repair_iter == 4): `_attempt_stub_fallback()` — strips failing method bodies, writes compile-safe `throw new UnsupportedOperationException()` stubs. Always compiles. Sets `result.repair_fallback = "stub_fallback_L4"`.

**Critical invariants:**
- `retrieval_enrichment` consumer group must be separate from `qa` — both consume `diff.done` but must have independent offsets.
- Prefetch cache key uses `query_text[:600]` — same truncation as `impl_prompt_prefix.py`.
- L4 stub fallback always sets `repair_fallback = "stub_fallback_L4"` so metrics can track it.
- `ScaffoldWorker` in `workers/scaffold_worker.py` has its own cap: must be updated to `min(..., 4)` to allow L3/L4 end-to-end.

---

## RAG Layer — Infrastructure Setup (Installed 2026-05-19)

> Full runbook: [`docs/ElasticsearchSetup.md`](ElasticsearchSetup.md)

### What was installed

| Component | Version | How |
|-----------|---------|-----|
| Elasticsearch | 7.17.4 | `brew install elastic/tap/elasticsearch-full` |
| elasticsearch-py | 8.19.3 | `.venv/bin/pip install "elasticsearch>=7,<9"` |
| sentence-transformers | 5.5.0 | `.venv/bin/pip install sentence-transformers` |
| all-MiniLM-L6-v2 | — | HuggingFace model (cached after first download) |

### Workarounds applied

| Issue | Fix |
|-------|-----|
| ES bundled JDK missing on ARM | Symlinked OpenJDK 11 to `libexec/jdk.app/Contents/Home/` |
| ML plugin crash on ARM | `xpack.ml.enabled: false` in `elasticsearch.yml` |
| Zscaler SSL blocks HuggingFace | Appended Zscaler chain certs to certifi bundle; `HF_HUB_OFFLINE=1` post-download |

### Start command

```bash
ES_JAVA_OPTS="-Xms512m -Xmx512m" /opt/homebrew/bin/elasticsearch -d -p /tmp/es.pid
```

### Indexed (2026-05-19)

```
pgp-automation:  cookbook=15  flows=10  java_api=977  examples=0 (expected — framework skill)
```

---

## What Was Intentionally Not Built

| Skipped | Reason |
|---|---|
| Multiple Kafka brokers / Zookeeper | Single broker + KRaft is fine locally |
| Avro / Protobuf schemas | JSON is readable and sufficient at this scale |
| Redis for state | SQLite handles hundreds of concurrent runs without a network dep |
| asyncio in workers | LLM calls are slow network I/O; threading is simpler and sufficient |
| Docker per worker | Single-machine, all workers as threads in one process |
| Event sourcing / CQRS | 6 sequential steps — this is not a distributed transaction problem |
| React/Vue | Alpine.js in one HTML file is everything needed |
| Saga pattern | Pipeline is linear — no compensating actions required |
