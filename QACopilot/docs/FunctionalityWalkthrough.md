# QACopilot Module — Functionality Walkthrough

## What it is

**QACopilot** automates the SDLC path from a **Ready for QA** Jira ticket to **automation PR + optional deploy/regression**, without editing production service Java unless you explicitly run scaffold/write flows. It is **not** the TestNG codebase itself—that lives in one or more **automation repos** (default: sibling `pgp_automation`), resolved via `configs/automation_repos.yaml`, optional per-service mapping in `configs/services.yaml`, or legacy `PGP_AUTOMATION_ROOT` / `configs/integrations.yaml`.

Primary docs to drill deeper:

- [`PROJECT_CONTEXT.md`](../PROJECT_CONTEXT.md)
- [`OverallFlow.md`](OverallFlow.md)
- [`../RUNBOOK.md`](../RUNBOOK.md)

---

## Repository layout

| Area | Role |
|------|------|
| `main.py` | CLI entry: `python main.py --help` |
| `platform/qacopilot/` | Core Python package: agents, workers, orchestrator, LLM, retrieval |
| `configs/` | `services.yaml`, `automation_repos.yaml`, `integrations.yaml`, `kafka.yaml`, `jenkins.yaml`, `llm-routing.yaml` |
| `skills/` | Per-service knowledge: cookbook, flows, java-api-index, forbidden-tokens, demos |
| `memory/` | Per-service markdown memory updated after runs |
| `outputs/` | QA plans, diffs, run artifacts, `metrics.csv` |
| `frontend/` | Vite UI (also served via orchestrator static) |
| `orchestrator/poller.py` | Optional Jira watcher |
| `.env` | Secrets and runtime flags (Jira, Bitbucket, LLM, ES, Codion) |

Service **application repos** clone under `git.checkout_root` (e.g. `~/pgRepos`)—never inside QACopilot.

**Automation repos (Path B — multi-repo):** Define repos in `configs/automation_repos.yaml` (root, base branch, **java_version**, Java paths, suite temp dir, compile command). Map each QACopilot service with optional `automation_repo: <key>` in `configs/services.yaml`. Many services can share one repo (many-to-one); use `automation_base_branch` / `automation_java_version` when they differ on the same repo. Repo `root` may be a sibling folder under the `pg_automation` monorepo. **Compile gate** runs Maven with `JAVA_HOME` for that repo's `java_version` (via `java_homes`, `QACOPILOT_JAVA_HOME_{N}`, or macOS `/usr/libexec/java_home`). When omitted, `default_automation_repo` is used.

Registered automation repos (sibling to `qacopilot/`): `promotions-automation-suite` (Promo, Java 21), `promotions-client` (promo-web, Java 21), `pg2_settlements_automation` (ADS/Settlement/APS/STS, Java 8), `aoa-automation-qa` (ATS/AVS, Java 11), `pgp_automation` (default, Java 11).

---

## How you run it (two modes)

```mermaid
flowchart TB
  subgraph triggers [Triggers]
    CLI["CLI: main.py run / jira / scaffold ..."]
    REST["REST: POST /workflow"]
    UI["Browser: GET /ui on :8000"]
    Poller["poller.py - optional"]
  end

  subgraph exec [Execution]
    Orch["FastAPI orchestrator\nSQLite + outputs/runs/"]
    Kafka["Kafka workers - 16 threads"]
    Direct["PipelineRunner in-process\nwhen Kafka off"]
  end

  CLI --> Orch
  REST --> Orch
  UI --> Orch
  Poller --> automate.py --> Orch

  Orch -->|kafka enabled| Kafka
  Orch -->|kafka disabled| Direct
```

| Mode | When to use | Observability |
|------|-------------|---------------|
| **CLI stage-by-stage** | Debug one step (`jira analyze`, `diff`, `qa plan`, `scaffold`) | Terminal + `outputs/` |
| **Orchestrator** | Full ticket run | `http://localhost:8000/health`, `/ui`, SQLite `workflow_runs`, `outputs/runs/<run_id>/` |

`python main.py run PG-1234 --full` creates a run; with Kafka on it publishes `workflow.requested`; with Kafka off `platform/qacopilot/orchestrator/runner.py` (`PipelineRunner`) runs agents sequentially in a thread.

---

## End-to-end pipeline (logical stages)

Human-facing flow from [`OverallFlow.md`](OverallFlow.md):

1. **Jira** — Fetch ticket, branch, PR URL, comments (`JiraAgent` / `core/jira_client.py`)
2. **Repo** — Checkout feature branch under `~/pgRepos` (`RepoAgent`, `configs/services.yaml`)
3. **Diff** — Git diff vs base; optional **PR-first** path scores Bitbucket PR sufficiency before falling back to raw diff (`PRAgent`, `core/pr_sufficiency.py`)
4. **QA plan** — `ContextTestAgent` / `QAAgent`: 7-section analysis + test cases; Jira comment branding **Codion**
5. **Scaffold** — Writes TestNG Java + suite XML into `pgp_automation`; optional full LLM implement; **compile gate** (`mvn test-compile`); repair loops; raises Bitbucket PR (**Codion** branding)
6. **Deploy** (optional) — Via **JenkinsMCP** (`JenkinsAgent`, `integrations/jenkinsmcp/client.py`): deploy service + trigger regression
7. **Memory** — `MemoryAgent` updates `memory/<service>.md` after deployment terminal event (Kafka) or after scaffold (CLI)

---

## Kafka worker pipeline (orchestrator mode)

When `configs/kafka.yaml` has `enabled: true` and workers are running (`python main.py workers start`), work flows through **29 topics** as events (`platform/qacopilot/events/schema.py` — `QACopilotEvent`).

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

  WR --> JiraW --> JF
  JF --> RepoW --> RR
  RR --> DiffW --> DD
  DD --> QAW --> QP
  DD -.->|parallel prefetch| RetW
  QP --> ScaffoldW --> SD
  SD --> PRMergeW --> PM
  PM --> ConfigPRW --> CPR
  CPR --> ConfigMergeW --> CPM
  CPM --> DeployW --> DEP
  DEP --> DepVerW --> DV
  DV --> RegTrigW --> REG
  REG --> JiraCompW --> DC
  DC --> MemoryW --> MU
```

Worker registry: `platform/qacopilot/commands/workers_cmd.py` (`_WORKER_MAP`). Notable extras beyond the happy path:

- **context_barrier** — Batch/multi-ticket coordination before generation
- **retrieval** — On `diff.done`, pre-fetches ES context into cache for scaffold/QA
- **deployment_manual** — CLI/UI triggered deploy on `deployment.requested`
- **jira_completion** — Post-regression Jira updates before memory gate

Failed messages go to **DLQ** (`qacopilot.dlq`); orchestrator can requeue from UI/API.

---

## Agents (business logic)

Each **worker** is thin Kafka I/O; **agents** hold LLM and domain logic under `platform/qacopilot/agents/`:

| Agent | Responsibility |
|-------|----------------|
| `JiraAgent` | Ticket fetch, dev-status branch/PR |
| `RepoAgent` | Clone/checkout/sync service repos |
| `PRAgent` | Diff generation + LLM summary |
| `ContextTestAgent` / `QAAgent` | Full QA plan and test-case list |
| `ScaffoldAgent` | Branch in pgp_automation, generate Java/XML, PR, compile gate, repair |
| `JenkinsAgent` | Deploy + suite via JenkinsMCP PipelineManager |
| `DeploymentVerificationAgent` | Post-deploy checks |
| `MemoryAgent` | Service memory markdown |
| `CoverageAgent` / `AllureAgent` | Coverage notes and Allure hooks |

---

## RAG / skills layer

When Elasticsearch is up (`QACOPILOT_ES_HOST`, Docker per RUNBOOK):

- **Index**: `python main.py skill index --all` chunks cookbooks, flows, java APIs from `skills/services/<service>/`
- **Retrieve**: `retrieval/context_assembler.py` injects budget-capped context into scaffold/QA prompts
- **Learn**: `retrieval/learned_indexer.py` feeds successful runs back into ES
- **Coverage graph**: `retrieval/coverage_graph.py` tracks scenario gaps

If ES is down, pipeline **falls back to file-based skills** with no hard stop.

---

## LLM routing

`llm/router.py` + `configs/llm-routing.yaml` resolve providers per **phase** (diff, qa, scaffold, repair) with chains: Claude API, Gemini, OpenAI, Ollama, **cursor_auto** (Node `scripts/cursor_llm_prompt.mjs` + `@cursor/sdk`). Typical env: `QACOPILOT_LLM_CHAIN=cursor_first`.

Concurrency capped via `LLM_MAX_CONCURRENCY`; usage tracked in `core/token_tracker.py`.

---

## External integrations

| System | How QACopilot uses it |
|--------|------------------------|
| **Jira** | REST API; poller watches Ready for QA |
| **Bitbucket** | PR read, scaffold PR push, merge-wait workers |
| **pgp_automation** | Maven test-compile gate, TestNG output |
| **JenkinsMCP** | Sibling `jenkinsmcp/`; credentials in `jenkinsmcp/.env`; path via `JENKINSMCP_ROOT` or `configs/jenkins.yaml` |
| **Elasticsearch** | RAG indices |
| **Kafka** | Event bus between workers |
| **Codion** | Optional dashboard push (`integrations/codion_publisher.py`) |

---

## CLI surface (by command group)

From `platform/qacopilot/cli.py`:

- **`jira`** — `analyze`, `scan`, `ready-for-qa`
- **`repo`** — `clone`, `checkout`, `sync`, `pull`
- **`diff`** — Per-ticket diff + summary
- **`qa plan`** — Context test / QA plan (`--full` for LLM)
- **`scaffold`** — Generate automation (`--write`, `--implement`, compile gate flags)
- **`run`** — Start orchestrated workflow
- **`batch`** — Multi-ticket runs
- **`serve`** — FastAPI on :8000
- **`workers`** — `start`, `list`, `init-topics`
- **`deploy`** — Manual Jenkins pipeline trigger / status
- **`skill`** — `index`, `retrieval-stats`
- **`memory`**, **`coverage`**, **`allure`**, **`metrics`**

---

## Orchestrator API and UI

`platform/qacopilot/orchestrator/app.py` exposes:

- `POST /workflow` — Start run (metadata: `llm`, `full`, `max_repair_attempts`, `compile_gate_enabled`, …)
- `GET /workflow`, run detail, artifacts, logs
- `POST /workflow/{run_id}/retry`, cancel, delete (API key when `QACOPILOT_ORCHESTRATOR_API_KEY` set)
- `GET /ui` — Alpine dashboard from `platform/qacopilot/static/`

State: SQLite WAL (`orchestrator/state.py`) + per-run filesystem under `outputs/runs/`.

---

## Optional automation: poller

`orchestrator/poller.py` polls Jira every 60s for assignee/component filters, then invokes `orchestrator/automate.py` (transition → full pipeline → Jira sign-off). Start only when you want unattended pickup:

```bash
cd orchestrator
nohup python poller.py > /tmp/qacopilot_poller.log 2>&1 &
```

---

## Suggested reading order

1. [`OverallFlow.md`](OverallFlow.md) — stage-by-stage commands
2. [`pilotJenkins.md`](pilotJenkins.md) — deploy/regression integration
3. [`Architecture_phasewise.md`](Architecture_phasewise.md) — phased design + RAG
4. [`OrchestratorCommands.md`](OrchestratorCommands.md) — ops commands
