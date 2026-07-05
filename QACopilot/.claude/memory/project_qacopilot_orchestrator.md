---
name: QACopilot Orchestrator — Architecture & Safety Rules
description: Orchestrator security, config caching, DB WAL, retry semantics, Phase 7-15 fixes, Phase 13 PR-First strategy, Phase 14 hardening (Fix Groups C–K), Phase 15 token efficiency, Phase 5 retrieval (Phases 2-5 RAG, prefetch cache, 4-level compile repair, RetrievalEnrichmentWorker), Vite IPv4 proxy fix
type: project
originSessionId: c78e6d05-894a-4329-b4c9-52a3125ce791
---
## Orchestrator Security (DELETE endpoints)

- `DELETE /workflow/{run_id}` and `POST /workflow/delete` require `QACOPILOT_ORCHESTRATOR_API_KEY` env var.
- Auth via `Authorization: Bearer <key>` or `X-API-Key: <key>`.
- Missing key → **403** (not 503). Invalid key → **401** via `secrets.compare_digest` (no length pre-check — prevents timing oracle).
- Deleting a **running** run → **409 Conflict**. Workers would corrupt state if deleted mid-execution.
- Audit log: every delete logs `run_id`, `jira_id`, `status`, and client IP at WARN level.

**Why:** Code review in May 2026 identified: length pre-check before compare_digest leaks key length; 503 triggers API gateway retries; no guard against mid-run delete causes zombie workers.

**How to apply:** When touching security.py or delete endpoints, maintain these invariants. Never add length pre-check before compare_digest. Never allow delete of running runs.

---

## Config Caching (services.yaml)

- `load_services_config()` uses a **TTL cache (60s)** — NOT `@lru_cache`.
- `lru_cache` caused stale-forever state in long-running workers after YAML edits.
- `force_reload_services_config()` in `core/config.py` forces immediate expiry + reload.
- `repo_agent.clone_service()` calls `force_reload_services_config()` + logs WARN on cache miss.
- `load_integrations_config()` and `load_jenkins_config()` still use `@lru_cache` — these require worker restart after edits.

**Why:** global `cache_clear()` on miss was a DoS vector (every typo'd service name caused thundering-herd disk reads + global cache flush affecting all threads).

**How to apply:** Do not re-add `@lru_cache` to `load_services_config`. If other configs need hot-reload, apply the same TTL pattern.

---

## SQLite WAL Mode

- All connections open with `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL`.
- Eliminates `SQLITE_BUSY` lock contention under concurrent PipelineRunner threads.
- Set in `_db()` context manager in `orchestrator/state.py`.

---

## Retry Semantics

- `POST /workflow/{run_id}/retry` now **clears `pr_url`** before re-running.
- Without this, UI showed stale PR badge during 20+ min re-run from jira stage.
- Retry re-runs ALL stages from jira. Old artifacts are overwritten as stages complete.
- Kafka mode: existing artifacts trigger idempotency → stages re-emit without re-processing. Direct mode: always re-processes. This divergence is a known issue.

---

## stage.started Idempotency

- `base_worker.py` checks `db.has_event(run_id, "stage.started", stage)` before inserting.
- Prevents duplicate `stage.started` events in the event log on TransientError retries.
- `has_event()` added to `orchestrator/state.py`.

---

## pr_url Source of Truth

- `workflow_runs.pr_url` is ONLY set from the scaffold stage artifact (automation Bitbucket PR).
- Jira artifact `pr_url` (service repo PR) is stored in `jira.json` only — never in DB.
- Skipped scaffold → `pr_url` column not touched.
- Retry → `pr_url` nulled before re-run starts.
- Idempotency replay → syncs pr_url from existing scaffold artifact.

---

## Parallel Terminal Completion (`try_complete_run`)

- `MemoryWorker` and `JenkinsWorker` both consume `scaffold.done` in separate consumer groups — they run in parallel.
- Both can call "mark run complete" independently. Whoever finishes last must not overwrite a failure set by the other.
- **`state.try_complete_run(run_id)`**: `UPDATE … WHERE status NOT IN ('failed','completed')` — atomically transitions to completed only if not already terminal. Returns `True` if it won the race, `False` if a no-op.
- `MemoryWorker._on_stage_done()` calls `db.try_complete_run()` — safe even if deployment already failed.
- `JenkinsWorker._emit()` calls `db.try_complete_run()` on non-skipped deployments — prevents the run staying "running" forever if memory crashes.

**Why:** Before this fix, memory finishing after a deployment failure would overwrite `status="failed"` with `status="completed"`, masking the failure in the UI.

**How to apply:** Any new terminal worker (one that can mark a run complete) MUST use `try_complete_run()`, never unconditional `update_run(status="completed")`.

---

## ScaffoldWorker `max_repair_attempts` Cap

- Hard cap: `min(max(0, int(event.metadata.get("max_repair_attempts", 1))), 2)` in `scaffold_worker.py`.
- Prevents API/UI callers from sending `max_repair_attempts=99` and causing runaway compile-repair LLM loops (30+ min, high API cost).
- Valid range: 0–2 (consistent with UI dropdown and ScaffoldAgent documentation).

**How to apply:** If max_repair_attempts is ever read from external input in a new path, always apply the same cap.

---

## Java Version Resolution — `javaVersion` Active Choices Param

Jenkins deploy jobs expose a **`javaVersion` build parameter** (Active Choices dropdown: `java8` / `java17` / `java21`). QACopilot resolves the integer version and injects it as a build param — same job every time, JDK selected at trigger time.

**Design decisions to remember:**
- `javaVersion` is a **build parameter** injected at trigger time (`params["javaVersion"] = f"java{version}"`), NOT a different job per Java version. Selecting a different job per version was the initial (wrong) design; the correct design is param injection.
- `JavaVersionResolver` reads `java_version` integer from `JenkinMCP/jenkins-agent/services.json`. Falls back to `default_java_version: 17` with a WARN log — never raises.
- `DeploymentValidator` rejects unsupported versions (`supported_java_versions: [8, 11, 17, 21]`) **before** any Jenkins API call.
- `deploy_jobs` dict in `services.json` overrides the default deploy job for a specific version (e.g. subscription-service has a dedicated Java 21 job). The `javaVersion` param is always injected regardless.
- Config in `jenkins.yaml`: `supported_java_versions`, `default_java_version`, `java_param_name` (default: `"javaVersion"`).

**Java version map (as of May 2026):**
- Java 8: theia, payment-option, insta, ff4j-admin
- Java 17: pgproxy-notification, notification-queue-handler, communication-gateway, mapping-service
- Java 21: merchant-status, refund, saved-cards, subscription-service, links, api-gateway

**Why:** Before this, all services deployed with whatever JDK the Jenkins job defaulted to — Java 17 jobs would fail silently for Java 8 services.

**How to apply:** When touching `_deploy_one()`, `deploy_and_test()`, or any code that triggers a Jenkins deploy, always ensure `java_version` is resolved and `javaVersion` param is injected. Never hardcode a java version — always read from `services.json` via `JavaVersionResolver`.

---

## Java Version Bugs Fixed (2026-05-13)

Two bugs caused `javaVersion: java8` to be sent to Jenkins even for Java 21 services:

**Bug 1 — `_find()` empty-service returns wrong entry** (`resolvers/java_version_resolver.py`):
- `_find("")` matched `"" in "theia"` (empty string is substring of all strings), returning theia's entry (`java_version: 8`) for any call with an empty service name.
- Fix: `if not service or not service.strip(): return None` at the top of `_find()`.

**Bug 2 — resolver exception silently left `java_version=None`** (`agents/jenkins_agent.py`):
- If `JavaVersionResolver.__init__()` raised (e.g. JenkinMCP path not resolvable), the exception was caught and `payload.java_version` stayed `None`. `None` is not injected as a Jenkins param → Jenkins uses the job-level default (`java8`).
- Fix: on exception, now sets `payload.java_version = int(jcfg.get("default_java_version", 17))` instead of leaving it `None`.

**Critical invariant:** `java_version` must NEVER be `None` when `_deploy_one()` runs. A `None` means the `javaVersion` param is omitted and Jenkins silently uses the job default. Always ensure a concrete integer reaches `PipelineManager.start()`.

**Restart note:** `_load_jmcp_module()` in `client.py` caches JenkinMCP modules in `sys.modules` at first call per process. Edits to `pipeline.py` (or any JenkinMCP file) require a FastAPI/worker restart to take effect.

---

## Phase 7 — Memory-after-Deployment Gate (2026-05-13)

**Pipeline order change:** MemoryWorker now subscribes to `[deployment_completed, deployment_failed]` instead of `scaffold.done`. Pipeline is now linear: scaffold → jenkins-worker → memory-worker. Memory no longer races deployment.

**JenkinsWorker `_emit()` override:** For skipped deployments (no pr_url, scaffold skipped, deployment error), JenkinsWorker publishes a `deployment_completed` gate signal so MemoryWorker always fires. For actual deployments, JenkinsAgent already published the terminal event via `_publish` callback; JenkinsWorker only calls `db.try_complete_run()`.

**BaseWorker multi-topic:** `topic_in` accepts `str | List[str]`. `_ingest_topic` captured from `msg.topic()` for correct TransientError republish. `get_consumer_extra_config(group_key)` merged into consumer config at startup.

**consumer_properties.deployment (`configs/kafka.yaml`):** `max.poll.interval.ms: 7200000` (2 hours) for JenkinsWorker — Jenkins polls take 30–120 min; default 5-min Kafka timeout would kill the consumer.

**Skipped stages:** `process()` returning `{"skipped": True, "reason": "..."}` → `stage.skipped` DB event, `"skipped"` written to `run_meta.json`, `⊘` icon in UI/CLI. Pipeline continues.

**DLQ routing fix:** `_STAGE_TOPIC_IN["memory"]` changed from `"scaffold_done"` to `"deployment_completed"`. Old routing would re-trigger ScaffoldWorker → JenkinsWorker chain unnecessarily.

**`complete_run()` guard fix (updated in Phase 14):** `MemoryWorker._on_stage_done()` calls `db.try_complete_run()` then calls file-layer `complete_run()` **unconditionally** (regardless of whether the DB transition returned True or False). This ensures `run_meta.json` stays in sync even when the DB was already at a terminal state. See Phase 14 Fix I2 for rationale.

**How to apply:** Any new stage that feeds into memory must publish a terminal event MemoryWorker subscribes to. File-layer `complete_run()` must always be called after `try_complete_run()` — never skip it on the `False` branch.

---

## Phase 8 — Audit Bug Fixes (2026-05-14)

**Fix 1 — Gate signal flush (jenkins_worker.py `_emit()`):** The skipped-deployment branch now calls `self._producer.flush()` after `produce()`. Previously used `poll(0)` (non-blocking) which could drop the gate signal if the process crashed before the next flush. `flush()` guarantees delivery before the Kafka offset is committed.

**Fix 2 — TimeoutError is terminal (jenkins_worker.py `process()`):** `except TimeoutError` originally returned `{"skipped": True, "reason": "jenkins timeout: ..."}`. This was later corrected in Phase 14 Fix Group C (see below) — the correct return is `{"skipped": False, "success": False, "status": "TIMEOUT"}` so `_emit()` marks the run **failed** rather than completed. TimeoutError is permanent — retrying starts a new parallel Jenkins pipeline. Never make TimeoutError retriable in Jenkins context.

**Fix 3 — assertAll regex (code_validator.py):** `_ASSERT_ALL_RE = re.compile(r"\bsoftly\.assertAll\s*\(")` — matches whitespace inside `()`. Old regex required zero whitespace, so `softly.assertAll( )` silently bypassed the check and soft assertions never executed at runtime.

**Fix 4 — Cookbook fallback (context_loader.py `load_cookbook()`):** When a service has no skill directory, returns `""` and logs WARNING. Previously fell back to merchant-status cookbook for all other services — injecting wrong service patterns silently. Only the no-argument call falls back to merchant-status cookbook (backward compat).

**Fix 5 — Repair loop fingerprint (scaffold_agent.py):** `seen_fingerprints: set` tracks all seen fingerprints; breaks if any repeats. Old code only compared to immediately previous iteration, so A→B→A→B never broke — wasted full repair budget.

**Fix 6 — Retry via Kafka (app.py `retry_workflow()`):** When Kafka is enabled, retry re-publishes to `workflow.requested` (same path as original run, including deployment). Falls back to `PipelineRunner` only when Kafka is disabled. Response includes `"mode": "kafka"` or `"mode": "direct"`.

**Fix 7 — Diff 5 MB cap (diff_worker.py):** Full diff capped at 5 MB before disk write. OOM risk eliminated. Warning logged when truncation occurs.

**Fix 8 — Empty diff warning (qa_worker.py):** WARNING logged when `diff_payload.get("skipped")` or `changed_files` is empty. Run continues (graceful degradation) but operator can now see the degraded context in logs.

---

## Phase 9 — Standalone Deployment Hardening (2026-05-14)

**Critical invariants for remote deployment:**

- `KAFKA_BOOTSTRAP_SERVERS` env var overrides `kafka.yaml broker.bootstrap_servers` in `get_bootstrap_servers()`. Without this, a containerized orchestrator can't reach an external Kafka broker.
- `QACOPILOT_DB_PATH` env var overrides `state.py DB_PATH` (module-level, evaluated at import). Set this to a volume-mounted path (`/app/data/qacopilot.db`) in containers so the DB survives restarts.
- `QACOPILOT_HOST` env var sets default bind host in `serve.py`. Default changed from `127.0.0.1` → `0.0.0.0`. Using `127.0.0.1` as the default was a remote-deploy blocker — only loopback connections were accepted.
- `GIT_CHECKOUT_ROOT` env var overrides `get_checkout_root()` in `config.py`. Without this, all service repo clones go to `~/pgRepos` (host home dir), which doesn't work in containers.
- `Dockerfile` at QACopilot root — Python 3.11-slim + git. CMD starts orchestrator. Override CMD for workers.
- `docker-compose.yml` at QACopilot root — Kafka (KRaft, single node), orchestrator, workers. Volumes: `qacopilot-data` (SQLite), `qacopilot-outputs` (run artifacts), `qacopilot-memory` (service memory), `repos` (service checkouts).
- Kafka in compose uses internal listener `kafka:29092` — workers and orchestrator use `KAFKA_BOOTSTRAP_SERVERS=kafka:29092`. External port `9092` maps to `PLAINTEXT_HOST` listener for local debugging.

**How to apply:** When running in a container/remote server, always set the 5 env vars above. Do NOT edit `kafka.yaml bootstrap_servers` in the image — that would bake machine-specific config into the image.

---

## Phase 10 — Branch Extraction, Scaffold Deadlock, Forbidden Token & Worker Crash-Restart (2026-05-15)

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

**Why:** PG-5850 had branch in comments as `{{feat/PG-5423}}` — QACopilot returned `None` and fell back to ticket key. The `test/` prefix was matching `.md` output filenames as branches.

**How to apply:** Branch resolution order: `_get_branch_from_dev_info()` → `_extract_branch_from_comments(comments)` → `_extract_branch_from_comments([description])` → `_extract_double_brace_branch()` → `_extract_double_brace_from_raw_json()`. Never add new patterns without also adding file-extension guard check.

---

### Fix 2 — Scaffold nested filelock deadlock (`core/pgp_git_client.py` + `workers/scaffold_helpers.py`)

`scaffold_helpers.py` held `_repo_lock()` (filelock instance A), then called `pgp_git.setup_branch_for_ticket()` which also called `_repo_lock()` (filelock instance B, same file). On Linux, `flock()` is per-open-file-description — two different `open()` calls = two separate lock holders → deadlock. Worker held the lock for 20 min then died silently.

**Fix:** Extracted `_setup_branch_for_ticket_unlocked()` in `pgp_git_client.py` containing the git logic without a lock. `setup_branch_for_ticket()` remains public and wraps it with `_repo_lock()` for standalone callers. `scaffold_helpers.py` calls `_setup_branch_for_ticket_unlocked()` directly since it already holds the lock.

**Why:** Scaffold workers were permanently stuck after consuming a Kafka message — log frozen at "setting up pgp_automation branch", lock held, no git subprocess, no API connections.

**How to apply:** Any new code path inside `scaffold_helpers.py` that needs git operations MUST call the `_unlocked` variant directly. Never call `setup_branch_for_ticket()` from inside `_repo_lock()`.

---

### Fix 3 — Forbidden token `apply_if_also_present` ignored (`core/service_skill.py` + `agents/test_impl_agent.py`)

`forbidden-tokens.yaml` supports conditional entries: `apply_if_also_present: "other.token"` means the ban only fires when both tokens appear in the same file. This was completely ignored — all tokens in the YAML were treated as unconditional.

**Result:** `body.resultInfo.resultStatus` was banned for merchant-status but the condition (`apply_if_also_present: "txnStatus.getResponse"`) was stripped. The LLM correctly used `body.resultInfo.resultStatus` alone (valid for GetPaymentStatus), but the scanner flagged it → all tests fell back to stubs → `methods_added=0` → no commit → no PR → deployment skipped.

**Fix:**
- `service_skill.py`: Added `forbidden_token_entries()` returning full entry dicts. `forbidden_tokens()` now only returns entries WITHOUT `apply_if_also_present`.
- `test_impl_agent.py`: `_scan_forbidden()` rewrites — unconditional global tokens checked flat; service tokens checked via `forbidden_token_entries()` with guard: if `apply_if_also_present` is set and the guard token is NOT in the source, the token is not flagged.

**How to apply:** When adding entries to `forbidden-tokens.yaml`, use `apply_if_also_present` for tokens that are only wrong in a specific combined context. Without it, the token is banned everywhere in that service's tests.

---

### Fix 4 — Worker crash-restart loop (`workers/base_worker.py`)

`BaseWorker.run()` had `try/finally` around the Kafka poll loop — any unhandled exception escaped the loop, ran `consumer.close()` in `finally`, and let the exception propagate to the thread. Thread death → `t.join()` returned → main process exited. No retry, no supervisor.

**Fix:** Added outer `while True` restart loop around the entire subscribe+poll block:
- On any exception: log error, close consumer (best-effort), sleep `backoff` seconds, reinitialise a fresh `Consumer`, re-subscribe, resume polling.
- `backoff` starts at 5s, doubles on each crash, caps at 120s.
- Clean exit (no exception) breaks the outer loop normally.

**Why:** Workers were dying permanently on any transient error (Kafka broker hiccup, single message deserialization failure, etc.), requiring manual restart every time.

**How to apply:** Do not add `sys.exit()` or bare `raise` inside worker `process()` methods — use `TransientError` (triggers Kafka retry) or return `{"skipped": True}` (graceful skip). The crash-restart loop is a last-resort safety net, not a substitute for proper error handling.

---

### Docker workers — NOT suitable for local native setup (2026-05-15)

`docker-compose.yml` has a `workers` service with `restart: unless-stopped` which would auto-restart workers. However it cannot be used as-is for the local native setup because:
1. `pgp_automation` is not volume-mounted — scaffold git push would fail
2. `pgRepos/` already cloned on host is not accessible inside container
3. Existing `qacopilot.db`, outputs, memory would be orphaned (Docker uses fresh named volumes)
4. SSH keys for Bitbucket git push are not available inside container

Use the crash-restart loop (Fix 4) for native setup. Docker workers require adding bind mounts for all 4 of the above before use.

---

## Phase 11 — Multi-Jira Batch Support

### Overview

Batch mode allows multiple Jira tickets to be processed in a single coordinated run. All tickets build context in parallel; a barrier worker fires test generation only after all (or enough) contexts are ready.

**Kafka topic flow for batch:**
```
workflow.requested (N tickets in parallel)
  → JiraWorker → RepoWorker → DiffWorker → QAWorker
  → context.ready
  → ContextBarrierWorker (barrier gate)
  → generation.requested (one per ready run)
  → ScaffoldWorker → JenkinsWorker → DeploymentWorker → MemoryWorker
```

Single-Jira runs (`batch_id=None`) skip ContextBarrierWorker entirely — they go directly from QAWorker to ScaffoldWorker via `generation.requested`.

---

### API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST /batch` | `BatchWorkflowRequest` body | Create batch; publishes N workflow.requested events |
| `GET /batch` | `?limit=20` | List recent batches |
| `GET /batch/{batch_id}` | — | Get batch + all child run statuses |
| `POST /batch/{batch_id}/retry` | — | Retry failed batch from scratch |

**`BatchWorkflowRequest` fields:**
- `jira_ids: list[str]` — 2–20 unique Jira IDs (validator normalises to uppercase, deduplicates)
- `service: Optional[str]` — override service for all tickets (usually `None`)
- `llm`, `full`, `skip_memory`, `max_repair_attempts`, `compile_gate_enabled`, `environment` — same as single-run
- `on_context_failure: str` — `"require_all"` (default) or `"best_effort"`
- `name: Optional[str]` — human label (e.g. "Sprint-42 batch")

---

### DB Schema

**`batch_runs`** (one row per batch):
- `batch_id`, `name`, `status`, `total_count`, `context_ready_count`
- `on_context_failure`, `config` (JSON string — stores all BatchWorkflowRequest settings)
- `started_at`, `updated_at`, `error`

**`batch_run_members`** (one row per Jira in the batch):
- `batch_id`, `run_id`, `jira_id`, `service`
- `context_status` — `pending` | `ready` | `failed`
- `generation_status` — `pending` | `running` | `completed` | `failed`

---

### ContextBarrierWorker (`workers/context_barrier_worker.py`)

- Subscribes to `qacopilot.context_ready`, publishes to `qacopilot.generation_requested`.
- `stage_name = "context_barrier"`, `group_key = "context_barrier"`.
- `process()` calls `db.try_advance_batch_to_generation(batch_id, run_id)`:
  - Marks this run's `context_status = 'ready'`, increments `context_ready_count`.
  - If all members ready → sets batch `status = 'generating'` → returns list of ready `run_id`s.
  - If pending members remain → returns `[]` (barrier still waiting).
- If `ready_run_ids` is empty → returns `{"skipped": True, "reason": "barrier_pending"}`.
- If all ready → returns `{"barrier_fired": True, "batch_id": ..., "fired_run_ids": [...]}`.

**Idempotency (`_fired_runs` set):**
- On Kafka re-delivery, BaseWorker's idempotency path calls `_emit(event, existing_artifact)` with the existing artifact, bypassing `process()`.
- `_fired_runs` tracks which `run_id`s fired generation in the current process. If `event.run_id` is NOT in `_fired_runs` at `_emit` time → suppress re-emission (ScaffoldWorker's own idempotency handles any true duplicates).
- Set entries are discarded after emission to prevent unbounded growth.

---

### CB-1 / CB-2 Fix — `full` flag stored and read from `batch_config`

**Problem:** `retry_batch` was hardcoding `full=True` instead of reading from the original batch config. This meant retried batches always ran in "full" mode regardless of the original request.

**Fix:** `batch_config` JSON stores `"full": req.full` at creation time. `retry_batch` reads it back with `batch_config.get("full", True)` and passes it to `publish_workflow_requested`. All other config fields (`llm`, `skip_memory`, `max_repair_attempts`, `compile_gate_enabled`, `environment`) are also round-tripped through `batch_config`.

---

### CB-4 Fix — Orphan cleanup on partial Kafka publish failure

**Problem:** If Kafka `produce()` fails after some members are already written to DB, the batch stays stuck in `context_building` forever — members have rows but no events will ever arrive.

**Fix:** In `POST /batch`, if `publisher.publish_workflow_requested()` returns `False` for any ticket:
1. All already-queued `run_id`s are updated to `status='failed'` with an abort message.
2. The batch row is updated to `status='failed'`.
3. A 503 is returned immediately; subsequent tickets are not attempted.
The caller can call `POST /batch/{batch_id}/retry` after the broker recovers.

---

### `on_context_failure` Policy

Controlled per-batch by `on_context_failure` field; stored in `batch_runs.on_context_failure` and re-read atomically by `db.try_handle_batch_member_failure()`.

| Policy | Behaviour when a context-phase run fails |
|--------|------------------------------------------|
| `require_all` (default) | Batch immediately → `failed`. No generation fired. |
| `best_effort` | Failed run is skipped. If remaining runs all succeed, generation fires for those. If ALL fail → batch → `failed`. |

Context-phase failures (jira/repo/diff/qa stages) go through `BaseWorker._handle_batch_context_failure()` → `db.try_handle_batch_member_failure()`. Generation-phase failures (scaffold/jenkins/deployment/memory) set `batch_run_members.generation_status='failed'` and don't affect siblings.

---

### Batch Status Lifecycle

```
context_building  ← initial state
     ↓  (all context_status = ready)
generating        ← ContextBarrierWorker fires
     ↓  (all generation_status = completed)
completed
     ↓  (any context or generation failure with require_all)
failed
```

`reset_batch_for_retry()` resets `batch_runs.status='context_building'`, zeroes `context_ready_count`, resets all `batch_run_members.context_status='pending'` and `generation_status='pending'`, clears per-run artifacts and DB events. Returns the member rows so `retry_batch` can re-publish `workflow.requested` for each.

---

## Phase 12 — Deep Reliability Audit Fixes (2026-05-15)

Full 16-phase audit of the QACopilot platform. Nine bugs fixed across core worker infrastructure, state management, and API surface.

---

### Fix 1 — `auto.offset.reset: "latest"` on crash-restart (`workers/base_worker.py`)

The `run()` outer restart loop re-created the Kafka consumer with `auto.offset.reset: "latest"`. Any message published while the worker was down was permanently lost — the consumer picked up from the **end** of the partition, not where it left off.

**Fix:** Changed to `"earliest"` in the crash-restart consumer config. Also added `"broker.address.family": "v4"` (consistent with initial consumer).

**Why:** With `"latest"`, a 30-second Kafka broker hiccup during active pipeline runs would silently drop all events queued during that window. Runs would stall with no error.

**How to apply:** Never use `auto.offset.reset: "latest"` for QACopilot workers. Idempotency guards (`load_artifact` check) absorb any duplicate redeliveries from `"earliest"`.

---

### Fix 2 — `time.sleep(delay)` blocks consumer thread during retry backoff (`workers/base_worker.py`)

`TransientError` handler called `time.sleep(delay)` with up to 60s before re-publishing. This blocked the consumer thread. Kafka's `max.poll.interval.ms` timer counts time between `poll()` calls — sleeping 60s + processing time could exhaust the window and trigger a consumer group rebalance (eviction + redelivery to another consumer).

**Fix:** Replaced `time.sleep(delay)` with a 1-second tick loop that calls `self._consumer.poll(0)` between sleeps:
```python
_deadline = time.monotonic() + delay
while time.monotonic() < _deadline:
    self._consumer.poll(0)  # resets max.poll.interval.ms timer
    _remaining = _deadline - time.monotonic()
    if _remaining > 0:
        time.sleep(min(1.0, _remaining))
```
`poll(0)` is non-blocking. Returned messages (if any) are not committed and will be redelivered — correct for at-least-once delivery.

**Why:** DiffWorker (LLM call ~90s + git ~60s = 150s processing) combined with 60s backoff = 210s total, approaching the 300s default limit. Under load, this caused Kafka to evict DiffWorker and redeliver messages to a sibling instance.

**How to apply:** Never use bare `time.sleep()` inside `_handle()` or `process()` for more than a few seconds. For long waits, use the tick-poll pattern.

---

### Fix 3 — DiffWorker missing `max.poll.interval.ms` override (`configs/kafka.yaml`)

DiffWorker had no explicit `consumer_properties` entry — it used Kafka's default 5-minute `max.poll.interval.ms`. Other slow workers (qa, scaffold, deployment) already had explicit overrides.

**Fix:** Added under `consumer_properties`:
```yaml
diff:
  max.poll.interval.ms: 600000    # 10 min
  session.timeout.ms: 60000
```

**How to apply:** Any worker whose `process()` makes LLM calls or git operations (>1 min typical) needs an explicit `max.poll.interval.ms` override in `kafka.yaml`. Check when adding new workers.

---

### Fix 4 — Dual-store status inconsistency (`core/run_state.py`)

`create_run()` in the file-layer wrote `"status": "running"` to `run_meta.json`. The SQLite `state.create_run()` wrote `"queued"`. The UI reads SQLite; the file-layer is read by housekeeping and run-state helpers. Until the JiraWorker started processing and called `db.update_run(status="running")`, the two stores disagreed.

**Fix:** Changed `run_state.create_run()` to write `"status": "queued"` — matches SQLite initial state.

---

### Fix 5 — Non-atomic `_write_json()` (`core/run_state.py`)

`_write_json()` called `path.write_text()` directly. A crash or OOM mid-write left a partial JSON file that could not be read back, causing `load_artifact()` to crash on the corrupt file.

**Fix:** Atomic write via temp file + rename:
```python
tmp = path.with_suffix(".tmp")
tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
tmp.replace(path)
```
`Path.replace()` maps to `rename()` syscall on POSIX (atomic) and on Windows Python 3.3+.

---

### Fix 6 — `_fired_runs` memory leak in ContextBarrierWorker (`workers/context_barrier_worker.py`)

`process()` added `event.run_id` to `_fired_runs`. `_emit()` called `discard()` after the idempotency check. If any exception occurred between `process()` returning and `_emit()` being called (e.g., `save_artifact()` crash → DLQ path), `_emit()` was never called and the entry leaked forever.

**Fix:** Moved `discard()` to the very start of `_emit()`, before the idempotency check, using a local flag:
```python
fired_by_process = event.run_id in self._fired_runs
self._fired_runs.discard(event.run_id)  # always clean up
if not fired_by_process:
    return  # idempotency re-entry
```
This guarantees cleanup whenever `_emit()` is entered, regardless of the path that triggered it.

---

### Fix 7 — Batch abort leaves orphaned FS run directories (`orchestrator/app.py`)

`POST /batch` Kafka publish failure path called `db.update_run(status="failed")` for previously-queued runs but did NOT call `delete_run_directory()`. `outputs/runs/<run_id>/` directories were left on disk. Also: the current `run_id` (the one that failed) was NOT failed in the DB — it stayed as `"queued"` with a `"failed"` batch.

**Fix:** Added `delete_run_directory()` for every already-queued run AND the current `run_id`. Added `db.update_run(run_id, status="failed", error=...)` for the current run.

---

### Fix 8 — Silent base-branch fallback in RepoWorker (`workers/repo_worker.py`)

When a feature branch didn't exist remotely, RepoWorker fell back to checking out `base_branch` and returned `skipped: False`. DiffWorker then ran `git diff base_branch..base_branch` → empty diff. QAWorker generated a QA plan from Jira description only, with no code context. No error was surfaced — the run completed with shallow test cases and no indication why.

**Fix:** Feature-branch-not-found now returns `skipped: True` with a descriptive reason. DiffWorker sees `skipped: True` → emits empty diff → QAWorker logs a visible WARNING about no code context. Run event log shows `repo: skipped` so the operator knows.

**Why:** Silent base-branch fallback was worse than an explicit skip — it consumed LLM tokens generating a diff summary of nothing and produced misleadingly shallow tests.

**How to apply:** If a service repo is not cloned yet, RepoWorker auto-clones. If the feature branch truly doesn't exist on remote after cloning, it's a `skipped` (not a transient error).

---

### Fix 9 — No force-delete for runs stuck in "running" (`orchestrator/app.py`)

`DELETE /workflow/{run_id}` blocked deletion of runs with `status == "running"`. If a Kafka broker died, all active runs stayed permanently in "running" with no way to clean them up short of direct DB manipulation.

**Fix:** Added `?force=true` query parameter that bypasses the running guard:
```
DELETE /workflow/{run_id}?force=true
```
Requires `QACOPILOT_ORCHESTRATOR_API_KEY` auth (same as normal delete). Logs a warning with the forced deletion context.

**How to apply:** Use `?force=true` only when Kafka is confirmed dead and the run has no live worker. Using it on a genuinely running run risks leaving zombie Kafka consumers that will re-update the DB after deletion.

---

### Housekeeping — diff file cleanup already implemented

`core/housekeeping.py` already has `_run_diff_cleanup()` (line 100) that purges `outputs/diffs/full_diff_*.txt` files older than `DIFF_RETENTION_DAYS` (default 7, overridable via env var). Called every 12 housekeeping ticks (~1 hour at default 5-min tick). No action needed.

---

### Skills / Provider System — Bugs Fixed in Same Session

These were fixed in the Cursor-based implementation review (same date, earlier context):

- **`PROVIDERS_ROOT` duplicated** — `provider_matcher.py` redefined the root path independently from `skill_loader.py`. Fixed: `from .skill_loader import providers_root as PROVIDERS_ROOT`.
- **`_all_specs_by_id()` indexed `_base.yaml`** — Added `if path.name.startswith("_"): continue` to exclude shared base overlays from the ID index.
- **`invalidate_provider_cache` missing from exports** — Added to `skills/__init__.py` imports and `__all__`.
- **`nb_paymode_bankresponse_param` over-broad tokens** — `applies_when_tokens_any` had generic tokens (`params.put`, `PAYMENTMODE`) that fired for any test using those strings. Replaced with BankResponse-specific API tokens.
- **CLI `examples` command missing `changed_files`** — `mine_test_examples(changed_files=None)` was always called. Fixed to parse `+++ b/*.java` from the diff file and pass the result.

**How to apply:** When adding provider YAML files, never redefine `providers_root` — always import from `skill_loader`. Always add `id:` field — files without it are silently skipped.

---

## Phase 13 — PR-First Change Analysis Strategy (2026-05-15)

### Architecture overview

DiffWorker now prefers Bitbucket/GitHub PR semantic data over raw git diff when PR data is sufficiently complete. The pipeline produces a `ChangeContext` object that flows through DiffWorker → QAWorker → ContextTestAgent → PromptBuilder.

**Decision routing (`core/pr_sufficiency.py`):**
- `score ≥ 0.65` → `pr_analysis`: PR data used exclusively, git diff skipped
- `score ≥ 0.40` → `hybrid`: PR data + git diff merged
- `score < 0.40` → `git_diff`: existing pure git path (backward compat)
- Forced 0: DECLINED state, empty changed_files, 403/timeout on fetch

---

### New files

**`core/pr_reader.py`:**
- `PRCoordinates(platform, host, project, repo, pr_id, api_base)` — parsed from URL
- `parse_pr_url()` — regex matching Bitbucket Server (`/projects/*/repos/*/pull-requests/`), Bitbucket Cloud (`bitbucket.org`), GitHub (`github.com/*/pull/`)
- `ReviewComment(author, text, resolved, file_path, line_number)` — structured reviewer data
- `PRData` — full PR struct with backward-compat properties (`.changed_files`, `.commits`, `.comments`, `.diff`)
- `PRReader` — fetches via `_fetch_bitbucket_server()`, `_fetch_bitbucket_cloud()`, `_fetch_github()` (stubs)
- `_PR_SEMAPHORE = threading.BoundedSemaphore(3)` — caps parallel PR API bursts
- `_TIMEOUT = 10` per call; all non-fatal (degrade confidence, never block)

**`core/pr_sufficiency.py`:**
- Signal weights: `fetch_succeeded +0.15`, `changed_files_present +0.25`, `full_diff_present +0.25`, `state_merged +0.10`, `state_open +0.05`, `description_present +0.08`, `reviewer_comments +0.05`, `commit_messages_nontrivial +0.04`, `scoped_change +0.03`
- Penalties: `no_diff_not_merged −0.20`, `mega_pr −0.10`, `config_only −0.15`
- `score_or_fallback(pr, fetch_error) -> ConfidenceResult` — entry point, handles None/error

**`core/change_context.py`:**
- `ChangeSource = Literal["pr_analysis", "hybrid", "git_diff", "jira_only"]`
- `ChangeContext` dataclass with all PR fields + git fields
- Factories: `from_pr()`, `from_git()`, `from_hybrid()`, `jira_only()`
- `to_diff_payload()` — backward-compat dict plus `unresolved_comment_count`, `fallback_reason`

---

### Modified files

**`workers/diff_worker.py`:** Full PR-first decision layer. `change_ctx.summary = resp.text` set before `to_diff_payload()`. Passes `event.jira_id` and `service` into all factories.

**`core/prompt_builder.py`:** Added `_change_context_section(diff_context)` method (separate from `_diff_section()`). Only renders when `source in ("pr_analysis", "hybrid")` and `pr_url` present. Shows: title, state, author, PR description (≤1200 chars), reviewer comments (≤5), unresolved warning.

**`agents/context_test_agent.py`:** `analyze()` extended with optional PR kwargs (`source`, `confidence`, `pr_url`, `pr_title`, `pr_description`, `pr_state`, `pr_author`, `pr_merged_at`, `reviewer_comments`, `unresolved_comment_count`, `fallback_reason`) — all with defaults for backward compat. Forwarded into `diff_context` dict for PromptBuilder.

**`workers/qa_worker.py`:** `ctx_agent.analyze()` call extended to forward all ChangeContext fields from `diff_payload` (`source`, `confidence`, `pr_url`, `pr_title`, `pr_description`, `pr_state`, `pr_author`, `pr_merged_at`, `reviewer_comments`, `unresolved_comment_count`, `fallback_reason`).

**`orchestrator/runner.py`:** Stage 2 mirrors DiffWorker PR-first path exactly (loads `jira_art`, calls `PRReader`, `score_or_fallback`, routes to `ChangeContext` factories).

**`core/bitbucket_client.py`:** Added `get_bitbucket_coords_for_service(service) -> list` returning deduplicated `(workspace, repo)` pairs (explicit fields first, then parsed from `clone_url`). Added `find_pr_url_for_service_branch(service, branch)` — tries all candidate workspaces. Used by `jira_worker.py` for branch-to-PR reverse lookup when Jira dev-status returns nothing.

---

### Critical invariants

- `_diff_section()` was NOT modified — PR context lives exclusively in `_change_context_section()`.
- `to_diff_payload()` must always include backward-compat keys (`stat`, `changed_files`, `commit_log`, `base_branch`, `summary`, `skipped`) so DiffWorker → QAWorker payload contract is preserved.
- `_PR_SEMAPHORE` prevents API burst; never bypass it (no `asyncio.gather` without it).
- Multi-workspace order matters: `workspace` field first (dev workspace), clone-url workspace second. `find_pr_url_for_service_branch()` tries all candidates in order, stops at first hit.

**How to apply:** When adding a new code-intel source (e.g., GitHub PRs), implement `_fetch_github()` in `pr_reader.py`, update `parse_pr_url()` patterns, and add appropriate signals in `pr_sufficiency.py`. Do not modify `_diff_section()` or `to_diff_payload()` key names.

---

## Phase 13-F — UI + Observability (2026-05-15)

**What was done (all additive — no backend changes needed):**

1. **`GET /workflow/{run_id}/artifacts` response** — `source`, `confidence`, `pr_title`, `fallback_reason` fields are already present in the diff artifact payload via `to_diff_payload()`. Docs updated to reflect these as stable fields.

2. **React diff stage card** — Now shows `source`, `confidence`, `pr_title`, and `fallback_reason` alongside the existing diff stat. Fields are additive (old runs without them gracefully show nothing).

3. **Run timeline** — Added **Change Source badge** (`pr_analysis` / `hybrid` / `git_diff` / `jira_only`) and **Confidence bar** (0–100%) to the diff stage entry in the run timeline component.

**How to apply:** These fields come from `diff` artifact JSON. If a new ChangeSource value is added in `change_context.py`, add a corresponding badge colour in the UI. Confidence bar max is always 1.0 — no scaling needed.

---

## Phase 14 — Enterprise Hardening (Fix Groups C–K) (2026-05-16)

Full audit and hardening pass across the orchestrator pipeline. Nine fix groups (C–K) across 11 files.

---

### Fix Group C — Jenkins TimeoutError → Failure (not Skipped)

**File:** `workers/jenkins_worker.py`

`JenkinsWorker.process()` caught `TimeoutError` and returned `{"skipped": True}`. `BaseWorker._emit()` treats skipped runs as completed → run stayed in "completed" state after a pipeline timeout.

**Fix:** `TimeoutError` now returns `{"skipped": False, "success": False, "status": "TIMEOUT", "error": "..."}`. `_emit()` marks the run **failed**. `ManualDeploymentWorker` also gained an explicit `except TimeoutError` to prevent re-trying (which would start a second parallel Jenkins pipeline).

**Critical invariant:** Jenkins `TimeoutError` is always terminal — never `TransientError`. Two Jenkins pipelines running in parallel to the same environment corrupt state.

---

### Fix Group E — PRReader Resilience + Scoring Correctness

**Files:** `core/pr_reader.py`, `core/pr_sufficiency.py`, `core/change_context.py`, `core/prompt_builder.py`

**E1 — PRReader retry loop:** `read()` now retries once (3s backoff) on `Timeout`, `ConnectionError`, HTTP 429/503 before propagating.

**E2 — Case-insensitive state comparison:** `pr_sufficiency.score()` now calls `pr.state.upper()` once and compares against uppercase literals (`"OPEN"`, `"MERGED"`, `"DECLINED"`). Bitbucket Server and Cloud return different cases — unguarded comparison caused wrong decisions.

**E3 — Bitbucket Cloud `reviewer_comments_resolved_unknown` flag:** Cloud API doesn't expose resolved status per reviewer comment. `PRData` and `ChangeContext` now carry `reviewer_comments_resolved_unknown: bool`. `PromptBuilder._change_context_section()` renders a note `(*) Bitbucket Cloud — resolved status unavailable` when True.

---

### Fix Group F — Observability Improvements

**Files:** `core/prompt_builder.py`, `core/service_skill.py`, `core/context_loader.py`

**F1 — Diff truncation log:** `_diff_section()` logs INFO with original vs truncated char count when budget is exceeded.

**F2 — Missing cookbook/flows WARNING:** `service_skill.py _read()` now logs at WARNING (not DEBUG) when `cookbook.md` or `flows.md` is absent for a service.

**F3 — Example mining top-5 DEBUG log:** `context_loader.mine_test_examples()` logs DEBUG with top-5 `(filename, score)` pairs after ranking, enabling inspection of which examples are being selected.

---

### Fix Group G — Batch State Machine Gaps

**Files:** `orchestrator/state.py`, `orchestrator/dlq_consumer.py`

**G1 — Stale batch cleanup propagates to `workflow_runs`:** `fail_stale_batches()` and `fail_stale_generating_batches()` now `UPDATE workflow_runs SET status='failed'` within the same transaction as the batch update. Previously, individual run rows stayed "running" forever even after the batch timed out.

**G2 — DLQ dedup key is `event.event_id`:** `DLQConsumer._handle()` now sets `dlq_id = event.event_id` (was `str(uuid.uuid4())`). `INSERT OR IGNORE` is idempotent on crash+restart — same Kafka redelivery produces same event_id, so the second INSERT is silently ignored.

**G3 — DLQ blocks context barrier:** After `add_dlq_event()`, DLQConsumer calls `db.fail_batch_member_for_run(event.run_id)`. New helper in `state.py` looks up `batch_id` from `batch_run_members` and delegates to `try_handle_batch_member_failure()`. Without this, the context barrier would hang for 2h waiting for a DLQ'd member's context_status to leave 'pending'.

---

### Fix Group H — Concurrency + Logging Safety

**Files:** `core/git_client.py`, `agents/repo_agent.py`

**H1 — Worktree TOCTOU race:** `GitClient.for_service()` catches `RuntimeError` from `add_worktree()`, checks if `worktree_path.exists()` (race winner created it), and reuses silently. Only re-raises if the path still doesn't exist (genuine error). Without this, two workers racing for the same worktree would crash one of them.

**H2 — `typer.echo()` removed from daemon thread:** `repo_agent.sync()` imported and called `typer.echo()` in a daemon thread context. Replaced with `logger.warning()`. `typer.echo()` is a CLI output function — using it in a background thread causes stderr corruption and is not thread-safe.

---

### Fix Group I — LLM Timeout + Memory File Safety

**Files:** `workers/diff_worker.py`, `workers/memory_worker.py`

**I1 — DiffWorker LLM timeout:** `llm.complete(prompt)` runs inside `concurrent.futures.ThreadPoolExecutor` with `result(timeout=120)`. `TimeoutError` → `TransientError` (Kafka consumer loop keeps polling). `TransientError` is re-raised as-is; all other exceptions wrapped in `TransientError`. Without this, a stalled LLM call blocks the consumer thread indefinitely and Kafka eventually evicts the consumer group.

**I2 — Memory filelock + unconditional `complete_run()`:**
- Filelock timeout increased 120s → 300s (memory updates with large LLM context can take 2–4 min).
- `_on_stage_done()` now calls `complete_run()` unconditionally after `try_complete_run()` — even when `try_complete_run()` returns `False` (run already terminal). Ensures file-layer `run_meta.json` always syncs with DB regardless of race outcome.

---

### Fix Group J — Data Integrity

**Files:** `events/schema.py`, `orchestrator/dlq_consumer.py`

**J1 — `from_json()` required field validation:** Before constructing the dataclass, `from_json()` raises `ValueError` if `run_id`, `jira_id`, or `event_type` are absent or empty. Previously, a missing `run_id` silently generated a new UUID — all run correlation (artifacts, DB state, DLQ) would be broken for that event.

**J2 — DLQ requeue increments `retry_count`:** `requeue_event()` now sets `event.retry_count = (event.retry_count or 0) + 1` instead of resetting to 0. Resetting to 0 allowed an infinite cycle: auto-retry → DLQ → auto-retry → … because the worker's max-retry budget was always reset to fresh on each requeue. Incrementing lets `BaseWorker` exhaust its configured budget and stop retrying.

---

### Fix Group K — Scaffold PR Idempotency

**Files:** `agents/scaffold_agent.py`, `core/bitbucket_client.py`

**K1 — Pre-check for existing open PR before commit/push:**

On Kafka re-delivery of `scaffold_done`, `_commit_push_pr()` would re-run git commit + push + `create_pr()`, potentially creating a duplicate PR (if the first run succeeded). The existing HTTP 409 handling in `_create_cloud_pr` / `_create_server_pr` returns the existing URL from the API, but only after the wasted commit+push.

**Fix — two-part:**

1. **`bitbucket_client.py`** — Added `_lookup_server_pr_by_branch()` (Bitbucket Server REST API: `GET /rest/api/1.0/projects/{P}/repos/{R}/pull-requests?direction=OUTGOING&at=refs/heads/{branch}&state=OPEN`). Added `find_open_pr_for_branch(remote_url, branch)` — parses remote URL to dispatch Cloud (`lookup_pr_by_branch` with `states=("OPEN",)`) vs Server lookup. Credential-loading wrapper; returns `None` on any lookup failure (non-fatal, 409 guard is the backstop).

2. **`scaffold_agent.py _commit_push_pr()`** — Before the commit block, calls `find_open_pr_for_branch(remote_url, branch)`. If an open PR exists → returns `(existing_url, None)` immediately, no git operations. Lookup failure is `DEBUG`-logged and falls through to the normal path.

**How to apply:** The pre-check uses Cloud lookup only. GitHub PRs and Bitbucket Server PRs in merged/declined state are not checked pre-commit — the 409 handler in `create_pr()` covers those. If GitHub PR support is added to `find_open_pr_for_branch`, add a `_lookup_github_pr_by_branch()` function following the same pattern.

---

## Phase 15 — Token Efficiency + UI Visibility (2026-05-17)

Eight layered optimizations to reduce LLM token consumption, plus two infra fixes.

---

### P-OPT-1 — Class-level batch generation (`agents/test_impl_agent.py`)

`_generate_class_batch()` sends all methods of one class in a single LLM call. Delimiter format:
```
// ===BEGIN:MethodName===
<method>
// ===END:MethodName===
```
`_parse_batch_response()` extracts per-method blocks, runs forbidden-token + code-validation checks, returns `{method_name: src | None}`. Methods that fail validation return `None` — caller falls back to per-method generation for them.

**Activation:** `len(class_cases) > 1 and not compile_error` in `generate_implementations()`. Repair passes always fall back to per-method (error context is method-specific).

**Why:** Single biggest token reduction — N methods in one class = N-1 fewer full static-context transmissions per class.

**How to apply:** When editing `_generate_class_batch()`, keep the delimiter regex in `_parse_batch_response()` in sync (`// ===BEGIN:(\w+)===`). Do not activate batch for repair passes — repair error context is method-specific and must not be shared.

---

### P-OPT-2 — Shared `ImplPromptPrefix` across repair passes (`agents/scaffold_agent.py`, `agents/test_impl_agent.py`)

`generate_implementations()` accepts `prefix: Optional[ImplPromptPrefix] = None`. When provided, skips `build_impl_prompt_prefix()` and reads `api_tier` from the prefix object.

In `_run_compile_gate()`, `repair_prefix` is built ONCE before the while loop and passed to every `generate_implementations()` call in the loop.

**Why:** Without this, each repair iteration re-read cookbook, mined examples, loaded Java sources — rebuilding identical context 2–3× per ticket.

**How to apply:** Always pass `prefix=repair_prefix` in the repair loop. Never pass it for the INITIAL generation (first generate_implementations call in `ScaffoldAgent.run()`) — that call should let the P-OPT-8 cache handle it.

---

### P-OPT-3 — Targeted repair: strip only failing methods (`agents/scaffold_agent.py`)

In `_run_compile_gate()` repair loop:
```python
failing_method_names = {tc.method_name for tc in repair_cases}
for gf in result.java_files:
    if gf.methods_added > 0 and gf.path.exists():
        strip_methods_for_repair(gf.path, failing_method_names)
```
Previously, new files were deleted (`gf.path.unlink()`) and all their methods regenerated. Now only failing methods are stripped; passing methods in the same class are preserved.

**Why:** Deleting a new file regenerated 3–5 passing methods alongside 1–2 failing ones — pure waste.

**How to apply:** Never add back `if gf.is_new: gf.path.unlink()`. The strip approach works for both new and append files.

---

### P-OPT-5 — Spec pre-checks before LLM call (`agents/test_impl_agent.py`)

Before each LLM call, warns (non-blocking) when:
1. Spec text (precondition + steps + assertion + api_under_test) contains a forbidden token
2. `api_under_test` is not in the skill index

`_api_names` set is built once per `generate_implementations()` call from `java_api_index()`.

**Why:** Forbidden tokens in spec text are almost always copied verbatim into generated code, causing near-certain stub fallback. Early warning lets operators fix the QA plan before wasting LLM calls.

---

### P-OPT-6 — Scoped compile error context per method (`agents/test_impl_agent.py`)

`_subset_error_for_method(compile_error, method_name)` returns only lines that mention the method + 2-line context window. Falls back to full tail when no method-specific lines found (e.g. import errors). Caps output at `REPAIR_COMPILE_ERROR_TAIL_CHARS`.

Used in `_generate_one()` repair block: `scoped_error = _subset_error_for_method(compile_error, tc.method_name)`.

**Why:** A 4-class file generates 4 sets of errors. Sending all errors for every method repair wastes 60–80% of repair prompt budget on irrelevant noise.

---

### P-OPT-7 — Token budget warnings (`core/token_tracker.py`)

Thresholds per stage:
- `_WARN_INPUT_THRESHOLD = 50_000` → `logger.warning` (once per stage, flag `_warned`)
- `_ERROR_INPUT_THRESHOLD = 150_000` → `logger.error` (once per stage, flag `_errored`)

Flags reset in `start()`, checked in `record()`. Never blocks generation.

---

### P-OPT-8 — In-process `ImplPromptPrefix` cache (`core/impl_prompt_prefix.py`)

```python
_PREFIX_CACHE: dict = {}   # {key: {"prefix": ImplPromptPrefix, "ts": float}}
_PREFIX_CACHE_TTL = 300    # seconds
```

Cache key: `f"{service}:{tier}:{md5(diff[:200] + '|' + sorted_files)[:8]}"` — includes diff fingerprint so different diffs always get fresh context.

Bypassed when `compile_error` is set (repair prefixes are error-specific, must not be cached).

Eviction: oldest entry removed when cache exceeds 20 entries.

**Stale import note:** `import json`, `asdict`, and `from pathlib import Path` were present but unused (leftover from a discarded disk-cache design). Removed 2026-05-17.

---

### Direct-mode UI visibility (`commands/run.py`)

**Problem:** `_run_direct()` created runs in the filesystem (`run_state.create_run()`) but NOT in SQLite. UI reads SQLite exclusively → direct-mode runs were invisible.

**Fix:** Added `_db_sync(run_id, **kwargs)` helper (never raises) and explicit `_odb.create_run()` + `_odb.update_run(status="running", current_stage="jira")` at pipeline start. Every stage transition, failure, and completion mirrors to SQLite via `_db_sync()`.

**How to apply:** Any new stage added to `_run_direct()` must call `_db_sync(run_id, current_stage="<stage>")` at entry and `_db_sync(run_id, status="failed", ...)` on failure.

---

### Vite IPv4 proxy fix (`frontend/vite.config.ts`)

Changed all proxy targets from `http://localhost:8000` → `http://127.0.0.1:8000`.

**Why:** On macOS, Node.js resolves `localhost` to `::1` (IPv6). The FastAPI server binds `127.0.0.1` (IPv4). `ECONNREFUSED ::1:8000` appeared as "Offline" badge in the UI.

Added missing `/batch` proxy route for batch API endpoints.

**How to apply:** Never use `localhost` in Vite proxy targets — always `127.0.0.1`.

---

## Phases 2–5 — Retrieval-Augmented Generation (RAG) Platform (2026-05-18)

Full retrieval-first, retrieval-grounded, low-hallucination platform built across 4 phases.

### Phase 2 — Retrieval-Grounded Context

**`retrieval/context_assembler.py`:** `RetrievedContext` dataclass + `RetrievalContextAssembler` class. `assemble()` calls `retriever.assemble_retrieval_context()` in parallel (5 threads), budget-caps each section (cookbook 2000 tok, java_api 1500 tok, examples 1500 tok), sets `fallback_used=True` when ES empty. `format_*_section()` methods emit prompt-ready text.

**`core/impl_prompt_prefix.py`:** Phase 2 retrieval block fires before file-based fallbacks. Populates `cookbook_block`, `java_api_sources`, `examples` from retrieval; only file-loads what retrieval left empty. `ImplPromptPrefix` gains `retrieval_chunk_count: int` and `retrieval_avg_compile_weight: float`.

**`core/prompt_builder.py`:** `build_retrieval_grounded_prompt()` — uses retrieval context for cookbook + forbidden section; falls back to `build()` when retrieval disabled or empty.

**`agents/context_test_agent.py`:** Wraps `build()` with retrieval-grounded path when `RetrievalConfig.is_enabled()`.

---

### Phase 3 — Coverage Graph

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

### Phase 4 — Self-Improving Retrieval

**`retrieval/learned_indexer.py`:** Three fire-and-forget async indexers: `index_forbidden_candidate_async()`, `index_cookbook_patch_async()`, `index_overlay_additions_async()`. Non-canonical learned chunks use `compile_success_weight=0.30` (canonical ≥ 0.50).

**`retrieval/retriever.py`:** Removed `_term_filter("canonical", True)` filter — non-canonical chunks included in retrieval; `compile_success_weight sort` keeps canonical first. Added `_sparse_log` tracker + `get_sparse_services(threshold)`.

**`llm/router.py`:** `get_provider_with_retrieval_signal()` — downgrades tier when `chunk_count ≥ 4 and avg_weight > 0.65` (heavy→medium, medium→light). Never upgrades.

**`agents/test_impl_agent.py`:** Uses `get_provider_with_retrieval_signal()` for model selection.

**`skill_learning/*`:** `skill_forbidden_learner`, `skill_cookbook_patcher`, `skill_patch_proposer` each call async indexers after writing outputs.

**`orchestrator/app.py`:** `/retrieval/stats` adds `coverage_graph` index size + `sparse_services`.

---

### Phase 5 — Pre-fetch Cache + 4-Level Compile Repair (2026-05-18)

**`retrieval/prefetch_cache.py`** (new):
- Process-level in-memory cache: `(service, md5(query[:600])[:12])` → `(RetrievedContext, timestamp)`.
- TTL 600s, max 100 entries (oldest evicted).
- `put(service, query_text, ctx)`, `get(service, query_text)`, `stats()`.

**`workers/retrieval_enrichment_worker.py`** (new):
- `topic_in = get_topic("diff_done")`, separate consumer group `"retrieval_enrichment"`.
- `topic_out = get_topic("retrieval_metrics")` (observability only, no downstream consumers).
- `stage_name = "retrieval_enrichment"`.
- `process()`: extracts service + diff text from payload, calls `RetrievalContextAssembler.assemble()` with 2s timeout, stores result in `prefetch_cache`. Returns metrics dict.
- Optional — pipeline works identically without it; QAWorker/ScaffoldWorker fall back to inline retrieval.

**`retrieval/context_assembler.py`** (modified):
- `assemble()` checks `prefetch_cache.get(service, query_text)` BEFORE ES query (skipped when `compile_errors` set — repair contexts must not be reused).

**`configs/kafka.yaml`** (modified):
- Added `retrieval_enrichment: "retrieval-enrichment-workers"` under `consumer_groups`.

**`commands/workers_cmd.py`** (modified):
- `"retrieval"` → `RetrievalEnrichmentWorker` added to `_WORKER_MAP` and `list_workers` topic_map.

**`agents/scaffold_agent.py`** — 4-level compile repair:
- Cap raised: `min(max(0, max_repair_attempts), 4)` (was 2).
- `_LLM_REPAIR_CAP = 2` constant controls LLM phase.
- **Level 1-2** (repair_iter ≤ 2): existing LLM targeted-method repair, unchanged.
- **Level 3** (repair_iter == 3): `_attempt_import_injection()` — extracts unknown class symbols from error text, queries ES java_api_chunks for fully-qualified names, injects missing `import` statements into affected files. No LLM.
- **Level 4** (repair_iter == 4): `_attempt_stub_fallback()` — strips failing method bodies, writes compile-safe `throw new UnsupportedOperationException()` stubs via `generate_java(cases, impl_map=None)`. Always compiles. Sets `result.repair_fallback = "stub_fallback_L4"`.
- LLM cycling detection now skips to L3 (`repair_iter = _LLM_REPAIR_CAP; continue`) instead of `break`.
- Added module-level `logger = logging.getLogger(__name__)` to scaffold_agent.py.
- Helper functions: `_inject_java_imports(path, fq_imports)`, `_attempt_import_injection(result, service)`, `_attempt_stub_fallback(result, repair_cases, ticket_id)`.

**`orchestrator/app.py`** (modified):
- `/retrieval/stats` now includes `prefetch_cache` dict from `prefetch_cache.stats()`.

**Critical invariants:**
- `retrieval_enrichment` consumer group must be separate from `qa` — they both consume `diff.done` but must have independent offsets.
- Prefetch cache key uses `query_text[:600]` — same truncation as `impl_prompt_prefix.py`.
- L3 import injection is a no-op when ES is disabled or returns no `imports_required` fields.
- L4 stub fallback always sets `repair_fallback = "stub_fallback_L4"` so metrics can track it.
- **RESOLVED (verified 2026-06-23):** `ScaffoldWorker` in `workers/scaffold_worker.py:24` now caps at `min(..., 4)`, matching `scaffold_agent.py:660`'s internal hard cap. L3/L4 are reachable end-to-end via Kafka.

**CLI-vs-API repair-cap asymmetry (still true, not a bug — by design, verify before changing):**
- CLI `python main.py run --max-repair-attempts` (`commands/run.py:44-49`) is hard-clamped `min=0, max=2` by typer — L3/L4 (import-injection, stub fallback) are unreachable from this entry point.
- HTTP `/workflow` and `/batch` (`orchestrator/app.py:79,91`) accept `ge=0, le=4` — UI and batch runs can reach all 4 levels.
- If parity is ever wanted, raise the CLI typer `max=2` to `max=4` in `commands/run.py`. Until then, the CLI path is intentionally more conservative than the API path.
