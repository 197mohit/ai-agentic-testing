# QACopilot — Poller End-to-End Flow

> **Last updated:** 2026-05-25  
> **Scope:** Complete flow from Jira ticket detection (poller.py) through QACopilot Kafka pipeline to final "QA Signed off" state.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Layer 1 — Poller (poller.py)](#2-layer-1--poller-pollerpy)
3. [Layer 2 — Per-Ticket Trigger (automate.py)](#3-layer-2--per-ticket-trigger-automatepy)
4. [Layer 3 — Pipeline Router (main.py run)](#4-layer-3--pipeline-router-mainpy-run)
5. [Layer 4 — FastAPI Orchestrator Server (app.py)](#5-layer-4--fastapi-orchestrator-server-apppy)
6. [Layer 5 — Kafka Worker Chain](#6-layer-5--kafka-worker-chain)
7. [Worker Details](#7-worker-details)
8. [Real-Time Timeline](#8-real-time-timeline)
9. [Key Design Decisions](#9-key-design-decisions)
10. [Configuration Reference](#10-configuration-reference)
11. [Failure Modes & Recovery](#11-failure-modes--recovery)

---

## 1. System Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                         ORCHESTRATOR LAYER                          │
│                                                                     │
│   poller.py ──► automate.py ──► main.py run ──► FastAPI /workflow  │
└──────────────────────────────────────────┬──────────────────────────┘
                                           │ POST /workflow
                                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                         KAFKA WORKER CHAIN                          │
│                                                                     │
│  JiraWorker → RepoWorker → DiffWorker → RetrievalEnrichmentWorker  │
│       → QAWorker → ScaffoldWorker → JenkinsWorker                  │
│       → DeploymentVerificationWorker → RegressionTriggerWorker     │
│       → JiraCompletionWorker → MemoryWorker                        │
└─────────────────────────────────────────────────────────────────────┘
```

**Three entry points:**
| Entry point | When used |
|---|---|
| `poller.py` | Automatic — runs as a background daemon, polls Jira every 60s |
| `automate.py PG-XXXX` | Manual — trigger one ticket directly |
| `python main.py run PG-XXXX --full` | Manual — skip orchestrator wrapper, go straight to pipeline |

---

## 2. Layer 1 — Poller (poller.py)

**File:** `QACopilot/orchestrator/poller.py`

### What it does

Runs as a background process. Polls Jira every 60 seconds for tickets that need automated QA. Launches `automate.py` for each new qualifying ticket.

### Jira Query (JQL)

```
status = "Ready For QA"
AND assignee = "<POLLER_ASSIGNEE from .env>"
AND component in (theia, insta, UI, "Merchant Status", "UPI PSP Processor")
ORDER BY updated DESC
```

> **Configurable:** Set `POLLER_ASSIGNEE` in `QACopilot/.env` to change the assignee filter without touching code.

### State Management

Processed ticket keys are persisted in `QACopilot/orchestrator/poller_state.json`:
```json
{
  "processed": ["PG-6485", "PG-6564", "PG-6612"]
}
```
On restart, the poller resumes without re-triggering already-processed tickets.

### Concurrency Model

```
in_flight: dict[ticket_key → subprocess.Popen]

MAX_CONCURRENT = 5   (max simultaneous automate.py processes)
POLL_INTERVAL  = 60s (idle — no batch running)
ACTIVE_INTERVAL = 5s  (while batch is in flight — reap checks)
```

### Detailed Loop

```
while not _stop:

  1. REAP — for each in_flight process:
       proc.poll() → None = still running, int = exit code
       if done:
         rc=0  → log "✓ QA Signed off"
         rc≠0  → log "✗ pipeline failed"
         remove from in_flight

  2. POLL (only when in_flight is empty):
       run _FETCH_TICKETS_SCRIPT via QACopilot venv
       → JiraClient._search_issues(JQL, 50, fields)
       → returns [{key, summary, component}]

       new = [k for k in qualifying if k not in processed]
       batch = new[:MAX_CONCURRENT]

       for key in batch:
         in_flight[key] = subprocess.Popen(
             ["python3", "automate.py", key]
         )                   ← NON-BLOCKING
         processed.add(key)
       _save_state(processed)

  3. SLEEP — 1s chunks (SIGINT handled promptly):
       interval = ACTIVE_INTERVAL if in_flight else POLL_INTERVAL
```

### Start / Stop

```bash
# Foreground (logs to terminal)
python3 poller.py

# Background daemon
nohup python3 poller.py > poller.log 2>&1 &

# Graceful stop — waits for in-flight pipelines to finish
kill -SIGTERM <pid>
```

---

## 3. Layer 2 — Per-Ticket Trigger (automate.py)

**File:** `QACopilot/orchestrator/automate.py`

### Invocation

```bash
python automate.py PG-2157
python automate.py PG-2157 --service merchant-status
python automate.py PG-2157 --qa-only    # skip post-completion Jira actions
```

### Flow (3 steps)

```
automate.py PG-XXXX
│
├─ STEP 1 ── Pre-trigger JIRA (non-fatal)
│   python main.py jira transition PG-XXXX "IN QA"
│   Success → "✓ PG-XXXX transitioned to 'IN QA'"
│   Fail    → "WARNING: JIRA transition failed — continuing anyway"
│
├─ STEP 2 ── QACopilot full pipeline (BLOCKING)
│   subprocess.run([python, main.py, run, PG-XXXX,
│                   --full, --max-repair-attempts, 2])
│
│   automate.py blocks here until pipeline completes.
│   All output streams in real time to terminal.
│   rc=0 → success, rc≠0 → RuntimeError → sys.exit(1)
│
└─ STEP 3 ── Post-completion JIRA (only on rc=0)
    python main.py jira assign PG-XXXX himanshu16.sharma@paytmpayments.com
    python main.py jira transition PG-XXXX "QA Signed off"
```

### Constants

| Constant | Value |
|---|---|
| `_UAT_ASSIGNEE` | `himanshu16.sharma@paytmpayments.com` |
| `_UAT_TRANSITION` | `QA Signed off` |

### Summary Output (on success)

```
────────────────────────────────────────────────────────────
  SUMMARY
────────────────────────────────────────────────────────────
  Ticket:      PG-6612
  Run ID:      fa254564-bbf2-4035-b4bf-829c7d0b9732
  Service:     UI
  Dev branch:  feat/PG-5190
  Test branch: qacopilot/PG-6612
  Java files:  3  (compile=True)
  PR:          https://bitbucket.org/ppslteam/pgp_automation/pull-requests/88
```

---

## 4. Layer 3 — Pipeline Router (main.py run)

**File:** `QACopilot/platform/qacopilot/commands/run.py`

### Decision Tree

```
python main.py run PG-XXXX --full --max-repair-attempts 2
│
├─ GET http://127.0.0.1:8000/health (timeout 2s)
│
├─ 200 OK → Orchestrator path (_try_orchestrator)
│   │
│   ├─ POST /workflow {jira_id, full, max_repair_attempts, ...}
│   │   409 Conflict → active run already exists → abort
│   │   422 → version mismatch → abort
│   │   200 → run_id received
│   │
│   └─ _poll_until_done(run_id)
│       GET /workflow/{run_id}    every 3 seconds
│       GET /workflow/{run_id}/events  (for stage transitions)
│       Prints:
│         [jira] running...
│              ✓  jira — completed
│         [repo] running...
│              ✓  repo — completed
│         ...
│       status="completed" → return (exit 0)
│       status="failed"    → print error, exit(1)
│
└─ Connection refused / timeout → Direct path (_run_direct)
    Agents run in-process (no Kafka, no Jenkins, no ArgoCD)
    Useful for local development / testing scaffold only
```

### Key Options

| Flag | Default | Effect |
|---|---|---|
| `--full` | false | Enables ContextTestAgent + ScaffoldWorker |
| `--max-repair-attempts` | 1 | Compile repair retries after mvn fail (0–2) |
| `--service` | auto | Override service detection from Jira component |
| `--base` | master | Base branch for git diff |
| `--env` | from jenkins.yaml | Jenkins deployment environment (e.g. `ite`, `qa12`) |
| `--qa-only` | false | Skip post-completion Jira actions |
| `--dry-run` | false | Print assembled prompt without calling LLM |

---

## 5. Layer 4 — FastAPI Orchestrator Server (app.py)

**File:** `QACopilot/platform/qacopilot/orchestrator/app.py`

### Start

```bash
cd QACopilot && python main.py serve
# Starts uvicorn on http://127.0.0.1:8000
```

### Key Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Health check — returns `{"status": "ok"}` |
| `POST` | `/workflow` | Create new pipeline run → returns `{run_id}` |
| `GET` | `/workflow/{run_id}` | Poll run status, current_stage, error |
| `GET` | `/workflow/{run_id}/events` | Stage-level event log |
| `DELETE` | `/workflow` | Cancel / delete a run |
| `GET` | `/` | Browser UI (HTML) |

### POST /workflow Payload

```json
{
  "jira_id": "PG-6612",
  "service": null,
  "full": true,
  "max_repair_attempts": 2,
  "compile_gate_enabled": true,
  "environment": null,
  "llm": null,
  "skip_memory": false
}
```

### What happens on POST /workflow

```
1. Conflict check → existing active run for same jira_id? → 409
2. SQLite: INSERT run row (run_id UUID, status="queued")
3. outputs/runs/{run_id}/ directory create
4. Kafka publish: topic "workflow.requested" ← JiraWorker picks up
5. Return: {run_id, status: "queued"}
```

### State Machine (SQLite)

```
queued → running → completed
                 → failed
```

---

## 6. Layer 5 — Kafka Worker Chain

Each worker is an independent process that:
1. Consumes events from its `topic_in`
2. Runs `process()` which calls the relevant agent
3. Saves artifact to `outputs/runs/{run_id}/{stage}.json`
4. Publishes result event to `topic_out`
5. On failure: retries (TransientError) or sends to DLQ (permanent error)

### Topic Chain

```
workflow.requested
    │
    ▼ JiraWorker
jira.fetched
    │
    ▼ RepoWorker
repo.ready
    │
    ▼ DiffWorker
diff.done
    ├──────────────────────────────────────────────────────────┐
    ▼ QAWorker                                                 ▼ RetrievalEnrichmentWorker
qa.plan.done                                           (retrieval.metrics — parallel, no next worker)
    │
    ▼ ScaffoldWorker
scaffold.done
    │
    ▼ JenkinsWorker
deployment.deployed
    │
    ▼ DeploymentVerificationWorker
deployment.verified
    │
    ▼ RegressionTriggerWorker
regression.completed
    │
    ▼ JiraCompletionWorker
deployment.completed
    │
    ▼ MemoryWorker
memory.updated  ← pipeline end
```

> **Note:** `RetrievalEnrichmentWorker` runs **in parallel** with `QAWorker` — both consume `diff.done`. It pre-warms the ES retrieval cache so ScaffoldWorker gets instant results instead of waiting for a cold ES query.

---

## 7. Worker Details

### JiraWorker
**topic_in:** `workflow.requested` → **topic_out:** `jira.fetched`

| Step | What happens |
|---|---|
| Ticket fetch | `JiraClient.get_issue(jira_id)` — summary, description, status, components, labels |
| Service detect | `component[0]` → lowercase → service name (e.g. `UI`, `insta`, `theia`) |
| Branch detect | `devinfo` field → fallback to `{{branch}}` pattern in comments |
| PR resolve | Bitbucket branch search → `find_pr_url_for_service_branch(service, branch)` |
| PR validate | `pr_url_belongs_to_service(url, service)` — ensures repo matches service |
| Artifact saved | `outputs/runs/{run_id}/jira.json` |

---

### RepoWorker
**topic_in:** `jira.fetched` → **topic_out:** `repo.ready`

| Step | What happens |
|---|---|
| Repo location | `configs/services.yaml` → maps service → `/pgRepos/<service>` |
| Checkout | `git fetch && git checkout <branch>` |
| Fallback | Branch not found → checkout master (diff will be empty) |

---

### DiffWorker
**topic_in:** `repo.ready` → **topic_out:** `diff.done`

**PR Sufficiency Scoring:**

```
score = pr_analysis_score(pr_url)

score ≥ 0.65 → source = "pr_analysis"   (PR description used as primary signal)
score ≥ 0.40 → source = "hybrid"        (PR + git diff combined)
score < 0.40 → source = "git_diff"      (raw git patch only)
```

Full diff written to disk: `outputs/runs/{run_id}/full_diff.txt`
(avoids Kafka message size limit — QAWorker reads from disk path)

Artifact: `diff.json` — `{stat, changed_files, commit_log, source, confidence, pr_url, pr_title, pr_description, reviewer_comments, full_diff_path}`

---

### RetrievalEnrichmentWorker (parallel)
**topic_in:** `diff.done` → **topic_out:** `retrieval.metrics`

Runs **simultaneously** with QAWorker using the same `diff.done` event.

| What it fetches | From |
|---|---|
| Cookbook chunks | Elasticsearch kNN — service + query relevant sections |
| Java API chunks | Elasticsearch kNN — method signatures matching diff tokens |
| Example chunks | Elasticsearch kNN — compile-verified test method bodies |
| Forbidden patterns | Elasticsearch — symbols not allowed in generated code |

Results cached in-memory so ScaffoldWorker's `build_retrieval_grounded_prompt()` gets instant results.

---

### QAWorker
**topic_in:** `diff.done` → **topic_out:** `qa.plan.done`

```
1. Load Jira artifact from cache (or re-fetch)
2. Load full_diff from disk (full_diff_path from DiffWorker)
3. ContextTestAgent.analyze():
     a. PromptBuilder.build_retrieval_grounded_prompt()
          → ES retrieval chunks (cookbook, java_api, examples)
          → fallback to file-based build() if ES down
     b. LLM call (Claude/Gemini, max_tokens=16384)
          Output order (CRITICAL):
            § NEW TEST CASES FOR pgp_automation  ← scaffold parses this first
            § ANALYSIS NOTES (brief)             ← truncation-safe
     c. Write context_test_PG-XXXX_<timestamp>.md
4. parse(output_path) — validate **Class:/**Method:** present
     0 cases → TransientError → Kafka retry
     N cases → log count, proceed
5. Post test cases as Jira comment (_post_test_cases_to_jira)
```

**Prompt budget (file-based fallback path):**

| Section | Budget |
|---|---|
| framework | 2,000 tokens (8K chars) |
| cookbook | 3,000 tokens (12K chars) — capped |
| provider | 1,200 tokens |
| java_api | 5,000 tokens (20K chars) — capped |
| examples | 1,000 tokens |
| memory | 500 tokens |
| diff | 4,000 tokens (16K chars) |
| constraints | unlimited |

---

### ScaffoldWorker
**topic_in:** `qa.plan.done` → **topic_out:** `scaffold.done`

```
1. Parse context_test MD → TestCase objects
     [**Class:** / **Method:** / **Type:** / **Priority:** / ...]
2. Validate specs (spec_validator)
3. pgp_automation branch create:
     qacopilot/PG-XXXX  (from master)
4. test_impl_agent: for each TestCase → full Java method body (LLM)
5. java_generator: assemble complete .java file
6. mvn test-compile gate:
     PASS → continue
     FAIL → compile_repair (strip failing methods, regenerate, retry)
     max_repair_attempts = 2 (configured via --max-repair-attempts)
7. TestNG XML generate: testsuite/temp/PG-XXXX.xml
8. git add + commit + push → Bitbucket PR raise
9. Jira comment: PR link + "scaffold complete"
```

---

### JenkinsWorker
**topic_in:** `scaffold.done` → **topic_out:** `deployment.deployed`

```
1. Read environment from event.metadata["environment"]
   Fallback: jenkins.yaml default_environment (default: "ite")
2. Trigger Jenkins job:
     Preprod-BnR  OR  <service>-e2e
3. Poll until: SUCCESS / FAILURE / ABORTED
4. ABORTED/FAILURE → fail pipeline ("deploy failed")
```

---

### DeploymentVerificationWorker
**topic_in:** `deployment.deployed` → **topic_out:** `deployment.verified`

**ArgoCD 4-check (20 attempts × 30s = max 10 minutes):**

| Check | What it verifies |
|---|---|
| Sync status | ArgoCD app is `Synced` |
| Health status | ArgoCD app is `Healthy` |
| Image tag | Running pod image matches Jenkins build tag |
| Pod running | At least 1 pod in `Running` state |

All 4 must pass within 10 minutes or pipeline fails.

---

### RegressionTriggerWorker
**topic_in:** `deployment.verified` → **topic_out:** `regression.completed`

```
1. Jenkins job: PGP_OnDemand_Regression
2. Parameters: service + test suite + environment
3. Wait for completion
4. Pass results downstream
```

---

### JiraCompletionWorker
**topic_in:** `regression.completed` → **topic_out:** `deployment.completed`

```
Posts Jira comment:
  "[QACopilot] QA Testing Done
   Regression: PASSED / FAILED
   Build: <jenkins_url>
   Run artifacts: outputs/runs/<run_id>/"
```

---

### MemoryWorker
**topic_in:** `deployment.completed` → **topic_out:** `memory.updated`

```
1. Read run artifacts (jira, diff, scaffold, regression)
2. MemoryAgent: LLM call — extract learnings
3. Update QACopilot/memory/<service>.md
   (patterns, failures, known issues for this service)
4. Commit memory update
```

---

## 8. Real-Time Timeline

Approximate wall-clock time for a full single-ticket run:

```
T + 0m     poller.py: JQL query finds PG-XXXX → automate.py launched
T + 0m     automate.py: Jira → "IN QA" transition
T + 0m     main.py run: POST /workflow → run_id received
│
T + 0m     JiraWorker starts  ──────────────── ~15s
T + 1m     RepoWorker starts  ──────────────── ~45s (git fetch + checkout)
T + 2m     DiffWorker starts  ──────────────── ~30s
T + 2m     RetrievalEnrichmentWorker (parallel) ~10s (ES kNN)
T + 2m     QAWorker starts    ──────────────── ~90s (LLM call)
│
T + 4m     ScaffoldWorker starts
             Java generate    ──────────────── ~60s (LLM per method)
             mvn test-compile ──────────────── ~90s
             PR raise         ──────────────── ~15s
                                               ~3-5 min total
│
T + 9m     JenkinsWorker: trigger + wait ───── 5–15 min
│
T + 24m    DeploymentVerificationWorker ─────── up to 10 min
│
T + 34m    RegressionTriggerWorker ──────────── 15–30 min
│
T + 64m    JiraCompletionWorker ────────────── ~30s
T + 64m    MemoryWorker ────────────────────── ~30s
│
T + 64m    automate.py: reassign + "QA Signed off"
T + 64m    poller.py: exit code 0 — ticket ✓ done
```

---

## 9. Key Design Decisions

| Decision | Rationale |
|---|---|
| **poller uses Popen (non-blocking)** | Multiple tickets can run concurrently (max 5). poller never waits for one ticket to finish before accepting the next batch. |
| **automate.py uses subprocess.run (blocking)** | poller tracks exit code to know when to log success/failure and reap the slot. |
| **RetrievalEnrichment runs in parallel** | Consuming the same `diff.done` event as QAWorker means ES cache is warm by the time ScaffoldWorker needs it, at zero extra latency. |
| **QAWorker validates parse before emit** | If LLM output has no `**Class:**`/`**Method:**` fields, TransientError is raised → Kafka retries the QA stage instead of silently failing at ScaffoldWorker. |
| **Test cases generated FIRST in output** | If LLM hits token limit, test cases (which scaffold needs) are already written; analysis notes are the ones truncated, not the critical section. |
| **Cookbook/java_api budget caps** | File-based fallback path was uncapped — insta cookbook alone = 26.7K chars. Caps (12K/20K) prevent prompt explosion when ES is down. |
| **poller_state.json persistence** | Restart-safe. Same ticket never triggered twice even if poller crashes mid-run. |
| **Graceful SIGTERM** | poller catches SIGTERM, stops accepting new polls, and waits for all in-flight automate.py processes to finish before exiting. |

---

## 10. Configuration Reference

### poller.py

| Constant | File | Default | Description |
|---|---|---|---|
| `POLL_INTERVAL` | poller.py | 60s | Seconds between Jira queries when idle |
| `ACTIVE_INTERVAL` | poller.py | 5s | Seconds between reap checks while batch running |
| `MAX_CONCURRENT` | poller.py | 5 | Max simultaneous automate.py processes |
| `POLLER_ASSIGNEE` | `.env` | mohit.khare@paytmpayments.com | Jira assignee filter — set in `.env`, not in code |
| `TARGET_COMPONENTS` | poller.py | theia, insta, UI, ... | Jira component filter |
| `STATE_FILE` | poller.py | orchestrator/poller_state.json | Processed ticket persistence |

### automate.py

| Constant | File | Value |
|---|---|---|
| `_UAT_ASSIGNEE` | automate.py | himanshu16.sharma@paytmpayments.com |
| `_UAT_TRANSITION` | automate.py | QA Signed off |

### QACopilot pipeline

| Config file | Controls |
|---|---|
| `configs/llm.yaml` | LLM provider per phase (claude/gemini/openai/ollama) |
| `configs/jenkins.yaml` | Jenkins URL, default_environment (ite), job names |
| `configs/services.yaml` | Service name → repo path mapping |
| `configs/integrations.yaml` | Bitbucket, Jira, ArgoCD base URLs |
| `.env` | API keys, credentials (never committed) |

---

## 11. Failure Modes & Recovery

| Failure | Where | Impact | Recovery |
|---|---|---|---|
| Jira "IN QA" transition fails | automate.py step 1 | Non-fatal — pipeline still runs | Manual transition in Jira |
| Jenkins job ABORTED | JenkinsWorker | Pipeline fails at `deployment` stage | Free up Jenkins slot, re-run `automate.py PG-XXXX` |
| LLM output no test cases | QAWorker | TransientError → Kafka retry (up to 3x) | Auto-retry; if persistent, check LLM quota |
| ArgoCD 4-check timeout | DeploymentVerificationWorker | Pipeline fails at `verification` | Check ArgoCD sync; re-run after deploy stabilises |
| Compile fail (max retries) | ScaffoldWorker | PR not raised; Jira comment with error | Fix compile error on branch, push, re-run |
| poller crash | poller.py | In-flight tickets continue (processes alive) | Restart poller; state loaded from poller_state.json |
| ES (retrieval) down | QAWorker / ScaffoldWorker | Falls back to file-based prompt | No action needed; quality may be slightly lower |
| "QA Signed off" transition fails | automate.py step 3 | Ticket stays in IN QA | Manual transition in Jira; pipeline already succeeded |
| Duplicate trigger prevention | poller_state.json | Same ticket never re-triggered | Delete key from poller_state.json to re-trigger |

### Re-trigger a specific ticket

```bash
# Remove from processed state (edit JSON)
# or just run automate.py directly:
cd QACopilot/orchestrator
python automate.py PG-XXXX

# QA pipeline only (no post-completion Jira):
python automate.py PG-XXXX --qa-only
```

### Check what's in-flight

```bash
# See current poller state
cat QACopilot/orchestrator/poller_state.json

# See running pipeline in browser
open http://127.0.0.1:8000

# Check logs
tail -f poller.log
```
