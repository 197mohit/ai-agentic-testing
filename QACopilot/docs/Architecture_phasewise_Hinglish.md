# QACopilot — Kafka-Driven Architecture (Hinglish mein samjho)

_Last updated: 2026-05-19 — Phase 10: branch extraction, scaffold deadlock, forbidden-token fix, worker crash-restart; Phase 12: 9 reliability bugs fixed; Phase 14: Enterprise Hardening C–K; Phase 15: token efficiency P-OPT-1–8 + direct-mode UI + Vite fix; RAG Phases 2–5: retrieval platform._

---

## Kafka kyun laaya?

Pehle wala CLI ekdum seedha-saadha tha — ek stage crash ho jaaye toh poora run khatam. Kafka ne yeh sab fix kar diya:

| Problem tha | Solution kya kiya |
|---|---|
| LLM calls 60–120 seconds tak block karti thi | Workers alag threads mein chalte hain; ek slow run baaki sab ko nahi rokta |
| Crash ho jaaye toh saara kaam barbaad | Har stage ka output `outputs/runs/<run_id>/<stage>.json` mein save hota hai |
| CLI block karti thi — kuch pata nahi chal raha tha | SQLite + REST API + UI polling se real-time status milti hai |
| Transient failure pe retry nahi tha | BaseWorker retry loop hai — exponential backoff ke saath, phir DLQ |
| Koi observability nahi thi | Har stage ka event SQLite mein likha jaata hai; UI pe pipeline dikhti hai |

---

## Poora Architecture ek nazar mein

```
┌─────────────────────────────────────────────────────────────┐
│      Alpine.js UI — GET /ui (light gradient theme)             │
│  New Run · Runs (failed = error preview) · Detail · DLQ        │
└────────────────────┬────────────────────────────────────────┘
                     │ HTTP — POST /workflow bhejo
                     ▼
┌─────────────────────────────────────────────────────────────┐
│       FastAPI Orchestrator  (python main.py serve)           │
│                                                              │
│  POST /workflow          → run banao, event publish karo     │
│  GET  /workflow          → recent runs ki list               │
│  GET  /workflow/{run_id} → status + current stage            │
│  GET  /workflow/{run_id}/events    → poora event log         │
│  GET  /workflow/{run_id}/artifacts → stage ka JSON data      │
│  POST /workflow/{run_id}/retry     → failed run dobara chalaao│
│  GET  /dlq               → dead events ki list               │
│  POST /dlq/{id}/requeue  → wapas topic pe bhejo              │
│                                                              │
│  Fallback: Kafka band ho toh PipelineRunner thread chalta hai│
└────────────────────┬───────────────────┬────────────────────┘
                     │ publish            │ state updates
                     ▼                   ▼
           Kafka (127.0.0.1:9092)    SQLite (outputs/qacopilot.db)
                     │                   ▲
                     │                   │ har stage update karta hai
                     ▼                   │
┌─────────────────────────────────────────────────────────────┐
│                  Worker Pipeline                              │
│                                                              │
│  qacopilot.workflow.requested  ← yahan se shuru              │
│         │                                                     │
│         ▼  [jira-worker] — Jira se ticket fetch karo         │
│  qacopilot.jira.fetched                                       │
│         │                                                     │
│         ▼  [repo-worker] — branch checkout karo              │
│  qacopilot.repo.ready                                         │
│         │                                                     │
│         ▼  [diff-worker] — diff banao aur LLM se summary lo  │
│  qacopilot.diff.done                                          │
│         │                                                     │
│         ▼  [qa-worker] — QA plan ya --full context-test       │
│  qacopilot.qa.plan.done                                       │
│         │                                                     │
│         ▼  [scaffold-worker] — Java stubs likhta hai (--full) │
│  qacopilot.scaffold.done                                      │
│         │                                                     │
│         ├──▶  [memory-worker] — service memory update karo    │
│         │      qacopilot.memory.updated                        │
│         │                                                     │
│         └──▶  [jenkins-worker] — deploy + suite run karo      │
│                qacopilot.deployment.completed / .failed        │
│                                                               │
│  qacopilot.dlq  ◄── koi bhi worker fail ho toh yahan aata hai│
│         │                                                     │
│         ▼  [DLQConsumer — orchestrator process ke andar]      │
│  SQLite dlq_events table mein save ho jaata hai               │
└─────────────────────────────────────────────────────────────┘
                     │ file artifacts
                     ▼
         outputs/runs/<run_id>/<stage>.json
```

---

## Scaffold compile gate + cookbook + metrics (2026-05)

**Motivation:** LLM se bana Java aksar compile nahi hota — ab pipeline khud `mvn -q test-compile` chala ke PR rokti hai, aur har `--write` run `outputs/metrics.csv` mein log hoti hai.

| Cheez | Kahan | Kya karta hai |
|-------|-------|----------------|
| Cookbook | `docs/PG_MerchantStatus_TestCookbook.md` | `context_loader` mein pehle load; `context_test_agent` + `test_impl_agent` prompts mein poora text |
| Compile gate | `core/compile_gate.py`, `scaffold_agent.py` | `--write` ke baad `mvn -q test-compile`; fail pe repair (optional); PR skip |
| Metrics | `core/metrics.py`, `metrics_cmd.py` | `python main.py metrics show` — dogfood numbers |
| **`run --full` + Kafka** | `app.py`, `publisher.py`, `scaffold_worker.py` | **`POST /workflow`** / CLI se **`max_repair_attempts`** + **`compile_gate_enabled`** → event **`metadata`** → **ScaffoldAgent** ( **`run --direct`** pe scaffold hi nahi) |

Detail English: **[Architecture_phasewise.md](Architecture_phasewise.md)** (same section title).

---

## Phase 5 — JenkinMCP Deployment  ✅ Ho gaya

Scaffold PR raise hone ke baad automatically Jenkins deploy + TestNG suite trigger hoti hai.

| Cheez | Kahan | Kya karta hai |
|-------|-------|----------------|
| `JenkinsWorker` | `workers/jenkins_worker.py` | `scaffold.done` consume karta hai; `JenkinsAgent` call karta hai |
| `JenkinsAgent` | `agents/jenkins_agent.py` | Validate → deploy → poll → events publish |
| `JenkinsMCPClient` | `integrations/jenkinsmcp/client.py` | JenkinMCP ka `PipelineManager` load karta hai (collision-safe) |
| `DeploymentParser` | `parsers/deployment_parser.py` | NLP text ya dict → `DeploymentPayload` (bina LLM ke) |
| `deploy` CLI | `commands/deploy.py` | `python main.py deploy PG-2157 --env qa12` |

Detail English: **[pilotJenkins.md](pilotJenkins.md)**.

---

## Bug Fixes & Hardening (2026-05-07)

Saare phases ka full audit — hardcoded values dhundhe aur dynamic banaye.

| Fix | Kya tha | Kya kiya |
|-----|---------|----------|
| `BASE_BRANCH` | `"release_qa"` hardcoded string | `get_pgp_automation_base_branch()` via env var / `integrations.yaml` |
| PR-skip Jira comment | `"release_qa"` literal comment mein | `base_branch` param `_notify_pr_skipped()` mein |
| `automation_branch` (3 jagah) | `f"{jira_id}-branch"` hardcode | `pgp_git.branch_name_for(jira_id)` everywhere |
| Suite XML loop | Dead loop — `marker` variable use hi nahi hua | Simple `if/else` |
| Retry `base` loss | `base` + `environment` config mein save nahi tha | Dono ab SQLite config mein hain |
| Service name format | Jira ka `"Merchant Status"` JenkinMCP ko dete the | `.lower().replace(" ", "-")` normalization |
| `from_json()` brittleness | Unknown JSON fields → `TypeError` | Known fields filter ke baad construct |
| **kafka.yaml syntax** | `suite_execution_completed:"..."` — colon ke baad space nahi tha | Space add kiya; `workers list` ab kaam karta hai |
| **`kafka_config.py` errors** | `get_topic(name)` → cryptic `KeyError: 'xyz'` | Available keys ke saath descriptive error message |
| **`claudecode` provider** | Prompt CLI arg se jaata tha — bade prompts fail | Stdin se jaata hai ab; ARG_MAX issue khatam |

### Round 2 — Naya Feature: `claudecode` LLM Provider

Claude Pro / Teams subscription se LLM calls karo — `ANTHROPIC_API_KEY` ki zaroorat nahi.

```bash
# Default ab claudecode hai — kuch set nahi karna
python main.py qa plan PG-2157

# Explicit override
python main.py qa plan PG-2157 --llm claudecode
python main.py qa plan PG-2157 --llm gemini   # fallback agar chahiye
```

`claude --print` subprocess spawn hota hai existing logged-in session se. Prompt stdin se jaata hai (CLI arg nahi) — 50KB+ prompts bhi handle hote hain.

Detail English: **[Architecture_phasewise.md → Bug Fixes & Hardening](Architecture_phasewise.md)**.

---

## Phase 1 — Correlation + Output Persistence  ✅ Ho gaya

**Goal:** Har run ko ek `run_id` do; har stage ka output disk pe save karo taaki crash pe kuch na jaaye.

**Files:**
```
platform/qacopilot/core/run_state.py
platform/qacopilot/commands/run.py
```

**Kya hota hai:**

- `create_run(ticket_id, llm, options)` → `outputs/runs/<run_id>/run_meta.json` likhta hai, `run_id` return karta hai
- `save_artifact(run_id, stage, data)` → `outputs/runs/<run_id>/<stage>.json` mein save karta hai
- `load_artifact(run_id, stage)` → artifact padhta hai; agar nahi mila toh `None` return karta hai — yeh idempotency ka hook hai
- `fail_run(run_id, stage, error)` / `complete_run(run_id)` → `run_meta.json` update karta hai
- `python main.py run PG-2157` — poora pipeline CLI hai; orchestrator nahi mila toh direct mode mein chalta hai

**Run directory kaisi dikhti hai:**
```
outputs/runs/<run_id>/
├── run_meta.json     # status, started_at, completed_at, stage map
├── jira.json
├── diff.json
├── qa_plan.json
└── memory.json
```

---

## Phase 2 — FastAPI Orchestrator + SQLite State  ✅ Ho gaya

**Goal:** Blocking CLI hatao; async REST API laao; SQLite mein saare runs track karo.

**Files:**
```
platform/qacopilot/orchestrator/
├── app.py        # FastAPI app + lifespan + saare endpoints
├── state.py      # SQLite CRUD (workflow_runs, workflow_events, dlq_events)
├── publisher.py  # Kafka producer — workflow.requested publish karta hai
└── runner.py     # PipelineRunner — Kafka nahi ho toh direct fallback thread
platform/qacopilot/commands/serve.py   # python main.py serve
```

**SQLite tables:**
```sql
-- Har run ki entry
CREATE TABLE workflow_runs (
    run_id        TEXT PRIMARY KEY,
    jira_id       TEXT NOT NULL,
    service       TEXT,
    status        TEXT DEFAULT 'queued',   -- queued | running | completed | failed
    current_stage TEXT,
    started_at    TEXT,
    updated_at    TEXT,
    error         TEXT,
    config        TEXT   -- JSON: llm, full, skip_memory, max_repair_attempts, compile_gate_enabled, …
);

-- Har stage ka event log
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

**`POST /workflow` mein kya hota hai:**
1. `create_run()` — file layer pe run banao
2. `db.create_run()` — SQLite mein entry karo
3. Kafka enabled hai → `WorkflowPublisher` se event publish karo → mode: `kafka`
4. Kafka band hai → `PipelineRunner.run_in_thread()` → mode: `direct`

**Start kaise karo:**
```bash
python main.py serve                  # default: 127.0.0.1:8000
python main.py serve --port 9000      # alag port chahiye toh
python main.py serve --reload         # dev mode mein auto-reload
```

---

## Phase 3 — Kafka Workers  ✅ Ho gaya

**Goal:** Har agent ko independent Kafka consumer/producer mein convert karo — stages async chalein aur alag-alag retry ho sakein.

**Files:**
```
platform/qacopilot/workers/
├── base_worker.py      # retry loop, DLQ routing, idempotency — sab yahan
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

**Topic chain — kaun kisse kaun ko deta hai:**

| Topic | Produce karta hai | Consume karta hai | Stage artifact |
|---|---|---|---|
| `qacopilot.workflow.requested` | Orchestrator | JiraWorker | — |
| `qacopilot.jira.fetched` | JiraWorker | RepoWorker | `jira.json` |
| `qacopilot.repo.ready` | RepoWorker | DiffWorker | — |
| `qacopilot.diff.done` | DiffWorker | QAWorker | `diff.json` |
| `qacopilot.qa.plan.done` | QAWorker | ScaffoldWorker | `qa_plan.json` |
| `qacopilot.scaffold.done` | ScaffoldWorker | MemoryWorker | `scaffold.json` |
| `qacopilot.memory.updated` | MemoryWorker | — | `memory.json` |
| `qacopilot.dlq` | Koi bhi worker (failure pe) | DLQConsumer | `dlq_events` table |

**Partition key = `run_id`** — isse ek workflow ke events order mein aate hain. Abhi 1 partition per topic kaafi hai.

**Event schema (`events/schema.py`) — yeh har message ka structure hai:**
```python
@dataclass
class QACopilotEvent:
    event_type: str        # jaise "workflow.requested"
    jira_id: str           # jaise "PG-4737"
    run_id: str            # uuid4 — poore run ka correlation ID
    event_id: str          # uuid4 — is specific event ka ID
    timestamp: str         # UTC ISO-8601
    service: str           # jaise "upi-psp-processor"
    stage: str             # pipeline stage ka naam
    status: str            # ok | failed | skipped
    payload: Dict          # stage ka output data
    metadata: Dict         # llm, full, skip_memory, base, max_repair_attempts, compile_gate_enabled, …
    error: Optional[str]   # failure message agar kuch gaya
    retry_count: int       # TransientError pe badhta jaata hai
```

**BaseWorker kya karta hai — step by step:**

```
Har Kafka message ke liye:
  1. Deserialize karo → QACopilotEvent bano
  2. Idempotency check: load_artifact(run_id, stage_name)
       → agar already exist karta hai: success event re-emit karo, commit karo, skip
  3. Retry guard: agar retry_count >= max_retries → DLQ mein daalo, commit karo, skip
  4. db.add_event(run_id, "stage.started", ...)
  5. result = self.process(event)   ← har subclass apna logic yahan likhta hai
  6. save_artifact(run_id, stage_name, result)
  7. db.add_event(run_id, "stage.completed", ...)
  8. next event emit karo → topic_out pe
  9. offset commit karo

  TransientError aaye toh:
     retry_count += 1
     sleep karo backoff[retry_count - 1]   (10s → 30s → 60s)
     topic_in pe wapas publish karo — same consumer group dobara padh lega

  Koi aur Exception aaye toh:
     qacopilot.dlq pe bhejo
     fail_run(run_id, stage, error)
     db.update_run(status="failed")
```

**Workers start kaise karo:**
```bash
# Pehle Kafka chalao:
docker run -p 9092:9092 apache/kafka:3.7.0

python main.py workers start              # saare 6 workers threads mein shuru
python main.py workers start --worker jira   # sirf ek worker
                # topics + enabled status dekho
```

---

## Phase 4 — DLQ Consumer + UI  ✅ Ho gaya

**Goal:** Failed events ko browser se dekho; bina manual Kafka commands ke requeue karo; browser mein live status dekho.

**Files:**
```
platform/qacopilot/orchestrator/dlq_consumer.py   # NAYA banaya
platform/qacopilot/static/index.html               # NAYA banaya — Alpine.js UI
platform/qacopilot/orchestrator/state.py           # dlq_events table add kiya
platform/qacopilot/orchestrator/app.py             # /dlq + /ui routes add kiye
```

### DLQ Consumer (`orchestrator/dlq_consumer.py`)

FastAPI lifespan mein automatically start hota hai jab Kafka enabled ho — **koi extra command nahi chahiye**.

**Kya karta hai:**
1. `qacopilot.dlq` topic subscribe karta hai
2. Har dead event ke liye: `QACopilotEvent` deserialize karta hai, SQLite `dlq_events` table mein likhta hai
3. Offset commit karta hai persist karne ke baad

**Requeue logic (`requeue_event(dlq_id)`):**
- `dlq_events` se event JSON load karta hai
- `retry_count = 0`, `status = "ok"`, `error = None` reset karta hai
- Stage dekh ke sahi topic pe wapas bhejta hai:

| Kaun sa stage fail hua | Kahan wapas bhejo |
|---|---|
| `jira` | `qacopilot.workflow.requested` |
| `repo` | `qacopilot.jira.fetched` |
| `diff` | `qacopilot.repo.ready` |
| `qa_plan` | `qacopilot.diff.done` |
| `scaffold` | `qacopilot.qa.plan.done` |
| `memory` | `qacopilot.scaffold.done` |

- Target topic pe publish karta hai, `dlq_events.status = "requeued"` mark karta hai

### SQLite `dlq_events` table

```sql
CREATE TABLE dlq_events (
    dlq_id      TEXT PRIMARY KEY,
    event_id    TEXT,
    run_id      TEXT NOT NULL,
    jira_id     TEXT,
    stage       TEXT,               -- kaun se stage pe mara
    error       TEXT,               -- kya error aaya
    status      TEXT DEFAULT 'dead',  -- dead | requeued
    received_at TEXT,
    event_json  TEXT                -- requeue ke liye poora event JSON rakha hai
);
```

### Naye API endpoints

```
GET  /dlq                    → dead events ki list (limit=50)
POST /dlq/{dlq_id}/requeue   → sahi input topic pe wapas bhejo
GET  /ui                     → Alpine.js dashboard ka HTML
```

### Alpine.js UI (`static/index.html`)

`http://127.0.0.1:8000/ui` pe milti hai. Ek hi HTML file hai — koi build step nahi. Alpine.js + Tailwind CDN se aata hai. **Look:** **gradient** background (sky / amber / cyan), **white** cards — light theme, dark text.

**Kya kya features hain:**
- **New Run form** — ticket, service, LLM, `--full`, `--skip-memory`, scaffold **max repair**, **no-compile-gate** — seedha browser se run trigger karo
- **Runs list** — live status dot (running ho toh blue pulse); **failed** run pe list mein **chhota error preview**; **poora error** row hover (`title`) ya detail mein; click karo toh detail khulti hai
- **Run detail panel** — stage events ki timeline, pipeline progress bar (jira→repo→diff→qa_plan→scaffold→memory), error message, retry button
- **3-second polling** — active run ke liye automatically — completed ya failed ho jaaye toh ruk jaata hai
- **DLQ tab** — dead events dikhta hai stage/error ke saath; requeue button pe click karo aur wapas chala do; tab pe count bhi dikhta hai
- **Background refresh** — runs list har 5 second mein, DLQ count har 15 second mein

---

## Poora Stack Kaise Chalao

```bash
# 1. Pehle Kafka start karo (ek baar — chalta rehne do)
docker run -p 9092:9092 apache/kafka:3.7.0

# 2. Workers start karo (terminal 1)
cd QACopilot
python main.py workers start

# 3. Orchestrator start karo (terminal 2) — DLQ consumer bhi saath shuru hoga
python main.py serve

# 4. Run trigger karo — teen tarike hain
python main.py run PG-2157 --llm claude --full --max-repair-attempts 2   # CLI
curl -X POST http://127.0.0.1:8000/workflow \
  -H 'Content-Type: application/json' \
  -d '{"jira_id":"PG-2157","llm":"claude","full":true,"max_repair_attempts":2,"compile_gate_enabled":true}'
open http://127.0.0.1:8000/ui                    # Browser — New Run pe wahi do fields
```

**Kafka ke bina (direct mode — Phase 2 fallback):**
```bash
# configs/kafka.yaml mein enabled: false kar do
python main.py serve
python main.py run PG-2157   # orchestrator in-process chalata hai
```

---

## Reliability Fixes (2026-05-03)

Live run `f913a9f2` (PG-4027) mein do bugs mili — scaffold stage skip ho raha tha kyunki QA plan output bilkul khaali tha.

### Fix 1 — Khaali LLM Response Guard (`agents/context_test_agent.py`)

**Kya hua tha:** Gemini (ya doosra bhi koi provider) kabhi kabhi `resp.text = None` return karta hai — safety filter block ho jaaye ya API ka response null aaye. Code ne `None → ""` convert kar diya aur 2-line file likh di (sirf heading). Scaffold parser ko koi test case nahi mila toh skip kar diya.

**Fix kya kiya:**
```python
# llm.complete() ke baad:
if not resp.text or len(resp.text.strip()) < 200:
    raise RuntimeError(
        f"LLM ne empty/near-empty response diya {issue.key} ke liye "
        f"(provider={resp.provider}, len={len(resp.text.strip())}). "
        "Safety filter block, null response, ya API error ho sakta hai."
    )
```

**QAWorker ab `ctx_agent.analyze()` ko `try/except → TransientError` mein wrap karta hai** — matlab BaseWorker retry karega (10s → 30s → 60s) phir DLQ mein jaayega. Pehle khaali file silently likh di jaati thi — woh nahi hoga ab.

### Fix 2 — Full Diff QA Agent tak nahi pahunch raha tha (`diff_worker.py` + `qa_worker.py`)

**Kya hua tha:** `DiffWorker` `full_diff` apni LLM summary ke liye use karta tha, lekin Kafka payload mein nahi dalta tha (Kafka message zyada bada ho jaata). `QAWorker` hamesha `full_diff=""` `ContextTestAgent` ko bhejta tha — prompt ka "Full Diff" section hamesha khaali rehta tha.

**Fix — DiffWorker diff ko disk pe likhta hai:**
```python
# outputs/diffs/full_diff_{ticket}_{ts}.txt
diff_file = OUTPUTS_DIR / "diffs" / f"full_diff_{event.jira_id}_{ts}.txt"
diff_file.write_text(diff_data["full_diff"], encoding="utf-8")
# Kafka payload mein content nahi, sirf path jaata hai
return { ..., "full_diff_path": str(diff_file), ... }
```

**Fix — QAWorker agent se pehle file padhta hai:**
```python
full_diff_path = diff_payload.get("full_diff_path", "")
if full_diff_path and Path(full_diff_path).exists():
    full_diff = Path(full_diff_path).read_text(encoding="utf-8", errors="ignore")
# File nahi mili toh gracefully "" pe fall back (purane payloads, skipped repo)
```

**Result:** `ContextTestAgent` ko ab actual diff content milta hai (`full_diff[:8000]` prompt mein). "Full Diff (truncated)" section ab khaali nahi rahega.

### Kaunsi Files Badi

| File | Kya Badla |
|---|---|
| `agents/context_test_agent.py` | Khaali response guard — `len(text) < 200` ho toh `RuntimeError` raise karo |
| `workers/qa_worker.py` | `full_diff` disk se padhta hai; agent calls ko `TransientError` mein wrap karta hai |
| `workers/diff_worker.py` | `full_diff` ko `outputs/diffs/full_diff_{ticket}_{ts}.txt` mein likhta hai; `full_diff_path` payload mein daalta hai |

### Naya Output File

```
outputs/diffs/
└── full_diff_{ticket}_{timestamp}.txt    ← raw git diff (DiffWorker likhta hai)
```

`diff` stage artifact / Kafka payload mein `full_diff_path` se reference hota hai. `QAWorker` is path se `ContextTestAgent` se pehle padh leta hai.

---

## Phase 5 — JenkinMCP Deployment Integration  ✅ Ho gaya

_2026-05-06 — Scaffold ke baad auto-deploy aur TestNG suite execution._

**Goal:** QA engineer ko manually Jenkins job trigger karna na pade. Scaffold PR push hone ke baad JenkinMCP `PipelineManager` se service deploy aur suite run automatically ho jaaye.

**Files:**
```
platform/qacopilot/integrations/jenkinsmcp/client.py  # JenkinsMCPClient
platform/qacopilot/parsers/deployment_parser.py        # NLP parser (regex only)
platform/qacopilot/agents/jenkins_agent.py             # orchestration + polling loop
platform/qacopilot/workers/jenkins_worker.py           # JenkinsWorker + ManualDeploymentWorker
platform/qacopilot/commands/deploy.py                  # python main.py deploy …
configs/jenkins.yaml                                   # NAYA — config file
```

**Key design decisions:**

| Decision | Reason |
|---|---|
| JenkinMCP credentials uski apni `.env` se padhte hain | Duplicate nahi karna — `dotenv_values()` se read, `os.environ` mutate nahi |
| `JenkinsWorker` `scaffold.done` consume karta hai | ScaffoldWorker modify nahi karna pada — alag consumer group se independent read |
| `DeploymentParser` mein LLM nahi | Regex kaafi hai; fast aur free |
| `PipelineManager.start()` non-blocking | Turant `pipeline_run_id` milta hai; polling loop baad mein status check karta hai |
| Module loading `_jmcp_<name>` keys se | JenkinMCP ke `config.py`, `pipeline.py` etc. QACopilot ke same-naam modules se clash nahi karte |

**Worker flow:**
```
scaffold.done → JenkinsWorker
  → JenkinsMCPClient.deploy_and_test(service, env, svc_branch, auto_branch, suite_xml)
  → publish deployment.started
  → poll loop har 30s
  → phase == "TESTING" pe publish suite.execution.started
  → terminal: COMPLETED / ERROR / ABORTED
  → publish deployment.completed (ya deployment.failed)
  → save_artifact(run_id, "deployment", result_dict)
```

**Naye Kafka topics (7):**

| Topic | Kya hota hai |
|---|---|
| `qacopilot.deployment.requested` | CLI / UI se manual deploy trigger |
| `qacopilot.deployment.started` | JenkinMCP pipeline shuru hua |
| `qacopilot.deployment.completed` | Service deploy + suite done |
| `qacopilot.deployment.failed` | Error ya timeout |
| `qacopilot.suite.execution.started` | Jenkins TESTING phase pe switch hua |
| `qacopilot.suite.execution.completed` | Suite successfully finish |
| `qacopilot.suite.execution.failed` | Suite fail ya timeout |

**CLI:**
```bash
python main.py deploy PG-2157              # ticket artifacts se auto-resolve
python main.py deploy PG-2157 --env qa8   # environment override
python main.py deploy "deploy merchant-status on qa12 using branch feature/PG-2157-fix"
python main.py deploy status PG-2157      # deployment.json artifact dekho
```

Detail ke liye: **[docs/pilotJenkins.md](pilotJenkins.md)**

---

## Phase 13 — PR-First Change Analysis Strategy  ✅ Ho gaya (2026-05-15)

_Ab DiffWorker pehle Bitbucket/GitHub PR ka data dekhta hai — agar PR mein enough info hai toh git diff skip ho jaata hai._

### Decision layer (`core/pr_sufficiency.py`)

Score 0 se 1 tak. LLM nahi — rule-based, fast (< 1ms), deterministic.

| Score | Decision | Matlab |
|-------|----------|--------|
| ≥ 0.65 | `pr_analysis` | Sirf PR data; git diff bilkul skip |
| ≥ 0.40 | `hybrid` | PR data + git diff dono merge |
| < 0.40 | `git_diff` | Purana git path (kuch nahi badla) |

**Kaise milte hain points:**
- PR fetch hua → +0.15
- Files changed list present → +0.25
- Full diff available → +0.25
- PR merged hai → +0.10, open hai → +0.05
- PR description ≥ 100 chars → +0.08
- Reviewer comments hain → +0.05
- Commit messages meaningful → +0.04
- 1–30 files changed (focused PR) → +0.03

**Penalties:** DECLINED state → score=0; config-only files → −0.15; mega PR (>50 files) → −0.10.

**Operator tuning:** `configs/integrations.yaml` mein `pr_first:` section — `pr_analysis_threshold` aur `hybrid_threshold` change karo. Real run data `outputs/metrics.csv` mein dekho.

---

### Naye files

| File | Kya karta hai |
|------|--------------|
| `core/pr_reader.py` | PR URL parse karta hai (Server/Cloud/GitHub), data fetch karta hai |
| `core/pr_sufficiency.py` | Confidence scorer — `score_or_fallback()` |
| `core/change_context.py` | Unified data model — `ChangeContext` + 4 factories |
| `utils/metrics_writer.py` | `outputs/metrics.csv` mein ek row per diff decision |

---

### PR URL teen-tier lookup

1. Jira dev-status API
2. Comments se regex extract
3. **NAYA**: Branch name deke Bitbucket API se PR dhundho — multiple workspaces try karta hai (`paytmteam`, `ppslteam` etc.)

Dono `jira_worker.py` (Kafka) aur `JiraAgent.fetch()` (CLI) mein wired hai.

---

### PromptBuilder mein naya section

`_change_context_section()` — sirf tab render hota hai jab `source` `pr_analysis` ya `hybrid` ho. Dikhata hai: PR title, description, reviewer comments, unresolved warning. `_diff_section()` ko touch nahi kiya.

---

### Pipeline flow

```
DiffWorker → ChangeContext → QAWorker → ContextTestAgent → PromptBuilder
```
Poori chain mein PR fields flow karte hain. `runner.py` aur `diff_worker.py` dono same logic follow karte hain.

---

## Phase G — Hybrid Merging + Tuning  ✅ Ho gaya (2026-05-15)

### `_merge_contexts()` function extract kiya

`from_hybrid()` ke andar inline tha — ab alag named function hai. Improved merging:

| Kya | Kaise |
|-----|-------|
| `changed_files` | PR pehle, git ke extra files baad mein (duplicates nahi) |
| `full_diff` | `[PR DIFF]` + `[GIT DIFF]` — dono hon toh dono, warna jo bhi available |
| `diff_stat` | Dono different hon toh dono dikhao, same hon toh ek |
| `commit_log` | PR messages prefer, git fallback |

### Operator thresholds

```yaml
# configs/integrations.yaml
pr_first:
  pr_analysis_threshold: 0.65
  hybrid_threshold: 0.40
```

Sanity check hai — agar galat values diye toh defaults pe fall back. `load_thresholds()` runtime pe padhta hai.

### Phase F — UI Observability  ✅ Ho gaya

1. Diff stage card mein `source`, `confidence`, `pr_title`, `fallback_reason` dikhta hai
2. Run timeline mein **Change Source badge** + **Confidence bar** add hua

---

## Phase 10 — Branch Extraction, Scaffold Deadlock, Forbidden Token & Worker Crash-Restart  ✅ Ho gaya (2026-05-15)

**Kya problem thi:** Chaar alag silent failures — branch nahi milna, worker jam jaana, forbidden token check bypass hona, aur worker permanent death.

### Fix 1 — Branch Jira comments se dhundna (`core/jira_client.py`)

Paytm Codion bot `{{feat/PG-5423}}` format use karta hai — yeh pattern support nahi tha. Ab double-brace, hyphen separator, `branch name is X`, aur `tests/`, `fix/` prefixes bhi support hain. `.md`, `.java`, `.yaml` extensions wale candidates reject hote hain (false positive prevention).

### Fix 2 — Scaffold nested filelock deadlock (`core/pgp_git_client.py`)

`scaffold_helpers.py` lock pakad ke `setup_branch_for_ticket()` call karta tha jo dobara lock maangta tha — Linux pe yeh deadlock hai. Worker 20 min tak stuck rehta tha phir silently mar jaata tha. **Fix:** `_setup_branch_for_ticket_unlocked()` extract kiya — jo already lock pakde ho, woh unlocked version call karo.

### Fix 3 — Forbidden token `apply_if_also_present` ignore hota tha

Conditional forbidden tokens (sirf tab ban jab dono tokens ek hi file mein hon) treat ho rahe the jaise unconditional. Result: valid `body.resultInfo.resultStatus` ban ho gaya → sab tests stub mein fall back → koi commit nahi → koi PR nahi → deployment skip — aur koi error nahi dikhta tha. **Fix:** `service_skill.py` mein `forbidden_token_entries()` add ki jo full entry dicts return kare.

### Fix 4 — Worker crash-restart loop (`workers/base_worker.py`)

Pehle koi bhi unhandled exception aane se worker thread mar jaata tha — permanent death, manual restart chahiye tha. **Fix:** Outer `while True` restart loop add kiya. Crash pe: consumer close karo, `backoff` seconds wait karo (5s se start, doubles, max 120s), fresh consumer banao, dobara subscribe karo.

---

## Phase 12 — Deep Reliability Audit  ✅ Ho gaya (2026-05-15)

**Kya kiya:** Poore platform ka systematic audit — 9 bugs fix kiye.

| Fix | Kya tha | Kya kiya |
|-----|---------|----------|
| 1 | Crash-restart pe `auto.offset.reset: "latest"` — messages lost | `"earliest"` kiya |
| 2 | `time.sleep(delay)` se consumer thread block → Kafka eviction | Tick-poll loop: `consumer.poll(0)` beech beech mein |
| 3 | DiffWorker ka koi `max.poll.interval.ms` override nahi tha | `kafka.yaml` mein 10-min override add kiya |
| 4 | File-layer `"running"` likhta tha, SQLite `"queued"` — UI disagree karta tha | File-layer bhi `"queued"` likhne laga |
| 5 | `_write_json()` non-atomic — crash pe partial file | Atomic write: temp file + `replace()` (POSIX `rename()`) |
| 6 | `_fired_runs` memory leak ContextBarrierWorker mein | `discard()` ko `_emit()` ke start pe move kiya |
| 7 | Batch abort pe orphaned `outputs/runs/<run_id>/` directories | `delete_run_directory()` add kiya har aborted run ke liye |
| 8 | Feature branch na mile toh `base_branch` checkout silently — empty diff generate hota tha | Ab `skipped: True` return karta hai clearly |
| 9 | Stuck "running" runs ko delete nahi kar sakte the | `DELETE /workflow/{run_id}?force=true` add kiya |

---

## Phase 14 — Enterprise Hardening Fix Groups C–K  ✅ Ho gaya (2026-05-16)

**Kya kiya:** 11 files mein 9 fix groups — production-grade hardening.

| Group | Kya fix kiya |
|-------|-------------|
| **C** | Jenkins `TimeoutError` → `skipped: True` tha, ab `failed` mark hota hai. TimeoutError kabhi retriable nahi — parallel Jenkins pipelines state corrupt karti hain |
| **E** | PRReader: retry loop add ki; state case-insensitive comparison; Bitbucket Cloud resolved status unknown flag |
| **F** | Observability: diff truncation log, missing cookbook WARNING level, top-5 example mining debug log |
| **G** | Batch: stale runs bhi `workflow_runs` mein fail hote hain; DLQ dedup key `event_id` pe; DLQ context barrier unblock karta hai |
| **H** | Worktree TOCTOU race fix; `typer.echo()` daemon thread mein hata ke `logger.warning()` kiya |
| **I** | DiffWorker LLM 120s timeout; memory filelock 300s; `complete_run()` unconditionally call hoti hai |
| **J** | `from_json()` required field validation; DLQ requeue `retry_count` increment (reset se infinite loop hota tha) |
| **K** | Scaffold PR idempotency: open PR pehle dhundo, agar hai toh git operations skip; `find_open_pr_for_branch()` add kiya |

---

## Phase 15 — Token Efficiency + UI Visibility  ✅ Ho gaya (2026-05-17)

**Kya kiya:** 8 layered LLM token optimizations + 2 infra fixes.

| Optimization | Kya hai |
|-------------|---------|
| **P-OPT-1** | Class-level batch generation — ek class ke saare methods ek LLM call mein. Biggest saving. |
| **P-OPT-2** | Repair loop mein `ImplPromptPrefix` ek baar banao, saari iterations share karein |
| **P-OPT-3** | Targeted repair — sirf failing methods strip karo, passing methods touch mat karo |
| **P-OPT-5** | LLM call se pehle spec mein forbidden tokens check karo (warning, blocking nahi) |
| **P-OPT-6** | Compile error context scope karo — sirf woh lines jo us method se related hain |
| **P-OPT-7** | Token budget warnings — 50k input → warning, 150k → error (generation block nahi hoti) |
| **P-OPT-8** | `ImplPromptPrefix` in-process cache — TTL 300s, max 20 entries, repair pe bypass |

**Direct-mode UI visibility:** `_run_direct()` SQLite mein create nahi karta tha → UI pe invisible. Ab `_db_sync()` helper se har stage transition mirror hota hai.

**Vite IPv4 fix:** `localhost` → `127.0.0.1` in proxy targets. macOS pe Node.js `localhost` ko IPv6 (`::1`) resolve karta hai; FastAPI IPv4 pe hai → `ECONNREFUSED` → "Offline" badge. `/batch` proxy route bhi add kiya.

---

## RAG Platform — Phases 2–5 (Retrieval-Augmented Generation)  ✅ Ho gaya (2026-05-18)

**Kya kiya:** Full retrieval-first platform — hallucination kam, compile success zyada.

### RAG Phase 2 — Retrieval-Grounded Context

`RetrievalContextAssembler` parallel mein (5 threads) cookbook, java_api, examples retrieve karta hai. Budget cap: cookbook 2000 tok, java_api 1500 tok, examples 1500 tok. File-based fallback sirf wahan hota hai jahan retrieval khaali rahe. `build_retrieval_grounded_prompt()` retrieval context use karta hai pehle.

### RAG Phase 3 — Coverage Graph

ES-backed knowledge graph testable scenarios ka. `CoverageGraphManager`: `populate_from_flows()` (flows.md se LLM nikaal ke scenarios index karta hai), `get_coverage_gaps()` (abhi tak test nahi hua kya), `mark_scenario_covered_async()` (compile success ke baad).

Duplicate detection bhi: agar same scenario dusre ticket ne already cover kiya, warning milti hai.

### RAG Phase 4 — Self-Improving Retrieval

Har successful generate ke baad learnings index hoti hain: forbidden candidates, cookbook patches, overlay additions — async, non-blocking. Non-canonical chunks `compile_success_weight=0.30` se indexed hote hain (canonical ≥ 0.50).

`get_provider_with_retrieval_signal()`: jab chunk_count ≥ 4 aur avg_weight > 0.65, model tier downgrade karo (heavy→medium, medium→light). Never upgrade — inference cost save karo jab retrieval strong ho.

### RAG Phase 5 — Prefetch Cache + 4-Level Compile Repair

**Prefetch cache** (`retrieval/prefetch_cache.py`): TTL 600s, max 100 entries. `RetrievalEnrichmentWorker` `diff.done` pe subscribe karta hai, 2s timeout mein retrieval karta hai, cache mein store karta hai. ScaffoldWorker/QAWorker automatically cache hit karte hain.

**4-Level compile repair** (`scaffold_agent.py`):

| Level | Kya karta hai |
|-------|--------------|
| L1-2 | LLM targeted repair (unchanged) — failing methods ko dobara generate karo |
| L3 | `_attempt_import_injection()` — unknown class symbols dhundho, ES se FQN lo, imports inject karo. Koi LLM nahi |
| L4 | `_attempt_stub_fallback()` — failing methods ko `throw new UnsupportedOperationException()` stubs se replace karo. Hamesha compile hota hai |

**Note:** `ScaffoldWorker` mein cap `min(..., 2)` → `min(..., 4)` update karna zaroori hai L3/L4 activate karne ke liye.

---

## RAG Layer — Infrastructure Setup (Install kiya: 2026-05-19)

> Full runbook: [`docs/ElasticsearchSetup.md`](ElasticsearchSetup.md)

### Kya install kiya

| Component | Version | Kaise |
|-----------|---------|-------|
| Elasticsearch | 7.17.4 | `brew install elastic/tap/elasticsearch-full` |
| elasticsearch-py | 8.19.3 | `.venv/bin/pip install "elasticsearch>=7,<9"` |
| sentence-transformers | 5.5.0 | `.venv/bin/pip install sentence-transformers` |
| all-MiniLM-L6-v2 model | — | HuggingFace se download (ab locally cached hai) |

### Workarounds jo lagane pade

| Problem | Fix |
|---------|-----|
| ES ka bundled JDK ARM pe missing tha | OpenJDK 11 ko `libexec/jdk.app/Contents/Home/` pe symlink kiya |
| ML plugin ARM pe crash karta tha | `xpack.ml.enabled: false` config me add kiya |
| Zscaler SSL se HuggingFace block hota tha | Zscaler chain certs certifi bundle me add kiye; `HF_HUB_OFFLINE=1` set kiya |

### Start command

```bash
ES_JAVA_OPTS="-Xms512m -Xmx512m" /opt/homebrew/bin/elasticsearch -d -p /tmp/es.pid
```

---

## Jo Jaanbujhkar Nahi Banaya

| Kya skip kiya | Kyun |
|---|---|
| Multiple Kafka brokers / Zookeeper | Single broker + KRaft locally kaafi hai, cluster ki zaroorat nahi |
| Avro / Protobuf schemas | JSON padhne mein aasaan hai, is scale pe kaafi hai |
| Redis for state | SQLite saikdon concurrent runs handle karta hai bina network dependency ke |
| asyncio workers mein | LLM calls slow network I/O hain; threading simple aur kaafi hai |
| Docker per worker | Single machine hai — saare workers ek process mein threads hain |
| Event sourcing / CQRS | 6 sequential steps hain — yeh koi distributed transaction problem nahi hai |
| React/Vue | Alpine.js ek HTML file mein — bas itna hi chahiye tha |
| Saga pattern | Pipeline linear hai — compensating actions ki koi zaroorat nahi |
