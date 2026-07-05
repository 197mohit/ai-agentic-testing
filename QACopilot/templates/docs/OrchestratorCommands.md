# QACopilot — Command Reference (Execution Sequence)

All commands run from the `QACopilot/` directory with the venv active.

```bash
cd /path/to/QACopilot
source .venv/bin/activate
```

> Full Docker + Kafka setup guide: [DockerKafkaRunbook.md](DockerKafkaRunbook.md)

---

## Step 0a — Docker + Kafka Setup (one-time, Phase 3)

Pehli baar karna hoga. Ek baar ho gaya to Step 0b se directly start karo.

### Install (one-time)
```bash
brew install colima docker
```

### Corporate Network CA Fix (one-time, Paytm/corporate network pe mandatory)
```bash
# macOS system CA certs export karo
security export -t certs -f pemseq -k /Library/Keychains/System.keychain 2>/dev/null > /tmp/system-cas.pem

# Colima VM mein install karo
colima ssh -- sudo sh -c 'mkdir -p /usr/local/share/ca-certificates'
cat /tmp/system-cas.pem | colima ssh -- sudo tee /usr/local/share/ca-certificates/corporate.crt > /dev/null
colima ssh -- sudo update-ca-certificates

# Docker daemon restart karo
colima ssh -- sudo systemctl restart docker && sleep 3
```

### Kafka Image Pull (one-time)
```bash
docker pull apache/kafka:3.7.0
```

### configs/kafka.yaml mein enable karo (one-time)
```yaml
enabled: true
```

---

## Step 0b — Roz Start Karo (har session mein)

**4 terminals** mein chalana hai — is sequence mein.

### Terminal 0 — Colima + Kafka start karo
```bash
colima start                          # Docker runtime
docker start qacopilot-kafka          # Kafka broker

# Pehli baar container banana ho to:
# docker run -d --name qacopilot-kafka -p 9092:9092 apache/kafka:3.7.0

# Verify
docker ps | grep kafka
sleep 8 && docker logs qacopilot-kafka 2>&1 | grep "Kafka Server started"
```

### Terminal 1 — Workers start karo
```bash
cd /path/to/QACopilot && source .venv/bin/activate
python main.py workers start
```

Expected:
```
Kafka: localhost:9092
Starting 7 worker(s): jira, repo, diff, qa, scaffold, memory, deployment
  ✓ jira-worker started
  ✓ repo-worker started
  ✓ diff-worker started
  ✓ qa-worker started
  ✓ scaffold-worker started
  ✓ memory-worker started
  ✓ deployment-worker started
All workers running. Press Ctrl+C to stop.
```

> **Pipeline order (Phase 7+):** Workers start in the order above, but the logical pipeline flow is
> `scaffold → jenkins-worker (deployment) → memory-worker`. Memory gates on deployment terminal events
> (`deployment_completed` **or** `deployment_failed`), not on `scaffold.done`.
> If deployment is skipped (no pr_url, scaffold skipped, or no env set), `jenkins-worker` still
> emits a `deployment_completed` gate signal so `memory-worker` always fires exactly once.
> Skipped stages write `{"skipped": true, "reason": "..."}` to their artifact JSON and show `⊘` in the UI.

### Terminal 2 — Orchestrator start karo

```bash
python main.py serve
```

Expected output:
```
QACopilot Orchestrator starting on http://127.0.0.1:8000
API docs:  http://127.0.0.1:8000/docs
DB:        outputs/qacopilot.db
INFO: Application startup complete.
```

| Option | Default | Description |
|--------|---------|-------------|
| `--host` | `127.0.0.1` | Bind host |
| `--port` | `8000` | Bind port |
| `--reload` | off | Auto-restart on code changes (dev mode) |

```bash
python main.py serve --port 9000        # custom port
python main.py serve --host 0.0.0.0     # expose on local network
python main.py serve --reload           # dev mode
```

Server verify karo (Terminal 2 se):
```bash
curl http://127.0.0.1:8000/health
# → {"status":"ok","version":"2.0.0"}
```

- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **DB file:** `outputs/qacopilot.db` (auto-created on first start)
- **Run artifacts:** `outputs/runs/<run_id>/`

---

## Step 1 — Jira: Tickets Dhundo

QA karne se pehle dekho kaunse tickets Ready For QA hain.

```bash
# "Ready For QA" status wale tickets
python main.py jira ready-for-qa

# Sabhi open tickets
python main.py jira scan

# Specific ticket ka full detail
python main.py jira analyze PG-4737
```

| Command | Options |
|---------|---------|
| `jira ready-for-qa` | `--project PG` (default), `--max 20` |
| `jira scan` | `--project PG`, `--max 20` |
| `jira analyze <ticket>` | `--llm claude\|openai\|gemini\|ollama` |

Sample output:
```
Found 20 ticket(s):

  PG-4737: Enable PPI on UPI at UPI PSP Processor
    Components: UPI PSP Processor
    Branch:     feature/PG-4737-enable-ppi
    Assignee:   Chakshu Singhal
```

---

## Step 2 — Repo: Clone aur Checkout karo

Service repo aur feature branch apni machine pe laao.

```bash
# configs/services.yaml mein entry ho to
python main.py repo clone merchant-status

# Direct URL se clone
python main.py repo clone git@bitbucket.paytm.com:pg/merchant-status.git merchant-status

# Feature branch checkout karo
python main.py repo checkout merchant-status feature/PG-2157-fix

# Latest changes pull karo (already cloned ho to)
python main.py repo pull merchant-status

# Fetch + fast-forward pull
python main.py repo sync merchant-status
```

> Sab repos `~/pgRepos/<service>` mein jaate hain — QACopilot ke andar kabhi nahi.

> **Note:** Agar repo clone nahi hai aur `run` command chalao, diff stage fail ho jayega:
> ```
> ✗  diff — failed
> Repo for 'upi-psp-processor' not found at ~/pgRepos/upi-psp-processor
> ```
> Pipeline ruki nahi — QA plan phir bhi generate hoga. Diff ke liye pehle clone karo.

---

## Step 3 — Diff: Code Changes Summarize karo

Branch pe kya badla — LLM se summary lo.

```bash
python main.py diff PG-4737
python main.py diff PG-4737 --service upi-psp-processor
python main.py diff PG-4737 --service upi-psp-processor --base master
python main.py diff PG-4737 --llm gemini
```

| Option | Description |
|--------|-------------|
| `--service / -s` | Service name override (default: ticket components se infer hota hai) |
| `--base / -b` | Base branch (default: `master`) |
| `--llm` | LLM provider |

Output (CLI mode): `outputs/diffs/diff_PG-4737_<timestamp>.md`  
Output (Kafka mode): `outputs/diffs/full_diff_PG-4737_<timestamp>.txt` — raw git diff written by DiffWorker; path passed as `full_diff_path` in Kafka payload for QAWorker to load.

---

## Step 4 — QA Plan: Test Cases Generate karo

Structured QA plan — scope, API tests, DB validations, regression areas.

```bash
# Standard QA plan
python main.py qa plan PG-4737

# Deep analysis — repo ka actual code padhega
python main.py qa plan PG-4737 --full

# Service aur LLM override ke saath
python main.py qa plan PG-4737 --service upi-psp-processor --llm claude
```

| Option | Description |
|--------|-------------|
| `--service / -s` | Service name override |
| `--base / -b` | Base branch override |
| `--llm` | LLM provider |
| `--full` | Context-test-agent activate karo (repo checked out hona chahiye) |

Output: `outputs/qa_plans/qa_plan_PG-4737_<timestamp>.md`

> **Kafka mode mein empty response guard:** Agar LLM null/blocked response deta hai (output < 200 chars), QAWorker retry karega (10s → 30s → 60s backoff) phir DLQ mein jaayega. Khaali file silently nahi likhegi. `GET /dlq` mein error detail milega aur doosra LLM try karne ke liye requeue karo.

---

## Step 5 — Scaffold: Java Test Stubs Generate karo

QA plan parse karke Java test classes + TestNG XML generate karo.

```bash
# Dry-run — kuch disk pe nahi likhega, sirf preview
python main.py scaffold PG-4737

# Stub methods disk pe likhna
python main.py scaffold PG-4737 --write

# Full LLM-generated implementations (stubs nahi, actual code)
python main.py scaffold PG-4737 --write --implement --llm claude

# Git branch setup skip karo
python main.py scaffold PG-4737 --write --no-git

# Specific context-test file use karo
python main.py scaffold PG-4737 --write --from outputs/context_test/context_test_PG-4737_....md

# Compile gate band karo (sirf experiments — production PR ke liye mat)
python main.py scaffold PG-4737 --write --implement --llm gemini --no-compile-gate

# Compile fail hone par zyada repair attempts (0–2)
python main.py scaffold PG-4737 --write --implement --llm gemini --max-repair-attempts 2
```

| Option | Description |
|--------|-------------|
| `--write` | Disk pe likhna (default: dry-run) |
| `--implement` / `--no-implement` | LLM se full body vs TODO stubs |
| `--llm` | LLM provider (implement ke liye) |
| `--service / -s` | Context loading ke liye service name |
| `--from` | Specific markdown file use karo |
| `--no-git` | pgp_automation mein git branch setup skip karo |
| `--no-compile-gate` | Post-write `mvn -q test-compile` skip (default: ON with `--write`) |
| `--max-repair-attempts` | `0`–`2` (default `1`) — compile fail pe kitni baar LLM repair chalao |

**Compile gate:** `--write` ke baad `pgp_automation` mein `mvn -q test-compile` chalta hai. Fail + `--implement` ho to repair regeneration ho sakti hai; ab bhi fail ho to **PR raise nahi** hota.

**Metrics:** Har `--write` run `outputs/metrics.csv` mein ek row append karta hai.

---

## Step 5b — Metrics: Scaffold dogfood dekho

```bash
python main.py metrics show
python main.py metrics show -n 50
python main.py metrics show --summary
python main.py metrics path
```

Output file: `QACopilot/outputs/metrics.csv` — compile pass/fail, repair attempts, forbidden-token hits, duration, PR URL.

---

## Step 6 — Coverage: Gap Areas Dhundo

Existing service mein kaunse areas untested hain — suggest karo new test cases.

```bash
python main.py coverage upi-psp-processor
python main.py coverage upi-psp-processor --llm gemini
```

Output: `outputs/coverage/coverage_<service>_<timestamp>.md`

---

## Step 7 — Memory: Service Knowledge Update karo

Ticket complete hone ke baad service memory update karo — future runs mein better context milega.

```bash
# Service memory update karo (latest git changes + existing memory padhega)
python main.py memory update upi-psp-processor
python main.py memory update upi-psp-processor --llm claude

# Current memory dekho
python main.py memory show upi-psp-processor
```

Memory files: `memory/<service>.md`

---

## Step 8 — Allure: Test Reports Analyze karo

Current aur previous Allure report ZIPs compare karo — regressions detect karo.

```bash
# Available report ZIPs list karo
python main.py allure latest

# Available suite names list karo
python main.py allure suites

# Full analysis: do reports compare karo
python main.py allure analyze current.zip previous.zip UPI_Suite

# Lite mode (curl/log analysis skip)
python main.py allure analyze current.zip previous.zip UPI_Suite --lite
```

---

## Workers: Kafka Workers Manage karo (Phase 3)

Kafka enabled hone ke baad workers separately chalaaye jaate hain.

```bash
# Sabhi 6 workers start karo (blocking — Terminal 1 mein chalao)
python main.py workers start

# Sirf ek specific worker start karo
python main.py workers start --worker jira
python main.py workers start --worker diff
python main.py workers start --worker scaffold

# Topic chain + enabled status dekho
python main.py workers list
```

Workers aur unke topics (Phase 7+ linear pipeline):
```
jira        → qacopilot.workflow.requested                              →  qacopilot.jira.fetched
repo        → qacopilot.jira.fetched                                   →  qacopilot.repo.ready
diff        → qacopilot.repo.ready                                     →  qacopilot.diff.done
qa          → qacopilot.diff.done                                      →  qacopilot.qa.plan.done
scaffold    → qacopilot.qa.plan.done                                   →  qacopilot.scaffold.done
deployment  → qacopilot.scaffold.done                                  →  qacopilot.deployment.completed / .failed
memory      → qacopilot.deployment.completed + qacopilot.deployment.failed  →  qacopilot.memory.updated
```

**Pipeline is linear (Phase 7+):** `deployment` finishes first, then `memory` fires on either terminal event.
Agar deploy skip hua (no pr_url, compile fail, timeout), `deployment-worker` ek gate signal `deployment_completed` emit karta hai taaki `memory-worker` hamesha fire kare.

**Phase 8 fix:** Jenkins timeout ab `TransientError` nahi hai — terminal event return karta hai. Retry se nayi parallel Jenkins pipeline start nahi hoti.

Kafka topics verify karo (Docker ke andar):
```bash
docker exec qacopilot-kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 --list
```

---

## Step 8b — Deploy: Jenkins pe service deploy + suite run karo (Phase 5)

Scaffold ke baad automatically trigger hota hai (Kafka mode mein). Manual CLI se bhi chala sakte ho.

```bash
# Ticket ke artifacts se auto-resolve karke deploy karo
python main.py deploy PG-2157

# Environment override
python main.py deploy PG-2157 --env qa8

# Sabhi fields manually specify karo
python main.py deploy PG-2157 \
  --service merchant-status \
  --env qa12 \
  --branch feature/PG-2157-fix \
  --test-branch PG-2157-branch \
  --suite temp/PG-2157.xml

# NLP string se (ticket lookup nahi hoga)
python main.py deploy "deploy merchant-status on qa12 using branch feature/PG-2157-fix"

# Deployment status check karo
python main.py deploy status PG-2157
```

| Option | Description |
|--------|-------------|
| `--service / -s` | Target service name |
| `--env` | Jenkins environment (qa1–qa12, preprod, uat) |
| `--branch` | Service feature branch to deploy |
| `--test-branch` | pgp_automation branch with generated tests |
| `--suite` | TestNG XML file path (e.g. `temp/PG-2157.xml`) |

**JenkinMCP setup:** `JENKINSMCP_ROOT` env var set karo ya `configs/jenkins.yaml` mein path dalo. Credentials JenkinMCP ke apne `.env` mein hone chahiye — detail ke liye **[docs/pilotJenkins.md](pilotJenkins.md)**.

---

## DLQ: Dead Letter Queue Manage karo (Phase 4)

Koi bhi worker permanently fail ho jaaye (3 retries ke baad) toh event `qacopilot.dlq` topic pe jaata hai.
DLQ consumer orchestrator ke saath automatically start hota hai — koi extra command nahi.

### Browser se dekho (sabse aasaan)

```
http://127.0.0.1:8000/ui
```

DLQ tab mein saare dead events dikhte hain — stage, error message, aur requeue button ke saath.

### REST API se manage karo

```bash
# Saare dead events list karo
curl http://127.0.0.1:8000/dlq | python3 -m json.tool

# Limit override (default 50)
curl "http://127.0.0.1:8000/dlq?limit=100" | python3 -m json.tool

# Specific event requeue karo (failed stage pe wapas bhejo)
curl -X POST http://127.0.0.1:8000/dlq/<dlq_id>/requeue
```

### SQLite se directly dekho

```bash
sqlite3 outputs/qacopilot.db

# Saare dead events
SELECT dlq_id, jira_id, stage, error, status, received_at FROM dlq_events;

# Sirf abhi bhi dead wale (requeued nahi hue)
SELECT dlq_id, jira_id, stage, error FROM dlq_events WHERE status = 'dead';

# Specific run ke dead events
SELECT stage, error, status FROM dlq_events WHERE run_id = '<run_id>';

.quit
```

### Requeue kya karta hai

Koi event fail ho jaaye toh `requeue` uss stage ka input topic dhundhta hai aur wahan wapas publish karta hai — `retry_count = 0` ke saath:

| Fail hua stage | Requeue kahan jaata hai |
|---|---|
| `jira` | `qacopilot.workflow.requested` |
| `repo` | `qacopilot.jira.fetched` |
| `diff` | `qacopilot.repo.ready` |
| `qa_plan` | `qacopilot.diff.done` |
| `scaffold` | `qacopilot.qa.plan.done` |
| `memory` | `qacopilot.scaffold.done` |

---

## UI: Alpine.js Dashboard (Phase 4)

Browser-based dashboard — `python main.py serve` chalaao aur khul jaata hai. **`static/index.html`** uses **Alpine.js + Tailwind (CDN)** — light theme: **sky → amber → cyan gradient** page background, **white / frosted cards**, sky accents (no dark-mode shell).

```
http://127.0.0.1:8000/ui
```

**Features:**
- **New Run form** — ticket ID, service, LLM, `--full`, `--skip-memory`, **scaffold max repair (0–2)**, **`--no-compile-gate`** checkbox — seedha browser se trigger karo
- **Runs tab** — live status dot (blue pulse = running), click karo toh stage events aur pipeline progress bar dikhega; **failed** runs pe list mein **truncated failure reason** (poora text row hover pe native `title` tooltip se ya detail panel mein)
- **3-second polling** — active run ke liye automatically refresh, complete/fail pe ruk jaata hai
- **DLQ tab** — dead events stage + error ke saath, requeue button, live count badge
- **Background refresh** — runs list har 5 second mein, DLQ count har 15 second mein

```bash
# UI open karo (macOS)
open http://127.0.0.1:8000/ui

# Swagger API docs
open http://127.0.0.1:8000/docs
```

---

## Full Pipeline: Ek Command Mein Sab

Steps 1 → 3 → 4 → 7 ek saath, shared `run_id` ke saath.
Server + workers running hon to automatically Kafka mode mein jaata hai.

```bash
# Standard pipeline (Kafka mode — server + workers running ho to)
python main.py run PG-4737

# Deep code analysis ke saath
python main.py run PG-4737 --full

# Service + LLM override
python main.py run PG-4737 --service upi-psp-processor --llm gemini

# Memory update skip karo
python main.py run PG-4737 --skip-memory

# Orchestrator bypass — direct in-process (Kafka nahi chahiye)
python main.py run PG-4737 --direct

# Scaffold repair + compile gate (sirf orchestrator/Kafka path — --full ke saath)
python main.py run PG-4737 --full --llm gemini --max-repair-attempts 2
python main.py run PG-4737 --full --no-compile-gate
```

| Option | Description |
|--------|-------------|
| `--service / -s` | Service name override |
| `--base / -b` | Base branch for diff |
| `--llm` | LLM provider |
| `--full` | Context-test-agent deep analysis |
| `--skip-memory` | Memory update skip karo |
| `--direct` | Orchestrator bypass, in-process run (Phase 2 mode) — **scaffold nahi**, isliye `--max-repair-attempts` / `--no-compile-gate` yahan **lagte nahi** |
| `--max-repair-attempts` | `0`–`2` (default `1`) — **`POST /workflow`** + Kafka metadata se **ScaffoldWorker** tak; compile fail pe kitni repair pass |
| `--no-compile-gate` | Scaffold ke baad `mvn -q test-compile` skip (orchestrator path only) |

**Kafka mode** mein expected output (`--full` — scaffold stage dikhega):
```
Orchestrator detected at http://127.0.0.1:8000 — routing via server

Run ID:    0201d233-4ab0-4747-b943-b44dbe542a56
Artifacts: outputs/runs/0201d233-.../

  [jira] running...
       ✓  jira — completed
       ✓  repo — completed
       ✓  diff — completed
       ✓  qa_plan — completed
       ✓  scaffold — completed
       ✓  memory — completed

Done. Run artifacts: outputs/runs/0201d233-.../
```

**Direct mode** (Phase 2, Kafka band ho) mein:
```
Run ID:    <uuid>  (direct mode)
[1/4] Jira fetch...    ✓
[2/4] Diff summary...  ✓
[3/4] QA plan...       ✓
[4/4] Memory update... ✓
```

**Mode confirm karna ho:**
```bash
curl -s http://127.0.0.1:8000/workflow/<run_id> | python3 -m json.tool | grep mode
# "mode": "kafka"   ← Kafka workers se gaya
# "mode": "direct"  ← direct thread se gaya
```

Artifacts disk pe:
```
outputs/runs/<run_id>/
├── run_meta.json     ← run status, timestamps, stage-wise tracking
├── jira.json         ← ticket data (key, summary, branch, components)
├── diff.json         ← changed files, stat, LLM summary
├── qa_plan.json      ← generated QA plan ka path
└── memory.json       ← updated memory file ka path
```

---

## DB Check: Run aur Events Dekho

### Option 1 — SQLite CLI

```bash
sqlite3 outputs/qacopilot.db

# ── Workflow Runs ──────────────────────────────────────────────
# Sabhi runs
SELECT run_id, jira_id, service, status, current_stage, started_at FROM workflow_runs;

# Failed runs dhundho
SELECT run_id, jira_id, status, error FROM workflow_runs WHERE status = 'failed';

# Row count
SELECT count(*) FROM workflow_runs;

# ── Stage Events ───────────────────────────────────────────────
# Sabhi events (latest pehle)
SELECT stage, status, timestamp, error FROM workflow_events ORDER BY timestamp DESC;

# Specific run ke events
SELECT stage, status, timestamp, error FROM workflow_events WHERE run_id = '<run_id>';

# Row count
SELECT count(*) FROM workflow_events;

# ── DLQ Events ─────────────────────────────────────────────────
# Saare dead events
SELECT dlq_id, jira_id, stage, error, status, received_at FROM dlq_events;

# Abhi bhi dead (requeued nahi hue)
SELECT dlq_id, jira_id, stage, error FROM dlq_events WHERE status = 'dead';

# Count
SELECT count(*) FROM dlq_events WHERE status = 'dead';

.quit
```

### Option 2 — REST API (server chalu ho to)

```bash
# ── Workflow Runs ──────────────────────────────────────────────
# Sabhi runs (last 20)
curl http://127.0.0.1:8000/workflow | python3 -m json.tool

# Specific run ka status
curl http://127.0.0.1:8000/workflow/<run_id> | python3 -m json.tool

# Stage-wise events
curl http://127.0.0.1:8000/workflow/<run_id>/events | python3 -m json.tool

# Artifacts
curl http://127.0.0.1:8000/workflow/<run_id>/artifacts | python3 -m json.tool

# Failed run retry karo
curl -X POST http://127.0.0.1:8000/workflow/<run_id>/retry

# ── DLQ ───────────────────────────────────────────────────────
# Dead events list karo
curl http://127.0.0.1:8000/dlq | python3 -m json.tool

# Dead event requeue karo
curl -X POST http://127.0.0.1:8000/dlq/<dlq_id>/requeue
```

### Option 3 — Browser UI

```bash
open http://127.0.0.1:8000/ui
# Light theme (gradient + white cards). Runs: timeline + failed-error preview; hover = full text
# DLQ tab:  dead events + requeue button
# New Run: scaffold max repair (0–2) + compile gate checkbox (same as CLI / POST JSON)
```

### Option 4 — GUI (SQLite browser)

```bash
brew install --cask db-browser-for-sqlite
# File → Open → outputs/qacopilot.db
# Tables: workflow_runs, workflow_events, dlq_events
```

---

## Orchestrator REST API — Full Reference

### Workflow Endpoints

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/health` | — | Server health check |
| `POST` | `/workflow` | — | Naya pipeline run trigger karo |
| `GET` | `/workflow` | — | Recent runs list (`?limit=20`) |
| `GET` | `/workflow/{run_id}` | — | Specific run ka status |
| `GET` | `/workflow/{run_id}/events` | — | Stage-by-stage event log |
| `GET` | `/workflow/{run_id}/artifacts` | — | Run ke sabhi JSON artifacts |
| `GET` | `/workflow/{run_id}/tokens` | — | Per-stage LLM token usage |
| `POST` | `/workflow/{run_id}/retry` | — | Failed run retry karo (poori pipeline re-runs) |
| `DELETE` | `/workflow/{run_id}` | API key required | Run delete karo (DB + artifacts) |
| `POST` | `/workflow/delete` | API key required | Run delete karo via JSON body |

### `POST /workflow` body — full reference

| Field | Type | Default | Notes |
|-------|------|---------|--------|
| `jira_id` | str | — | **Required.** Jira ticket (e.g. `"PG-4737"`) |
| `service` | str | `null` | Service name override (e.g. `"merchant-status"`) |
| `llm` | str | `null` | LLM provider override (`claude`/`openai`/`gemini`/`ollama`) |
| `full` | bool | `false` | `true` pe hi scaffold stage queue hota hai (context-test ke baad) |
| `skip_memory` | bool | `false` | Memory update worker skip karo |
| `base` | str | `null` | Diff ke liye base branch override (e.g. `"master"`) |
| `environment` | str | `null` | Jenkins deploy environment (e.g. `"qa8"`); `deployment-worker` tak forward hota hai |
| `max_repair_attempts` | int | `1` | `0`–`2`. Compile fail ke baad kitni LLM repair pass (**ScaffoldWorker** / **`--full`**) |
| `compile_gate_enabled` | bool | `true` | `false` = post-write **`mvn -q test-compile`** skip (experiments) |

**Retry behavior (Phase 8+):** `POST /workflow/{run_id}/retry` poora pipeline fresh run karta hai — `pr_url` clear hoti hai aur jira se shuru hota hai. Config (including `base` aur `environment`) SQLite se restore hota hai. Sirf `failed` status wale runs retry ho sakte hain.

Kafka enabled hone pe retry `workflow.requested` topic pe republish karta hai — same worker pipeline se, **including deployment**. Kafka disabled pe `PipelineRunner` direct thread use hota hai (deployment excluded). Response mein `"mode": "kafka"` ya `"mode": "direct"` hota hai.

**Delete API:** `QACOPILOT_ORCHESTRATOR_API_KEY` env var set hona chahiye. Request mein `Authorization: Bearer <key>` ya `X-API-Key: <key>` header bhejo. Agar key set nahi hai → 403. Running run delete nahi ho sakta → 409.

```bash
# Run delete karo (ID se)
curl -X DELETE http://127.0.0.1:8000/workflow/<run_id> \
  -H "Authorization: Bearer your_api_key"

# Run delete karo (JSON body se)
curl -X POST http://127.0.0.1:8000/workflow/delete \
  -H "Authorization: Bearer your_api_key" \
  -H "Content-Type: application/json" \
  -d '{"run_id": "<run_id>"}'

# Last run delete karo
curl -X POST http://127.0.0.1:8000/workflow/delete \
  -H "Authorization: Bearer your_api_key" \
  -H "Content-Type: application/json" \
  -d '{"delete_last": true}'
```

Set karo `.env` mein:
```bash
QACOPILOT_ORCHESTRATOR_API_KEY=your_random_32char_key_here
```

**Stale orchestrator:** agar server purana ho aur naye fields pe **422** aaye toh **`serve`** + **`workers`** restart karo.

### DLQ Endpoints (Phase 4)

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/dlq` | Dead events list (`?limit=50`) |
| `POST` | `/dlq/{dlq_id}/requeue` | Dead event wapas sahi topic pe bhejo |

### UI Endpoint (Phase 4)

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/ui` | Alpine.js + Tailwind dashboard (`static/index.html`) — light gradient theme |
| `GET` | `/docs` | Swagger interactive API docs |

```bash
# Pipeline trigger karo
curl -X POST http://127.0.0.1:8000/workflow \
  -H "Content-Type: application/json" \
  -d '{"jira_id": "PG-4737", "service": "upi-psp-processor", "llm": "claude", "full": true, "skip_memory": false, "max_repair_attempts": 2, "compile_gate_enabled": true}'

# Status poll karo
curl http://127.0.0.1:8000/workflow/<run_id>

# Retry failed run (pr_url cleared, pipeline restarts from jira)
curl -X POST http://127.0.0.1:8000/workflow/<run_id>/retry

# DLQ dead events
curl http://127.0.0.1:8000/dlq | python3 -m json.tool

# DLQ requeue
curl -X POST http://127.0.0.1:8000/dlq/<dlq_id>/requeue

# UI
open http://127.0.0.1:8000/ui
```

Full interactive docs: `http://127.0.0.1:8000/docs`

---

## LLM Provider Reference

| Value | Provider | Key (`.env` mein) |
|-------|----------|-------------------|
| `claudecode` | Claude Code CLI — Pro/Teams subscription (**default**) | Key nahi chahiye — CLI session use hoti hai |
| `claude` | Anthropic API direct | `ANTHROPIC_API_KEY` (console.anthropic.com) |
| `openai` | OpenAI GPT-4 | `OPENAI_API_KEY` |
| `gemini` | Google Gemini | `GEMINI_API_KEY` |
| `ollama` | Local Ollama server | Key nahi chahiye |

> **`claudecode` kaise kaam karta hai:** `claude --print` subprocess spawn karta hai logged-in session se. Prompt stdin se jaata hai (CLI arg nahi) — isliye bade prompts (50KB+) bhi kaam karte hain. `claude --version` sahi aana chahiye.

Default provider: `configs/llm.yaml`

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `QACOPILOT_ORCHESTRATOR_URL` | `http://127.0.0.1:8000` | `run` command ka orchestrator URL |
| `PGP_AUTOMATION_ROOT` | auto-detect | `pgp_automation` path (scaffold ke liye) |
| `PGP_AUTOMATION_BASE_BRANCH` | `release_qa` | Branch jiske against scaffold commits push hoti hain; `configs/integrations.yaml pgp_automation.base_branch` se bhi set hota hai |
| `JENKINSMCP_ROOT` | sibling auto-detect | JenkinMCP repo ka absolute path |
| `ANTHROPIC_API_KEY` | — | Claude API key |
| `OPENAI_API_KEY` | — | OpenAI API key |
| `GEMINI_API_KEY` | — | Gemini API key |
| `JIRA_URL` | `.env` se | Jira instance URL |
| `JIRA_EMAIL` | `.env` se | Jira login email |
| `JIRA_TOKEN` | `.env` se | Jira API token |

Set karo `QACopilot/.env` mein (`.env.example` dekho).

---

## Docker + Kafka Commands (Phase 3)

### Daily Start
```bash
colima start                    # Docker runtime start karo
docker start qacopilot-kafka    # Kafka broker start karo
sleep 8 && docker logs qacopilot-kafka 2>&1 | grep "Kafka Server started"
```

### Daily Stop
```bash
# Terminal 1 (workers) mein Ctrl+C
# Terminal 2 (orchestrator) mein Ctrl+C
docker stop qacopilot-kafka     # Kafka stop
colima stop                     # Docker runtime stop
```

### Status Check
```bash
colima list                             # Colima running hai?
docker ps | grep kafka                  # Kafka container running hai?
docker logs qacopilot-kafka 2>&1 | tail -5   # Kafka logs
python main.py workers list             # Workers + Kafka enabled?
```

### Kafka Container — Pehli baar banana
```bash
docker run -d --name qacopilot-kafka -p 9092:9092 apache/kafka:3.7.0
```

### Kafka Container — Delete aur fresh start
```bash
docker stop qacopilot-kafka && docker rm qacopilot-kafka
docker run -d --name qacopilot-kafka -p 9092:9092 apache/kafka:3.7.0
```

### Kafka Topics Dekho
```bash
docker exec qacopilot-kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 --list
```

> Full setup guide (certificate fix included): [DockerKafkaRunbook.md](DockerKafkaRunbook.md)
