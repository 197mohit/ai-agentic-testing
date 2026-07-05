# QACopilot — Current Project Context

> Generated from full codebase traversal. Facts are sourced from source files, configs, and docs in the repository — not assumed.

---

## Table of Contents

1. [What QACopilot Is](#1-what-qacopilot-is)
2. [Top-Level Layout](#2-top-level-layout)
3. [Tech Stack](#3-tech-stack)
4. [Two Execution Modes](#4-two-execution-modes)
5. [End-to-End Pipeline](#5-end-to-end-pipeline)
6. [Kafka Workers](#6-kafka-workers)
7. [Agents](#7-agents-business-logic)
8. [Scaffold Flow (TC_Creation)](#8-scaffold-flow-tc_creation)
9. [Context / Prompt Assembly](#9-context--prompt-assembly)
10. [Three Knowledge Layers](#10-three-knowledge-layers)
11. [LLM Routing](#11-llm-routing)
12. [Configuration Files](#12-configuration-files)
13. [External Integrations](#13-external-integrations)
14. [CLI Surface](#14-cli-surface)
15. [Outputs & Artifacts](#15-outputs--artifacts)
16. [Frontend (React)](#16-frontend-react)
17. [Poller (Optional Automation)](#17-poller-optional-automation)
18. [Architecture Diagrams](#18-architecture-diagrams)
19. [Key Docs in Repo](#19-key-docs-in-repo)
20. [Automation Repo Resolution](#20-automation-repo-resolution)

---

## 1. What QACopilot Is

**QACopilot** is a standalone Python product under the Paytm `pg_automation` tree. It automates the QA engineering path from a **Jira ticket** to **automation test generation, PR, optional deployment, and regression** — without modifying production service Java unless you explicitly run scaffold/write flows.

It is **not** the TestNG test codebase. Generated Java/XML tests are written into separate **automation repos** (default: `pgp_automation`), resolved via config and env vars.

Branding in outputs: PRs, commits, and Jira comments use **Codion** (not "QACopilot").

**Entry point:** `main.py` → adds `platform/` to `PYTHONPATH` → calls `qacopilot.cli`.

---

## 2. Top-Level Layout

| Path | Role |
|------|------|
| `main.py` | CLI entry — adds `platform/` to `PYTHONPATH`, calls `qacopilot.cli` |
| `platform/qacopilot/` | Core Python package |
| `configs/` | YAML configs (services, integrations, kafka, jenkins, llm-routing, automation_repos) |
| `skills/services/<skill_key>/` | Per-service knowledge: cookbook, flows, java-api-index, forbidden-tokens, demos |
| `knowledge/` | Knowledge Intelligence Layer (KIL): framework YAMLs, golden tests, business rules, coverage |
| `memory/` | Per-service markdown memory, updated after runs |
| `outputs/` | Generated artifacts, metrics, SQLite DB, run artifacts |
| `frontend/` | React/Vite UI (also built into `platform/qacopilot/static/`) |
| `orchestrator/poller.py` | Optional Jira watcher that triggers full pipeline |
| `scripts/` | Node bridge for `cursor_auto` LLM provider |
| `docs/` | Architecture, flow, runbooks, KIL docs |
| `templates/` | Scaffolding templates (not runtime) |

**Policy:** Service application repos clone under `git.checkout_root` (e.g. `~/pgRepos`) — **never inside QACopilot/**.

---

## 3. Tech Stack

| Layer | Technology |
|-------|------------|
| Language | Python 3.11+ |
| CLI | Typer |
| Orchestrator | FastAPI + Uvicorn |
| Event bus | Kafka (confluent-kafka) — optional, falls back to in-process |
| State | SQLite (`outputs/qacopilot.db`) + filesystem artifacts |
| Retrieval | Elasticsearch 8.x + sentence-transformers (`jinaai/jina-embeddings-v2-base-code`, 768-dim) |
| LLM | Anthropic, OpenAI, Gemini, Ollama, Cursor SDK (`cursor_auto`) |
| Frontend | React, Vite, TanStack Query, React Router |
| Test output target | Java 8/11/17/21 + Maven + TestNG (in automation repos) |

---

## 4. Two Execution Modes

### A. CLI stage-by-stage

Run individual commands: `jira analyze`, `repo checkout`, `diff`, `qa plan`, `scaffold`, etc.  
Artifacts go to `outputs/` per command. No Kafka required.

### B. Orchestrator mode

```bash
python main.py serve          # FastAPI on :8000
python main.py workers start  # 17 Kafka worker threads
python main.py run PG-XXXX --full
```

- Creates a `run_id`, writes to SQLite + `outputs/runs/<run_id>/`
- With Kafka ON: publishes `workflow.requested`, workers process sequentially via topics
- With Kafka OFF: `PipelineRunner` runs agents in-process in a thread
- UI at `http://localhost:8000/ui` (React app, basename `/ui`)

| | CLI Mode | Orchestrator Mode |
|---|---|---|
| **How** | Run commands one by one | `python main.py run PG-XXXX` or browser UI |
| **Kafka needed** | No | No (falls back to direct thread if Kafka off) |
| **Status visibility** | Terminal only | REST API + SQLite + browser UI |
| **Retry on failure** | Manual re-run | `POST /workflow/{run_id}/retry` or UI button |
| **Artifacts** | `outputs/` per command | `outputs/runs/<run_id>/` (all stages together) |
| **Best for** | Debugging a single stage | Full end-to-end run with observability |

---

## 5. End-to-End Pipeline

### Human-facing stage labels

From `platform/qacopilot/commands/run.py`:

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

### Logical flow

```
Jira ticket
  → JiraAgent (fetch ticket, branch, PR, comments)
  → RepoAgent (checkout feature branch in service repo)
  → PRAgent (git diff vs base; optional PR-first scoring)
  → ContextTestAgent / QAAgent (7-section QA plan + test cases)
  → ScaffoldAgent (Java + TestNG XML → automation repo; compile gate; Bitbucket PR)
  → [PR merge wait]
  → [Config PR raise + merge wait]
  → JenkinsAgent (deploy via JenkinsMCP + trigger regression)
  → DeploymentVerificationAgent
  → Regression trigger
  → Jira completion
  → MemoryAgent (update memory/<service>.md)
```

### Parallel side-workers (do not block main path)

- **design_doc** — on `jira.fetched`: fetches Confluence design docs, generates English test cases for QA prompt
- **retrieval** — on `diff.done`: pre-fetches ES context into cache for scaffold/QA
- **context_barrier** — multi-Jira batch coordination

### Context-test output (7 sections)

| Section | Content |
|---------|---------|
| `### 1. WHAT CHANGED` | Technical + business changes |
| `### 2. BUSINESS IMPACT` | Flows / blast radius |
| `### 3. EXISTING LIKELY COVERAGE` | Existing test classes |
| `### 4. MISSING AUTOMATION SCENARIOS` | Gaps |
| `### 5. NEW TEST CASES FOR pgp_automation` | Structured blocks for scaffold parser (includes REASONING block) |
| `### 6. REGRESSION SCOPE` | Suites / risk classes |
| `### 7. RISK RANKING` | Table |

---

## 6. Kafka Workers

From `platform/qacopilot/commands/workers_cmd.py` — **17 workers**:

| Worker | Consumes | Produces |
|--------|----------|----------|
| `jira` | workflow.requested | jira.fetched |
| `repo` | jira.fetched | repo.ready |
| `diff` | repo.ready | diff.done |
| `qa` | diff.done | qa.plan.done |
| `scaffold` | qa.plan.done | scaffold.done |
| `pr_merge_wait` | scaffold.done | pr.merged |
| `config_pr` | pr.merged | config_pr.raised |
| `config_pr_merge_wait` | config_pr.raised | config_pr.merged |
| `deployment` | config_pr.merged | deployment.deployed |
| `deployment_manual` | deployment.requested | deployment.deployed |
| `deployment_verification` | deployment.deployed | deployment.verified |
| `regression_trigger` | deployment.verified | regression.completed |
| `jira_completion` | regression.completed | deployment.completed |
| `memory` | deployment.completed OR deployment.failed | memory.updated |
| `retrieval` | diff.done | retrieval.metrics |
| `design_doc` | jira.fetched | design.doc.done |
| `context_barrier` | (batch coordination) | context.ready |

Failed messages → **DLQ** (`qacopilot.dlq`), requeueable from UI/API.

Canonical event schema: `platform/qacopilot/events/schema.py` → `QACopilotEvent` dataclass.

### Kafka worker pipeline diagram

```mermaid
flowchart LR
  WR[workflow.requested]
  JF[jira.fetched]
  RR[repo.ready]
  DD[diff.done]
  QP[qa.plan.done]
  SD[scaffold.done]
  PM[pr.merged]
  CPR[config_pr.raised]
  CPM[config_pr.merged]
  DEP[deployment.deployed]
  DV[deployment.verified]
  REG[regression.completed]
  DC[deployment.completed]
  MU[memory.updated]

  WR --> JiraW[JiraWorker] --> JF
  JF --> RepoW[RepoWorker] --> RR
  RR --> DiffW[DiffWorker] --> DD
  DD --> QAW[QAWorker] --> QP
  DD -.->|parallel prefetch| RetW[RetrievalWorker]
  JF -.->|parallel| DesignW[DesignDocWorker]
  QP --> ScaffoldW[ScaffoldWorker] --> SD
  SD --> PRMergeW[PRMergeWaitWorker] --> PM
  PM --> ConfigPRW[ConfigPRWorker] --> CPR
  CPR --> ConfigMergeW[ConfigPRMergeWaiter] --> CPM
  CPM --> DeployW[JenkinsWorker] --> DEP
  DEP --> DepVerW[DeploymentVerificationWorker] --> DV
  DV --> RegTrigW[RegressionTriggerWorker] --> REG
  REG --> JiraCompW[JiraCompletionWorker] --> DC
  DC --> MemoryW[MemoryWorker] --> MU
```

---

## 7. Agents (Business Logic)

Located in `platform/qacopilot/agents/`:

| Agent | Responsibility |
|-------|----------------|
| `JiraAgent` | Ticket fetch, dev-status branch/PR detection |
| `RepoAgent` | Clone/checkout/sync service repos |
| `PRAgent` | Diff generation + LLM summary; PR-first change analysis |
| `ContextTestAgent` | Full 7-section QA analysis + structured test cases (with `--full`) |
| `QAAgent` | Lightweight QA plan (without `--full`) |
| `ScaffoldAgent` | Parse test cases → Java/XML → git branch → compile gate → Bitbucket PR |
| `TestImplAgent` | LLM implementation of test bodies; forbidden-symbol lint; repair |
| `ApiWrapperAgent` | Generate pgp_automation API wrapper classes for new endpoints |
| `JenkinsAgent` | Deploy + regression via JenkinsMCP |
| `DeploymentVerificationAgent` | Post-deploy checks |
| `MemoryAgent` | Update `memory/<service>.md` |
| `CoverageAgent` | Coverage notes (CLI-only, not wired to Kafka) |
| `AllureAgent` | Allure report analysis hooks (CLI-only, not wired to Kafka) |
| `ContextAgent` | Loads/synthesizes project context files (no confirmed live caller — orphaned) |

Workers are thin Kafka I/O wrappers around these agents.

---

## 8. Scaffold Flow (TC_Creation)

`ScaffoldAgent` (`platform/qacopilot/agents/scaffold_agent.py`) runs 6 steps:

1. Git setup in automation repo (`<jira>_branch` from base branch)
2. Parse `context_test` markdown (Section 5 test cases)
3. Generate Java (stubs or full LLM implementation via `TestImplAgent`)
4. Generate TestNG XML
5. Write to disk (`--write`)
6. Commit + push + raise Bitbucket PR

**Compile gate (default ON):** runs `mvn test-compile` in the target automation repo. On failure with `--implement`, repair pass may regenerate classes. **PR is not raised if compile still fails.**

**Flags:** `--write`, `--implement` / `--no-implement`, `--no-compile-gate`, `--max-repair-attempts` (0–4 in API, worker caps at 2 unless updated)

**Codion branding:**
- Git commit: `"PR for {ticket_id} - Automation cases [Codion]"`
- Bitbucket PR title: `"PR for {ticket_id} : {issue_summary} - Automation cases"`
- Jira comment: `"[Codion] Test Cases Reviewed — {ticket_id}"`

**Outputs (in automation repo, not QACopilot):**
- Java: `src/test/java/scripts/...`
- XML: `testsuite/temp/` (or repo-specific suite dir per `automation_repos.yaml`)

**Key implementation files:**
- `platform/qacopilot/core/compile_gate.py`
- `platform/qacopilot/core/test_parser.py`
- `platform/qacopilot/core/java_generator.py`
- `platform/qacopilot/core/testng_xml_generator.py`
- `platform/qacopilot/core/pgp_git_client.py`
- `platform/qacopilot/core/metrics.py`

---

## 9. Context / Prompt Assembly

`platform/qacopilot/core/prompt_builder.py` — `PromptBuilder` assembles sections in order:

```
Framework → Cookbook → Provider packs → Java API → Examples → Memory → Diff → Output format → Constraints
```

Plus KIL injections:
- Golden behavioral patterns (`knowledge/golden_tests/behavioral/`)
- Merchant type guide (`knowledge/framework/merchant_type_guide.yaml`)
- Payment mode invariants (`knowledge/business/payment_modes/`)
- Provider quirks (`knowledge/providers/`)
- Business invariants (`knowledge/business/`)

**Budget rules:** cookbook and java_api are **never truncated** when retrieval-grounded; other sections have token caps defined in `_BUDGETS`.

`platform/qacopilot/core/context_loader.py` loads:

1. `docs/PG_MerchantStatus_TestCookbook.md` (priority)
2. `PROJECT_CONTEXT.md`, `CLAUDE.md`
3. `configs/pgp-automation.mdc`
4. Optional monorepo docs if `PG_AUTOMATION_MONOREPO_ROOT` set
5. `memory/*.md`, `docs/*.md`
6. `~/.claude/**/*.md`

When ES is available, `retrieval/context_assembler.py` replaces whole-file dumps with semantically retrieved chunks via `build_retrieval_grounded_prompt()`.

---

## 10. Three Knowledge Layers

### Layer 1: Skills (`skills/services/<skill_key>/`)

Per-service files:
- `cookbook.md` — test generation rules
- `flows.md` — business flows
- `java-api-index.yaml` — API class index
- `forbidden-tokens.yaml` — symbols LLM must not use
- `business_invariants.yaml` — P0/P1 rules
- `learned/` — auto-learned patches from successful runs
- `demo/` — reference test examples

Index into ES: `python main.py skill index --all`

**Skill directories present in repo:**
`UI`, `ads`, `aps`, `ats`, `avs`, `coft`, `coft-center`, `dcc`, `emi`, `insta`, `mcc`, `merchant-status`, `mgv`, `native-mf`, `native-st`, `notification`, `pcf`, `pgp-automation`, `promo`, `promo-web`, `refund-service`, `refunds`, `savedcards`, `settlement`, `sts`, `subscription`, `theia`, `upi-psp-processor`

### Layer 2: Knowledge Intelligence Layer (`knowledge/`)

Structured YAML knowledge to reduce LLM hallucination:

```
knowledge/
├── framework/
│   ├── api_surface.yaml          # 865 classes, priority classes fully extracted
│   ├── constants_map.yaml        # enums (MerchantType, TXNSTATUS, PayMode...)
│   ├── compile_traps.yaml        # known compile error patterns
│   ├── assertion_patterns.yaml   # standard assertion patterns
│   ├── test_architecture.yaml    # inheritance chain, TestNG lifecycle
│   └── merchant_type_guide.yaml  # scenario → MerchantType mappings
├── providers/
│   ├── icici.yaml, hdfc.yaml, axis.yaml, amex.yaml
│   ├── ptybli.yaml, bajaj_finserv.yaml, punjab_national_bank.yaml
├── business/
│   ├── payment_modes/            # card_acquiring, net_banking, upi
│   ├── post_transaction/         # refund_rules
│   └── special_flows/            # callback_semantics
├── coverage/
│   ├── ontology.yaml, gaps.yaml, scenario_matrix.yaml
├── golden_tests/
│   ├── candidates_top50.yaml
│   ├── score_report.yaml
│   ├── review_log.yaml        # reviewer + timestamp audit trail per approve/reject/skip (added 2026-06-29)
│   └── behavioral/GT-*.yaml
├── drafts/{pending,rejected}/  # offline candidate review queue, CLI-tooling consumer only
└── services/                   # per-service knowledge overlay (distinct from skills/services/)
```

CLI: `python main.py knowledge extract-behavioral`, `build-coverage`

Tools: `platform/tools/knowledge/` (scan_framework, score_tests, extract_behavioral, build_coverage)

### Layer 3: RAG (Elasticsearch)

| Component | Role |
|-----------|------|
| `retrieval/indexer.py` | Chunks skills into ES indices |
| `retrieval/context_assembler.py` | Parallel fetch, budget-capped per section |
| `retrieval/coverage_graph.py` | Scenario coverage tracking |
| `retrieval/learned_indexer.py` | Feeds successful runs back into ES |
| `retrieval/prefetch_cache.py` | TTL cache on `diff.done` (600s, max 100 entries) |
| `retrieval/chunk_builder.py` | Chunk construction |
| `retrieval/es_client.py` | ES client + index management |

Enable: `QACOPILOT_ES_HOST=localhost:9200`. Graceful fallback to file-based when ES is down.

### KIL pipeline diagram

```mermaid
flowchart TB
  JavaSrc["pgp_automation Java source"]
  P1["Phase 1 — Framework Intelligence\nknowledge/framework/*.yaml"]
  P2["Phase 2 — Test Scorer\nknowledge/golden_tests/candidates_top50.yaml"]
  P3["Phase 3 — Human Review UI\napproved candidates"]
  P4["Phase 4 — Behavioral Extraction\nknowledge/golden_tests/behavioral/GT-*.yaml"]
  P5["Phase 5/6 — Provider Intelligence\nknowledge/providers/*.yaml"]
  P4b["Phase 4b — Business YAMLs\nknowledge/business/**/*.yaml"]
  P7["Phase 7 — Coverage Ontology\nknowledge/coverage/"]
  PB["prompt_builder.py\nassemble_for_phase()"]
  QA["QA Plan + Scaffold Prompts"]

  JavaSrc --> P1 --> P2 --> P3 --> P4
  P4 --> P4b --> P7
  P5 --> PB
  P7 --> PB
  P1 --> ES["Elasticsearch indices"]
  P4 --> ES
  ES --> PB --> QA
```

---

## 11. LLM Routing

`configs/llm-routing.yaml` + `platform/qacopilot/llm/router.py`:

**Default chain (`cursor_first`):**
```
cursor_auto → claudecode_sonnet → claudecode_haiku → claude_api → openai → gemini → ollama
```

**Phases** with tier assignment (13 total in `configs/llm-routing.yaml`):
- `diff_summary` (haiku)
- `qa_plan_basic` (sonnet)
- `context_test_plan` (sonnet)
- `testcase_generation` (sonnet, pinned `cursor_first`)
- `repair_patch` (haiku)
- `compile_repair` (haiku, pinned `cursor_first`)
- `memory_update` (haiku)
- `architecture_analysis` (opus)
- `semantic_coverage_reasoning` (opus)
- `adaptive_learning_governance` (opus)
- `api_wrapper_generation` (sonnet, pinned `cursor_first`)

**cursor_auto:** Node script `scripts/cursor_llm_prompt.mjs` + `@cursor/sdk`, model `composer-2`.

Override env vars:
- `QACOPILOT_LLM_CHAIN=cursor_first|cursor_only|claude_only`
- `QACOPILOT_EXECUTION_MODE=local_dev|ci` (ci uses `claude_only`, skips cursor_auto)

---

## 12. Configuration Files

### `configs/services.yaml`

Maps QACopilot service keys → Bitbucket repos, `local_path`, `base_branch`, `jira_component`, `skill_key`.

Optional per-service: `automation_repo`, `automation_base_branch`, `automation_sanity_suite`, `jenkinsmcp_service`.

**Registered services:**
`merchant-status`, `refund-service`, `insta`, `theia`, `ui`, `upi-psp-processor`, `refunds`, `savedcards`, `promo`, `promo-web`, `ads`, `settlement`, `aps`, `sts`, `ats`, `avs`, `coft-center`

### `configs/automation_repos.yaml`

Multi-repo automation support:

| Repo key | Java version | Used by |
|----------|-------------|---------|
| `pgp_automation` | 11 | default |
| `promotions-automation-suite` | 21 | promo |
| `promotions-client` | 21 | promo-web |
| `pg2_settlements_automation` | 8 | ads, settlement, aps, sts |
| `aoa-automation-qa` | 11 | ats, avs |

All four non-default automation repos are cloned under `~/pg_automation/` as of 2026-07-05. Incremental index: `skill index <service> --examples`. Details: `Phase1_Loose_Ends_2026-07-05.md`.

### `configs/integrations.yaml`

- Jira URL: `https://paytmpayments.atlassian.net`
- `checkout_root`: `~/pgRepos`
- `pgp_automation.root`: `~/pg_automation/pgp_automation`
- PR-first thresholds: `pr_analysis_threshold: 0.65`, `hybrid_threshold: 0.40`
- TA doc generation via staging API (`ta_doc.enabled: true`)
- `automation_scaffold.skip_components`: Coft, Settlement, Accounting (skip test generation; deploy + sanity still run)

### `configs/kafka.yaml`

`enabled: true` in repo; 30 topics under `qacopilot.*` prefix (internal worker-map keys use underscores, e.g. `workflow_requested`; actual topic names use dots, e.g. `qacopilot.workflow.requested`).

### `configs/jenkins.yaml`

JenkinsMCP root path, job names, environments, Java version resolution.

### `.env` (not committed)

Required keys: `JIRA_EMAIL`, `JIRA_TOKEN`, `BITBUCKET_*`, LLM API keys, `PGP_AUTOMATION_ROOT`, `QACOPILOT_ES_HOST`, `JENKINSMCP_ROOT`, `QACOPILOT_ORCHESTRATOR_API_KEY`, poller assignees.

---

## 13. External Integrations

| System | Usage |
|--------|-------|
| **Jira** | REST API v3; poller watches "Ready For QA"; dev-status API for branch/PR |
| **Bitbucket** | PR read, scaffold PR push, merge-wait workers |
| **pgp_automation** (and siblings) | Maven compile gate, TestNG output |
| **JenkinsMCP** | Sibling repo; deploy + regression; credentials in JenkinsMCP `.env` |
| **Elasticsearch** | RAG indices |
| **Kafka** | Event bus between workers |
| **Confluence** | Design doc fetch (design_doc worker + TA doc API) |
| **Codion** | Optional dashboard push (`integrations/codion_publisher.py`) |

---

## 14. CLI Surface

From `platform/qacopilot/cli.py`:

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
python main.py skill index|retrieval-stats
python main.py knowledge extract-behavioral|build-coverage
python main.py memory update|show
python main.py metrics show|path
python main.py coverage|allure
python main.py wrapper
```

---

## 15. Outputs & Artifacts

```
outputs/
├── metrics.csv                    # scaffold --write dogfood metrics
├── qacopilot.db (+ -wal/-shm)     # SQLite workflow state, WAL mode
├── context_test/                  # 7-section LLM analysis (per-ticket subdirs)
│   └── test_cases_reviewed_*.md   # clean test case list → Jira comment
├── diffs/full_diff_*.txt          # raw git diff (Kafka mode)
├── qa_plans/                      # per-ticket QA plan output
├── codion_pending/                # self-healing Codion-publish retry queue
├── es_backups/                    # manual Elasticsearch index backups
└── runs/<run_id>/
    ├── run_meta.json
    ├── jira.json
    ├── diff.json
    ├── qa_plan.json
    ├── scaffold.json
    ├── design_doc.json
    ├── deployment.json, verification.json, regression.json
    └── memory.json
```

**Retention:** `core/housekeeping.py` runs as a daemon thread (started from the FastAPI lifespan, 5-min tick): removes `outputs/diffs/full_diff_*.txt` older than `DIFF_RETENTION_DAYS` (default 7d), cleans up git worktrees for runs stuck >`WORKTREE_MAX_AGE_HOURS` (default 6h), and fails stale batches stuck in `context_building`/`generating` past `BATCH_BARRIER_TIMEOUT_HOURS`/`BATCH_GENERATING_TIMEOUT_HOURS` (default 2h/4h). **`qa_plans/`, `context_test/`, and `runs/<run_id>/` have no age-based cleanup** — only explicit delete via API.

**Orchestrator REST API** (`platform/qacopilot/orchestrator/app.py`, ~28 routes):
- `GET /health` — liveness + version
- `POST /workflow`, `GET /workflow`, `GET /workflow/{id}` — trigger/list/status
- `GET /workflow/{id}/events`, `/logs` (incremental tail), `/artifacts`, `/tokens` — per-run detail
- `GET /runs/{id}/verification` — per-service ArgoCD verification rows
- `DELETE /workflow/{id}`, `POST /workflow/delete` — delete (requires API key)
- `POST /workflow/{id}/retry`, `/cancel` — retry / cooperative cancel
- `POST /batch`, `GET /batch`, `GET /batch/{id}`, `POST /batch/{id}/retry` — multi-Jira batch runs
- `GET /dlq`, `POST /dlq/{id}/requeue` — dead letter queue
- `GET /retrieval/stats`, `/retrieval/baseline` — ES index/retrieval observability (not yet surfaced in UI)
- `GET /knowledge/candidates`, `POST /knowledge/candidates/{rank}/review`, `GET /knowledge/summary` — Golden Test review (writes `knowledge/golden_tests/review_log.yaml` with reviewer + timestamp per decision)
- `GET /ui`, `GET /ui/{path}` + `/ui/assets` mount — browser dashboard (SPA)

---

## 16. Frontend (React)

Built with Vite; served at `/ui` from `platform/qacopilot/static/`.

Routes in `frontend/src/App.tsx`:

| Route | Page |
|-------|------|
| `/` | Dashboard |
| `/runs`, `/runs/:runId` | Workflow runs |
| `/batches`, `/batches/:batchId` | Batch runs |
| `/dlq` | Dead letter queue |
| `/deployments` | Deployments — **stub, placeholder only** |
| `/agents` | Agents — **stub, placeholder only** |
| `/kafka` | Kafka events — **stub, placeholder only** |
| `/reports` | Reports — **stub, placeholder only**; backend `/retrieval/stats`+`/retrieval/baseline` already exist, unconsumed |
| `/settings` | Settings — orchestrator API key entry |
| `/knowledge` | Golden Test Review — reviewer name/email required before approve/reject/skip |

Sidebar (`Sidebar.tsx`) is the primary nav; `Layout.tsx` also renders a secondary top-bar nav with a partial, overlapping link set — see `docs/newUI.md` for full frontend detail.

---

## 17. Poller (Optional Automation)

`orchestrator/poller.py`:

- Polls Jira every 60 seconds
- **Pass 1:** Direct tasks — status "Ready For QA", assignee = `POLLER_TASK_ASSIGNEE`
- **Pass 2:** Epic children — Epic assignee = `POLLER_EPIC_ASSIGNEE`, child tasks filtered
- Launches `automate.py` (max 1 concurrent)
- State persisted in `orchestrator/poller_state.json`
- On success: transitions ticket, triggers full pipeline, reassigns ticket

---

## 18. Architecture Diagrams

### System overview

```mermaid
flowchart TB
  subgraph triggers [Triggers]
    CLI["CLI: main.py run / jira / scaffold"]
    REST["REST: POST /workflow"]
    UI["Browser: GET /ui on :8000"]
    Poller["poller.py — optional"]
  end

  subgraph orch [Orchestrator]
    FastAPI["FastAPI :8000\nplatform/qacopilot/orchestrator/app.py"]
    SQLite["SQLite outputs/qacopilot.db"]
    FS["outputs/runs/"]
    DLQ["DLQ consumer + requeue"]
  end

  subgraph exec [Execution]
    Kafka["Kafka workers x17\nplatform/qacopilot/workers/"]
    Direct["PipelineRunner in-process\nwhen Kafka off"]
  end

  subgraph knowledge [Knowledge]
    Skills["skills/services/"]
    KIL["knowledge/ YAMLs"]
    ES["Elasticsearch RAG"]
    Memory["memory/*.md"]
  end

  subgraph external [External Systems]
    Jira
    Bitbucket
    JenkinsMCP
    AutomationRepos["pgp_automation + sibling repos"]
  end

  triggers --> FastAPI
  FastAPI --> Kafka
  FastAPI --> Direct
  FastAPI --> SQLite
  FastAPI --> FS
  Kafka --> DLQ
  Direct --> FS

  Kafka --> Jira
  Kafka --> Bitbucket
  Kafka --> JenkinsMCP
  Kafka --> AutomationRepos

  Skills --> ES
  KIL --> ES
  ES --> Kafka
  Skills --> Kafka
  KIL --> Kafka
  Memory --> Kafka
```

### Package structure

```
QACopilot/
├── main.py
├── configs/
│   ├── services.yaml
│   ├── automation_repos.yaml
│   ├── integrations.yaml
│   ├── kafka.yaml
│   ├── jenkins.yaml
│   └── llm-routing.yaml
├── platform/qacopilot/
│   ├── cli.py
│   ├── agents/           # jira, repo, pr, context_test, scaffold, test_impl, jenkins, memory...
│   ├── commands/         # jira, repo, diff, qa, scaffold, run, serve, workers, skill, knowledge...
│   ├── core/             # config, context_loader, prompt_builder, compile_gate, test_parser...
│   ├── workers/          # 17 Kafka workers
│   ├── orchestrator/     # app.py, state.py, publisher.py, runner.py, dlq_consumer.py
│   ├── retrieval/        # indexer, context_assembler, coverage_graph, learned_indexer...
│   ├── llm/              # router, providers (claude, openai, gemini, ollama, cursor_auto)
│   ├── skill_learning/   # auto-promoter, patch proposer, overlay pruner...
│   ├── integrations/     # jenkinsmcp client, ta_doc_client, codion_publisher
│   ├── skills/           # skill_loader, provider_matcher
│   ├── events/           # schema.py (QACopilotEvent)
│   └── static/           # built frontend assets
├── skills/services/      # per-service cookbooks, flows, java-api-index
├── knowledge/            # KIL YAMLs
├── memory/               # per-service .md
├── outputs/              # artifacts, metrics, SQLite
├── frontend/             # React/Vite source
└── orchestrator/         # poller.py, poller_state.json
```

### Trigger → output data flow

```mermaid
sequenceDiagram
  participant User
  participant Orch as FastAPI Orchestrator
  participant Kafka
  participant Workers
  participant LLM
  participant ES as Elasticsearch
  participant AutoRepo as Automation Repo
  participant BB as Bitbucket
  participant Jenkins as JenkinsMCP

  User->>Orch: POST /workflow {jira_id, full: true}
  Orch->>Kafka: workflow.requested
  Kafka->>Workers: JiraWorker
  Workers->>Workers: RepoWorker → DiffWorker
  Workers->>ES: RetrievalEnrichmentWorker (parallel)
  Workers->>LLM: QAWorker → ContextTestAgent
  LLM-->>Workers: 7-section QA plan + test cases
  Workers->>Kafka: qa.plan.done
  Kafka->>Workers: ScaffoldWorker
  Workers->>LLM: TestImplAgent (if --implement)
  Workers->>AutoRepo: Write Java + TestNG XML
  Workers->>AutoRepo: mvn test-compile (compile gate)
  Workers->>BB: Raise PR [Codion]
  Workers->>Kafka: scaffold.done
  Kafka->>Workers: PRMergeWait → ConfigPR → Deploy
  Workers->>Jenkins: Deploy + regression
  Workers->>Workers: MemoryWorker
  Workers->>Orch: memory.updated → run completed
  Orch-->>User: GET /workflow/{run_id} status=completed
```

---

## 19. Key Docs in Repo

| Doc | Content |
|-----|---------|
| `PROJECT_CONTEXT.md` | Product overview + PG framework reference |
| `RUNBOOK.md` | New environment setup (Docker, ES, Kafka, workers) |
| `docs/OverallFlow.md` | E2E workflow, commands, troubleshooting |
| `docs/FunctionalityWalkthrough.md` | Module architecture walkthrough |
| `docs/Architecture_phasewise.md` | Kafka architecture, phases 1–15 + RAG |
| `docs/KIL_Phase1_to_Phase4.md` | Knowledge Intelligence Layer phases |
| `docs/QAPlan_Context_Gaps_Analysis.md` | Context gap analysis |
| `docs/MIDSolution_handoff.md` | MID solution handoff |
| `docs/ES_SYNC_GUIDE.md` | Elasticsearch sync guide |
| `docs/GoldenTest_Update_Guide.md` | Golden test update guide |

---

## 20. Automation Repo Resolution

Resolution order for the default `pgp_automation` path:

1. Environment variable `PGP_AUTOMATION_ROOT`
2. `configs/integrations.yaml` → `pgp_automation.root`
3. Auto-detect: if QACopilot sits next to `pgp_automation` in the same parent directory

For multi-repo services:
1. `configs/services.yaml` → `automation_repo: <key>`
2. `configs/automation_repos.yaml` → repo definition (root, java_version, suite paths, compile command)

Compile gate uses `JAVA_HOME` resolved from `java_homes` map, `QACOPILOT_JAVA_HOME_{N}` env, or macOS `/usr/libexec/java_home`.

---

## Governance

- Do not commit `.env` or API tokens.
- Generated suggestions default under `outputs/`; human review before merging tests.
- Service repos never clone inside QACopilot/.
- `DELETE /workflow/{run_id}` requires `QACOPILOT_ORCHESTRATOR_API_KEY`.
- SQLite runs in WAL mode for concurrent PipelineRunner threads.

---

*Document location: `QACopilot/new_doc/COPilot_cur_context.md`*  
*Based on codebase traversal as of 2026-07-05 — Phase 1 loose ends complete (pg2/aoa repos + 6-service index + A/B eval). Prior baseline: 2026-06-29.*
