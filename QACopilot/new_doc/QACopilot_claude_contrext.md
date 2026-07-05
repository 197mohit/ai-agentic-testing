# QACopilot — Complete Project Context (Source-Code-Verified Audit)

Audit date: 2026-06-23. Method: source-code-only forensic trace. No documentation, README, CLAUDE.md, PROJECT_CONTEXT.md, or comments trusted as evidence unless verified against actual implementation. Items without code evidence are marked UNKNOWN.

**Correction pass — 2026-06-29:** re-verified against current source. The original audit's worker count (21) was wrong — `commands/workers_cmd.py::_WORKER_MAP` has exactly **17** entries; corrected in all 3 places below. Agent count (14) was correct, unchanged. Added: embedding model migration (Jina code-embeddings, 768-dim, replacing MiniLM), Golden Test reviewer-identity audit trail, and housekeeping daemon detail (worktree + batch-timeout cleanup, beyond the diff-TTL cleanup already noted in §12).

---

## 1. Repository Structure Report

`main.py` (root, 19 lines) — only sets `sys.path`/`PYTHONPATH` to `platform/`, delegates to `qacopilot.cli.app`. All logic lives under `platform/qacopilot/`.

- **`platform/qacopilot/agents/`** — 14 stage classes (Jira, Repo, PR, QA, ContextTest, Scaffold, Jenkins, DeploymentVerification, Memory, Coverage, Allure, ApiWrapper, TestImpl, Context). All real, all imported by workers/CLI/runner — no dead agent classes.
- **`platform/qacopilot/commands/`** — one file per Typer CLI subcommand.
- **`platform/qacopilot/core/`** — 41-file shared infra layer (jira client, kafka config, run state, prompt builder, service-skill loader, etc.)
- **`platform/qacopilot/orchestrator/`** — FastAPI server package (`app.py`, `runner.py`, `publisher.py`, `dlq_consumer.py`, `state.py`). `runs.db` here is a stale 0-byte leftover; live DB is `outputs/qacopilot.db`.
- **`platform/qacopilot/workers/`** — 17 Kafka consumer classes, one per pipeline stage, subclassing `BaseWorker` (canonical registry: `commands/workers_cmd.py::_WORKER_MAP`).
- **`orchestrator/`** (root-level, name collision with above, separate subsystem) — `poller.py` (60s JQL poll loop), `poller_jira_helper.py`, `automate.py` (per-ticket subprocess driver), `poller_state.json`.
- **`frontend/`** — real Vite+React18+TS SPA, served at `/ui` by the FastAPI app.
- **`knowledge/`**, **`skills/`** (root data dirs), **`memory/`** (flat per-service `.md` files) — all confirmed read at runtime.
- **`configs/`** — all YAML files confirmed live (kafka, llm, llm-routing, jenkins, services, k8s, business_flows, etc).
- **`outputs/`** — runtime artifact store (runs/, diffs/, qa_plans/, context_test/, codion_pending/, qacopilot.db, metrics.csv).

**Dead/unused:**
- `templates/` (root) — full starter-kit copy of the entire repo (own main.py/orchestrator/platform/frontend). Zero runtime references anywhere in live code. Dockerfile copies it into the image as a static asset only — nothing executes it.
- `orchestrator/_jenkins_pipeline_run.py` — references a sibling `JenkinsMCP/jenkins-agent` path that doesn't exist in this checkout; no caller anywhere. Orphaned.
- `platform/qacopilot/orchestrator/runs.db` — 0-byte stale file.

---

## 2. Runtime Entry Point Report

1. `main.py` → `qacopilot.cli.app` (Typer) — CLI entry.
2. `python main.py serve` → `commands/serve.py` → `uvicorn.run("qacopilot.orchestrator.app:app", ...)` — FastAPI server, must run continuously for Kafka/HTTP routing to work.
3. `python main.py workers start [--worker NAME]` → `commands/workers_cmd.py` — refuses to start unless Kafka enabled; spawns 17 worker threads, each `BaseWorker.run()` polling its Kafka topic(s).
4. `python main.py run <ticket> [--full]` → one-shot CLI; tries orchestrator HTTP first, else falls back to in-process `_run_direct()`.
5. `orchestrator/poller.py` — standalone daemon, 60s poll loop, launches `automate.py <TICKET>` as OS subprocess (max 1 concurrent). **No Kafka at this layer.**
6. `orchestrator/automate.py <ticket>` — one-shot: Jira pre-transition → blocking subprocess `main.py run <ticket> --full` → reads back artifacts → Jira post-transition.
7. Docker: `kafka` (apache/kafka 3.7.0 KRaft), `elasticsearch` 8.13.0, `orchestrator` container (`main.py serve`), `workers` container (`main.py workers start`).
8. No Flask app, no other Kafka launcher, no custom frontend server script.
9. UNKNOWN: whether the orchestrator/worker processes are actually live in this environment right now — determines Kafka-vs-direct routing at request time, undeterminable from source alone.

---

## 3. E2E Execution Flow

Two independent trigger paths; pipeline execution itself is **conditionally Kafka-driven**.

**Outer trigger (poller.py)** — pure 60s poll loop, zero Kafka: finds qualifying Jira tickets via subprocess JQL helper → spawns `automate.py <TICKET>` subprocess → that shells out (blocking) to `main.py run <ticket> --full --max-repair-attempts 2` → reads `outputs/runs/<id>/{jira,scaffold}.json` for summary → Jira post-transition subprocesses.

**Inner pipeline (`main.py run`)** branches:
- **Direct mode** (`_run_direct()`, `run.py:392`): synchronous in-process. `JiraAgent.fetch` → `PRAgent.generate_diff` (LLM diff summary) → `ContextTestAgent.analyze` (full mode) or `QAAgent.plan` → `run_scaffold_stage_from_qa_payload()` (full mode only) → `MemoryAgent.update`. **Stops after memory — no Jenkins/deployment/regression in this path, confirmed absent from function body, explicit warning logged at `runner.py:268-272`.**
- **Orchestrator mode** (HTTP POST `/workflow` reaches `app.py:create_workflow`): if Kafka enabled+reachable, publishes `workflow.requested` event → full 25-stage Kafka chain (Jira→Repo→Diff→QA→Scaffold→PRMergeWait→ConfigPR→ConfigPRMergeWait→Jenkins(deploy)→DeploymentVerification(ArgoCD)→RegressionTrigger→JiraCompletion→Memory). If Kafka unavailable, falls back to `PipelineRunner.run_in_thread()` — same direct-mode limitation (stops at memory, no deployment).

Artifacts per stage land in `outputs/runs/<run_id>/{run_meta,jira,diff,qa_plan,scaffold,memory}.json`, plus `outputs/diffs/`, `outputs/qa_plans/`, `outputs/context_test/`, `outputs/metrics.csv`, `outputs/qacopilot.db`.

**Whether the deployment/regression chain ever actually fires for a given ticket depends entirely on whether Kafka+orchestrator+workers are all live at request time** — this is a real architectural fork, not a documentation inconsistency.

---

## 4. Agent Inventory

| Agent | Trigger | Wired to Kafka? |
|---|---|---|
| JiraAgent | JiraWorker (`workflow.requested`) | yes |
| RepoAgent | RepoWorker (`jira.fetched`) | yes |
| PRAgent | DiffWorker (`repo.ready`) | yes |
| QAAgent | QAWorker (`diff.done`, non-full) | yes |
| ContextTestAgent | QAWorker (`diff.done`, full path) | yes |
| ScaffoldAgent | ScaffoldWorker (`qa.plan.done`/`generation.requested`) | yes |
| JenkinsAgent | JenkinsWorker (`config.pr.merged`) + ManualDeploymentWorker (`deployment.requested`) | yes |
| DeploymentVerificationAgent | DeploymentVerificationWorker (`deployment.deployed`) | yes |
| MemoryAgent | MemoryWorker (`deployment.completed/failed`) | yes |
| CoverageAgent | CLI only (`commands/coverage.py`) | **no** |
| AllureAgent | CLI only (`commands/allure_cmd.py`) | **no** |
| ApiWrapperAgent | invoked synchronously inside scaffold flow | no (not top-level stage) |
| TestImplAgent | invoked in-process by ScaffoldAgent | no |
| ContextAgent | UNKNOWN caller, smallest/most orphaned agent | no |

`.cursor/subagents/*.md` (14 files) — confirmed pure documentation/prompt templates for Cursor IDE. Zero `.py` files reference them. Not executable, not real agents.

---

## 5. Kafka Topology Report

Kafka is real and is the configured primary path (`docker-compose.yml` real broker, `configs/kafka.yaml: enabled: true`, `confluent_kafka` genuinely used), with a deliberate, code-verified direct-call fallback (not aspirational architecture, not vaporware).

```
workflow.requested → Jira → jira.fetched
jira.fetched → Repo → repo.ready
jira.fetched → DesignDoc → design.doc.done   [side branch]
repo.ready → Diff → diff.done
diff.done → QA → qa.plan.done
diff.done → RetrievalEnrichment → retrieval.metrics  [side branch, prefetch]
qa.plan.done | generation.requested → Scaffold → scaffold.done
scaffold.done → PRMergeWait → pr.merged
pr.merged → ConfigPR → config.pr.raised
config.pr.raised → ConfigPRMergeWaiter → config.pr.merged
config.pr.merged → Jenkins → deployment.deployed
deployment.requested → ManualDeployment(Jenkins subclass) → deployment.deployed
deployment.deployed → DeploymentVerification → deployment.verified
deployment.verified → RegressionTrigger → regression.completed
regression.completed → JiraCompletion → deployment.completed
deployment.completed|failed → Memory → memory.updated
context.ready → ContextBarrier → generation.requested  [batch barrier]
* → qacopilot.dlq on exhausted retries
```

Retry: backoff `[10,30,60]`s, max 3 retries, then DLQ. DLQ consumer auto-retries diff/repo/memory failures after 30min cooldown (excludes scaffold/jenkins deliberately — side-effect risk). Per-stage consumer groups in `kafka.yaml`.

---

## 6. Context Assembly Report

Two coexisting, blended systems — both real:

**Static file/YAML assembly** (always available): cookbook (`skills/services/{svc}/cookbook.md`), service memory (`memory/{svc}.md`), business invariants YAML, curated Java API source files, provider YAML packs (`skills/providers/*.yaml`, priority-ordered concatenation — deterministic, not retrieval).

**Real hybrid retrieval** (`platform/qacopilot/retrieval/`): genuine `sentence_transformers` embeddings (model migrated 2026-06-29 from `all-MiniLM-L6-v2`, 384-dim, to `jinaai/jina-embeddings-v2-base-code`, 768-dim, for better Java-identifier matching; all 5 indices recreated and re-embedded) + real Elasticsearch 8.13 client doing BM25+kNN+RRF hybrid search across 5 indices (skill chunks, forbidden patterns, Java API chunks, historical compile-verified examples, repair patterns). Graceful degradation to file-based loading on ES unavailability. A `RetrievalEnrichmentWorker` pre-warms the cache on `diff.done` so the QA-plan call gets near-zero latency. A reranker (`retrieval/reranker.py`, composite confidence score) was written earlier but never called from anywhere until 2026-06-29 — now wired into 4 of 6 retrieval functions in `retriever.py` (exact symbol-lookup and the exclusionary forbidden-chunks path are deliberately left unfiltered).

Memory injection: only `memory/{svc}.md`'s 3 LLM-rewritten sections (Ticket History is preserved programmatically, never LLM-touched).

---

## 7. LLM Routing Report

Real providers wired: **Claude API**, **Claude Code CLI** (subprocess), **OpenAI**, **Gemini**, **Ollama**, **Cursor** (via Node bridge subprocess). Plus an **OfflineProvider** — not an LLM, regex-templated fallback used when a required API key is missing.

Routing: single source of truth `configs/llm-routing.yaml`. All 17 call sites go through `get_provider_for_phase()` → `complete_with_chain()`. Default chain: `cursor_first` (`cursor_auto → claudecode_sonnet → claudecode_haiku → claude_api → openai → gemini → ollama`). Some phases pin `cursor_first` explicitly (testcase_generation, compile_repair). CI mode strips cursor and forces `claude_only`.

Fallback: any exception in a chain slot → fall through to next slot (effectively unconditional, despite error-classification code existing). Exhausted chain raises `ProviderChainExhausted`.

Retry/backoff: hand-rolled per-provider, string-matched on error text (no SDK-native retry used anywhere). Gemini has the most sophisticated handling (exponential backoff, parsed retry-after, explicit non-retry on daily quota exhaustion).

Concurrency: global `BoundedSemaphore(5)` (`LLM_MAX_CONCURRENCY`), bypassed by cursor_auto/claudecode/offline paths.

---

## 8. Knowledge Architecture Report

**Used and real:** ES-backed hybrid retrieval for skill/cookbook/java-api/example/repair-pattern chunks, continuously updated post-run (`scaffold_agent.py` indexes generated examples + repair patterns after successful compiles/repairs — closed loop, not one-time batch). `memory/{svc}.md` write→read loop fully confirmed connected. Provider context (`skills/providers/*.yaml`) is deterministic file lookup, not retrieval — coexists with the ES path for a different sub-corpus.

**UNKNOWN / flagged for follow-up:** `knowledge/drafts/{pending,rejected}` — only confirmed consumed by offline CLI tooling (`platform/tools/knowledge/*.py`), not traced to any live request-path consumer. `skills/_shared/`, `skills/validation/` — present on disk, no direct import found in this pass.

**Added 2026-06-29 — Golden Test review audit trail:** the Golden Test candidate-review API (`POST /knowledge/candidates/{rank}/review`, backing `GoldenTestReview.tsx`) previously took only `decision`+`notes`, with no record of who reviewed or when (`reviewer_notes` empty on all 24 approved entries, no `review_log.yaml` on disk). Now takes a `reviewer: str` field (frontend: page-level name/email input, persisted in localStorage via `reviewerIdentity.ts`, required before any decision) and writes one entry per action to `knowledge/golden_tests/review_log.yaml` via a new `_append_review_log()` helper in `orchestrator/app.py`. Backward compatible — `reviewer` defaults to `""` if omitted.

---

## 9. Test Generation Architecture

`.cursor/subagents/scaffold-agent.md` is pure spec/prompt documentation — the real orchestration is `agents/scaffold_agent.py` (`ScaffoldAgent`, ~1000 lines), whose actual steps map onto the .md's described steps (the .md describes the code, not vice versa).

Flow: git branch setup → parse context-test markdown spec (with hard-error validation that skips invalid cases) → generate Java (stub or full via `TestImplAgent`) → generate TestNG XML → write to disk (if `write=True`) → compile gate + commit/push/PR (if `write=True`).

Prompt construction: static prefix (cookbook, mdc framework, memory, Java API sources, curated examples, learned hints, invariants) built once per run, then per-method layering with provider packs, batch mode (up to 3 methods/call with delimited parsing).

Validation: forbidden-token regex scan, structural code validation (body length, trivial-stub rejection, assertion-pattern requirements) — **not** in `validators/` (that dir is deployment-only) — then real `mvn clean install -DskipTests` compile gate against the actual pgp_automation repo.

Repair ladder (hard-capped at 4 attempts): LLM targeted repair (×2) → deterministic import injection from ES Java-API index → deterministic stub fallback (`UnsupportedOperationException`, always compiles). Error-fingerprint cycle detection forces early escalation if LLM repair isn't converging. **PR is explicitly blocked if compile fails OR if any Level-4 stub survives into final code** — no silent fake-green path to a PR.

Post-run, 7-step skill-learning pipeline runs (each independently fail-safe) feeding overlay files that get re-injected into future prompts.

---

## 10. Deployment Architecture Report

"JenkinsMCP" is **not an MCP server** — it's a Python adapter that directly imports a sibling repo's (`../JenkinMCP`) classes via `importlib`, bypassing the actual MCP server that exists in that sibling repo. No MCP protocol code (`mcp.server`, `stdio_server`, `jsonrpc`) anywhere in QACopilot.

Inputs: `DeploymentPayload` (service, environment, branches, suite_xml — required) built from event metadata or free-text regex NLP, fuzzy-matched against JenkinMCP's `services.json`.

Java/Tomcat resolution: fully config-driven via `JavaVersionResolver`/`TomcatVersionResolver`/`RuntimeStackResolver`, cross-validated by `DeploymentValidator` before triggering. Separate concern from the automation repo's own compile-gate `JAVA_HOME` resolution.

Verification: status-dict polling (not log parsing) for Jenkins deploy completion → ArgoCD 4-check gate (health/sync/image-tag/pods, up to 20×30s retries) → only then emits `deployment.verified` → `RegressionTriggerWorker` triggers actual Jenkins regression job, polls build result (SUCCESS/FAILURE/ABORTED/UNSTABLE). `get_console_log()` exists but is never called — fetched-but-unused infra.

Regression trigger is **not** automatic inside the standard worker pipeline's deploy step — deliberately split: JenkinsWorker only deploys; RegressionTriggerWorker fires regression only after ArgoCD verification passes. A separate older manual CLI path (`commands/deploy.py` → `JenkinsAgent.run()`) can trigger deploy+test in one call.

---

## 11. Memory & Learning Report

Two separate "memory" systems, **not wired together**:

1. **`memory/{svc}.md`** — real runtime memory. Written by `MemoryAgent.update()` (LLM-rewrites only "Known Good/Bad Patterns" + "Open Observations"; Ticket History appended deterministically, never LLM-touched). Triggered by `MemoryWorker` on `deployment.completed/failed`. Read back into QA-plan/scaffold/coverage prompts for subsequent tickets — confirmed closed loop.

2. **Skill learning (`skill_learning/`)** — almost entirely deterministic/non-LLM, wired post-scaffold: feedback collection (regex), overlay confidence decay/bonus (arithmetic), patch proposals (filesystem rglob), review-queue suggestions (human-review-only), overlay pruning, auto-promotion (opt-in per service, confidence≥0.90 + uses≥5), forbidden-token candidate tracking (never auto-applied). Only one LLM-powered module (`skill_cookbook_patcher`) and it's **manual CLI-only**, drafts a suggestion for human review, never auto-commits.

3. **`.claude/memory/*.md`** — a completely separate system, purely for Claude-Code session continuity across conversations. Zero references from any `platform/qacopilot` code. Disconnected from the runtime pipeline entirely.

4. **`hooks/post_execution.py`** — confirmed no-op placeholder, explicitly documented as "future debug-request initiation," does nothing today.

---

## 12. Artifact Dependency Graph

Per-run JSON artifacts (`outputs/runs/<id>/*.json`) managed by `core/run_state.py`: `run_meta`, `jira`, `diff`, `repo`, `qa_plan`, `design_doc`, `scaffold`, `skill_feedback`, `deployment`, `verification`, `regression`, `ta_doc`, `post_execution`, plus config_pr variants. Producer/consumer chains confirmed traced for the major ones; a few (`repo.json`, `retrieval_enrichment.json`, `config_pr*.json`) have UNKNOWN specific downstream consumers beyond their own worker.

Non-run artifacts: `outputs/codion_pending/` (self-healing retry queue, drains on next run, confirmed empty/healthy), `outputs/diffs/full_diff_*.txt` (**only output-artifact type with confirmed automatic cleanup** — 7-day TTL via `core/housekeeping.py`, tunable via `DIFF_RETENTION_DAYS`), `outputs/diffs/diff_*.md`, `outputs/qa_plans/*.md`, `outputs/context_test/*.md` — **all three accumulate forever, no cleanup code found anywhere**. `outputs/runs/<id>/` directories (58 present at audit time) — only deleted via explicit API call or dedup-replace; no age-based pruning.

The same `housekeeping.py` daemon (5-min tick, started from the FastAPI lifespan) also does two things unrelated to output artifacts, confirmed on 2026-06-29 re-check: cleans up git worktrees under `<checkout_root>/.worktrees/` for runs stuck in `running` past `WORKTREE_MAX_AGE_HOURS` (default 6h), and fails stale batches stuck in `context_building`/`generating` past `BATCH_BARRIER_TIMEOUT_HOURS`/`BATCH_GENERATING_TIMEOUT_HOURS` (default 2h/4h). Neither touches `qa_plans/`/`context_test/`/`runs/<id>/` — the unbounded-growth finding above still holds.

---

## 13. Reality Check Matrix

| Feature | Status | Evidence |
|---|---|---|
| CLI direct pipeline (Jira→diff→QA→scaffold→memory) | **Fully Implemented** | `run.py:_run_direct()`, traced end to end |
| Kafka event-driven pipeline (full 16-stage chain incl. deployment) | **Fully Implemented, conditionally active** | All 17 worker classes real; requires broker+orchestrator+workers all live simultaneously |
| Direct-mode deployment trigger | **Not Implemented** | Explicit warning logged, confirmed absent from `_run_direct`/`PipelineRunner` |
| JenkinsMCP as an MCP server | **Not Implemented as named** | It's a direct Python class import of a sibling repo; the actual MCP server in that sibling repo is never spoken to via protocol |
| Java/Tomcat version resolution for deploys | **Fully Implemented** | Config-driven resolvers + cross-validator |
| ArgoCD deployment verification | **Fully Implemented** | 4-check gate, real polling |
| Regression trigger after deploy | **Fully Implemented, deliberately decoupled** | Split across 2 workers via ArgoCD gate, by design not bug |
| Hybrid ES retrieval (BM25+kNN+RRF) | **Fully Implemented** | Real sentence-transformers + real ES8, with graceful degradation |
| Service memory write/read loop | **Fully Implemented** | Confirmed closed loop |
| Skill auto-learning (overlays, feedback) | **Fully Implemented (deterministic)** | 7-step pipeline, all non-LLM except one manual-only module |
| Skill cookbook auto-patching | **Stubbed/Manual-only** | LLM drafts, human must apply — by design, not half-built |
| `.claude/memory` ↔ runtime memory integration | **Not Implemented / Not Intended** | Two genuinely separate systems serving different purposes |
| `hooks/post_execution.py` debug-request feature | **Stubbed** | Explicit placeholder, `available: False` hardcoded |
| `templates/` directory | **Dead Code** | Zero runtime references, scaffold-kit snapshot only |
| `orchestrator/_jenkins_pipeline_run.py` | **Dead Code** | Orphaned, dependency doesn't exist in checkout |
| `.cursor/subagents/*.md` as "agents" | **Documentation only, not executable** | Confirmed zero `.py` references |
| Coverage/Allure agents | **Implemented but CLI-only** | Never wired to Kafka chain — manual invocation only |
| `ContextAgent` | **Implemented but apparently orphaned** | No confirmed caller found |
| Output artifact retention (qa_plans, context_test, diff .md) | **Not Implemented** | Confirmed unbounded accumulation, only `full_diff_*.txt` has TTL cleanup |
| `get_console_log()` Jenkins log fetch | **Implemented but unused** | Exists, never called from any worker/agent |

---

## 14. Technical Debt Report

- **Two unrelated systems both called "memory"** (`memory/*.md` runtime vs `.claude/memory/*.md` session continuity) — naming collision risk for anyone reading docs cold.
- **Two unrelated systems both implying "Kafka workflow architecture"** at different layers — the outer poller/automate.py is plain subprocess polling with zero Kafka awareness, while the inner pipeline is genuinely Kafka-driven. Easy to misread the outer layer's role from its framing.
- **"JenkinsMCP" name is actively misleading** — no MCP protocol involved; it's a raw cross-repo Python import bypassing the real MCP server that exists in the sibling repo.
- **Unbounded artifact growth**: `outputs/qa_plans/`, `outputs/context_test/`, `outputs/diffs/*.md`, and `outputs/runs/<id>/` directories have no cleanup path — confirmed 6+ repeat timestamped files for single tickets already on disk. Will grow indefinitely.
- **Dead code not removed**: `templates/` (full repo clone, shipped into Docker image for no executed purpose), `orchestrator/_jenkins_pipeline_run.py` (orphaned, depends on nonexistent path).
- **Orphaned/under-wired agents**: `ContextAgent` has no confirmed caller; `CoverageAgent`/`AllureAgent` exist as full agents but were never connected to the Kafka chain — manual-only, possibly intentional but undocumented as such.
- **Unused-but-built infra**: `get_console_log()` Jenkins client method exists, fully implemented, never called anywhere — log-based failure diagnosis is built but disconnected.
- **Two deploy code paths with different regression semantics**: `JenkinsAgent.run()` (manual CLI, deploy+test combined) vs the worker chain (deploy and regression deliberately split across two workers) — same agent class, two different behavioral contracts depending on caller. Not inherently wrong but a footgun for anyone modifying `JenkinsAgent` without checking both call sites.
- **Fallback error handling in LLM chain is broader than intended**: `is_fallback_eligible()` classification exists but its False branch still falls through to `continue` — meaning every exception type triggers chain fallback in practice, not just the classified ones. The dead branch suggests intended stricter behavior that was never actually wired.
- **UNKNOWN gaps flagged by sub-agents, not yet resolved**: `knowledge/drafts/` live-path consumption, `skills/_shared/`/`skills/validation/` runtime usage, several artifact types' downstream consumers (`repo.json`, `retrieval_enrichment.json`, `config_pr*.json`).

---

## 15. Complete Project Context

**System Overview**: QACopilot is a Jira-ticket-to-deployed-regression-test automation platform for a payments QA org. A Python/FastAPI + Kafka backend (`platform/qacopilot/`) ingests Jira tickets, generates diffs, drafts QA plans, scaffolds Java/TestNG test code with LLM assistance, raises PRs, deploys via Jenkins, verifies via ArgoCD, triggers regression, and writes back service-level "memory." A separate top-level poller (`orchestrator/poller.py`) autonomously discovers qualifying Jira tickets and drives the whole thing via subprocess.

**Actual Architecture**: Dual-mode by design — a synchronous in-process fallback path (covers Jira→diff→QA→scaffold→memory only) and a full Kafka event-driven path (21 workers, adds PR-merge-waiting, config-PR automation, Jenkins deployment, ArgoCD verification, regression triggering, Jira completion). Which mode runs is decided at request time by broker/orchestrator/worker liveness, not by developer intent — this is the single most consequential architectural fact in the repo.

**Actual Runtime Flow / Kafka Flow / Agent Responsibilities / Artifact Lifecycle / LLM Routing / Context Assembly / Knowledge Architecture / Deployment Flow / Memory Flow / Learning Flow**: as detailed in sections 1-12 above — all independently verified against source, no claim taken from docs.

**Current Strengths**: Genuine hybrid ES retrieval with real embeddings (not fake), a real 4-level repair ladder with cycle detection and a hard anti-fake-green gate on PRs, deterministic skill-learning with explicit opt-in gates for anything that auto-modifies canonical files, config-driven Java/Tomcat resolution with cross-validation, real ArgoCD-gated deployment verification before regression triggers.

**Current Weaknesses**: unbounded output-artifact accumulation, dead code left in place (`templates/`, orphaned Jenkins script), misleading naming ("JenkinsMCP" isn't MCP), two same-named-but-unrelated "memory" systems, an agent (`ContextAgent`) with no confirmed live caller.

**Known Gaps**: direct-mode pipeline silently stops short of deployment with only a log warning (no hard error/flag to the caller that the run is incomplete relative to the full intended pipeline); `hooks/post_execution.py` debug-request feature is a stub; several knowledge subdirectories (`knowledge/drafts/`, `skills/_shared/`, `skills/validation/`) have unconfirmed runtime wiring.

**Architectural Risks**: the Kafka-vs-direct fork means two tickets processed under identical CLI invocation can complete with materially different real-world effects (one deploys to production-adjacent environments, one doesn't) purely based on infrastructure liveness at request time, with no artifact field that loudly flags which path was taken to a downstream consumer (run_meta tracks per-stage completion but doesn't label "ran in direct-fallback mode, deployment was skipped by design" as a top-level status). This is the highest-leverage finding from this audit.
