# Jenkins Agent — AI-Powered Jenkins CI/CD Assistant

An agentic AI assistant that manages Jenkins through natural language. Available as both an **MCP server** (for Cursor, Claude Desktop, VS Code) and a standalone **CLI** (powered by Google Gemini).

It can list jobs, trigger builds, read logs, diagnose failures, search deployment history, run full regression deployments, and abort builds — all from a conversational interface.

**Two modes:**
- **MCP Server** (`server.py`) — exposes 24 tools, 3 resources, 4 prompts as a standard MCP endpoint. Any MCP-compatible client can connect (stdio or SSE). Supports `deploy_service` for single-call deployments and `run_pipeline` for end-to-end deploy+test workflows.
- **CLI Agent** (`main.py`) — standalone Gemini-powered terminal agent with 14 tools (non-blocking regression via `get_regression_status` polling).

---

## Table of Contents

- [MCP Setup (Cursor / Claude Desktop)](#mcp-setup)
- [Architecture Overview](#architecture-overview)
- [How It Works — End-to-End Flow](#how-it-works--end-to-end-flow)
- [Module Reference](#module-reference)
- [Project Structure](#project-structure)
- [Quick Start (CLI)](#quick-start-cli)
- [Usage](#usage)
- [Available Tools (LLM Actions)](#available-tools-llm-actions)
- [Safety Guardrails](#safety-guardrails)
- [Configuration](#configuration)
- [Testing](#testing)
- [Current Capabilities](#current-capabilities)
- [Future Enhancements](#future-enhancements)

---

## MCP Setup

**Standalone (recommended):** see [../STANDALONE.md](../STANDALONE.md) — run `./start-mcp.sh` (stdio) or `./start-mcp.sh --sse` (HTTP). No machine-specific paths; credentials only in `.env`.

### For Cursor

A `.cursor/mcp.json` points at `start-mcp.sh` (no secrets in JSON). After opening the JenkinMCP project in Cursor:

1. Go to **Settings → MCP** and verify `jenkins-agent` appears as a server
2. Toggle it **on** — Cursor will start the server automatically
3. In any chat (Agent mode), ask naturally:

```
Which branch is deployed on theia qa12?
Trigger build for mapping-service on ite with branch RU_2_Feb_2026
Run regression deployment on qa12 with branch hotfix/payment
```

Cursor will discover and call the Jenkins tools automatically.

### For Claude Desktop

Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "jenkins-agent": {
      "command": "/path/to/jenkins-agent/venv/bin/python",
      "args": ["/path/to/jenkins-agent/server.py"],
      "env": {
        "JENKINS_URL": "http://your-jenkins:8080/",
        "JENKINS_USER": "your-user",
        "JENKINS_API_TOKEN": "your-token",
        "AWS_ACCOUNT_ID": "your-account-id"
      }
    }
  }
}
```

### MCP Server Details

| Item | Count | Examples |
|---|---|---|
| **Tools** | 24 | `list_jobs`, `trigger_build`, `run_regression`, `get_console_log`, `deploy_service`, `run_pipeline` |
| **Resources** | 3 | `jenkins://services`, `jenkins://regression/pipeline`, `jenkins://regression/jobs` |
| **Prompts** | 4 | `regression_deploy`, `check_deployment`, `diagnose_failure` |

```
MCP Architecture:

┌──────────────────────┐     stdio      ┌──────────────────────┐
│  Cursor / Claude     │◄──────────────►│  server.py           │
│  (LLM + UI)          │                │    ├─ jenkins_client  │
│                      │                │    ├─ guardrails      │
│                      │                │    ├─ regression      │
│                      │                │    └─ services        │
└──────────────────────┘                └──────────────────────┘
```

---

## Architecture Overview

```
┌──────────────────────────────────────────────────────────────────────────┐
│                         main.py (CLI Entry Point)                        │
│   Parses args → validates config → creates JenkinsAgent → starts REPL    │
└──────────────────────────────┬───────────────────────────────────────────┘
                               │ creates
                               ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                     agent.py — JenkinsAgent                              │
│                                                                          │
│   ┌───────────────┐   ┌─────────────────┐   ┌────────────────────────┐  │
│   │  Gemini LLM   │   │  tool_schemas   │   │   Conversation Memory  │  │
│   │  (API client) │   │  (13 function   │   │   (sliding window,     │  │
│   │               │   │   declarations) │   │    max 40 turns)       │  │
│   └───────┬───────┘   └────────┬────────┘   └────────────────────────┘  │
│           │                    │                                         │
│           │    Observe → Think → Act loop                                │
│           │    (up to 15 iterations per request)                         │
│           ▼                    ▼                                         │
│   ┌─────────────────────────────────────────────────────────────────┐   │
│   │              dispatcher.py — execute_tool()                      │   │
│   │   Routes function calls → serializes results → handles errors   │   │
│   └──────────┬──────────────────┬──────────────────┬────────────────┘   │
└──────────────│──────────────────│──────────────────│────────────────────┘
               │                  │                  │
     ┌─────────▼────────┐ ┌──────▼───────┐ ┌────────▼────────────┐
     │  jenkins_client   │ │  guardrails  │ │  service_registry   │
     │                   │ │              │ │  + cascade_rules    │
     │  • list_jobs      │ │  • Allowlist │ │                     │
     │  • get_job_info   │ │  • Rate lim  │ │  • lookup_service   │
     │  • get_build_*    │ │  • Approval  │ │  • list_services    │
     │  • trigger_build  │ │    callback  │ │  • fill_reactive    │
     │  • abort_build    │ │  • Abort     │ │    _params          │
     │  • find_builds_*  │ │    guard     │ │                     │
     │  (HTTP + retry)   │ │              │ │  (services.json)    │
     └────────┬──────────┘ └──────────────┘ └─────────────────────┘
              │
              ▼
     ┌──────────────────┐
     │  Jenkins Server   │
     │  (REST API)       │
     └──────────────────┘
```

---

## How It Works — End-to-End Flow

### Startup Sequence

```
1. main.py → config.py
   AppConfig loads .env via python-dotenv
   Validates JENKINS_URL, JENKINS_USER, JENKINS_API_TOKEN, GEMINI_API_KEY
   Initializes logging (LOG_LEVEL from .env)

2. main.py → JenkinsAgent.__init__()
   ├── Creates genai.Client (Gemini API)
   ├── Creates JenkinsClient (HTTP session with retry adapter)
   ├── Creates Guardrails (allowlist, rate limit, approval callback)
   ├── Calls build_dispatch() to wire tools → callables
   │     ├── dispatcher.py imports cascade_rules.py (builds rules from AWS_ACCOUNT_ID)
   │     └── dispatcher.py imports service_registry.py (loads services.json)
   └── Loads tool_schemas.py (13 Gemini function declarations)

3. main.py → run_interactive()
   Enters REPL loop, reading user input
```

### Request Flow (the Agent Loop)

Here's what happens when a user types: **"Which branch is deployed on theia qa12?"**

```
Step 1: USER INPUT
  ┌─────────────────────────────────────────┐
  │  "Which branch is deployed on theia qa12?" │
  └──────────────────┬──────────────────────┘
                     │
                     ▼
Step 2: APPEND TO HISTORY + TRIM
  agent.chat() adds the message to self.contents[]
  _trim_history() keeps only the last 40 turns
                     │
                     ▼
Step 3: CALL GEMINI (with retry)
  ┌──────────────────────────────────────────┐
  │  Gemini receives:                         │
  │  • System prompt (behavior rules)         │
  │  • 13 tool declarations                   │
  │  • Conversation history                   │
  │                                           │
  │  Gemini decides: "I need to call          │
  │  lookup_service first"                    │
  │                                           │
  │  Returns: function_call(                  │
  │    name="lookup_service",                 │
  │    args={"service_name": "theia"}         │
  │  )                                        │
  └──────────────────┬───────────────────────┘
                     │
                     ▼
Step 4: EXECUTE TOOL
  ┌──────────────────────────────────────────┐
  │  dispatcher.execute_tool()                │
  │  → dispatch["lookup_service"](args)       │
  │  → service_registry.lookup_service()      │
  │  → Reads from SERVICES dict               │
  │                                           │
  │  Returns: {                               │
  │    "service": "theia",                    │
  │    "deploy_job": "Preprod-BnR/Deploy-     │
  │                   theia-service-e2e",     │
  │    "env_param": "Profile",               │
  │    "branch_param": "TheiaBranch"          │
  │  }                                        │
  └──────────────────┬───────────────────────┘
                     │
                     ▼
Step 5: FEED RESULT BACK TO GEMINI (iteration 2)
  ┌──────────────────────────────────────────┐
  │  Gemini sees the lookup result.           │
  │                                           │
  │  Decides: "Now I need to search builds    │
  │  for Profile=qa12"                        │
  │                                           │
  │  Returns: function_call(                  │
  │    name="find_builds_by_param",           │
  │    args={                                 │
  │      "job_name": "Preprod-BnR/Deploy-     │
  │                   theia-service-e2e",     │
  │      "param_name": "Profile",            │
  │      "param_value": "qa12"               │
  │    }                                      │
  │  )                                        │
  └──────────────────┬───────────────────────┘
                     │
                     ▼
Step 6: EXECUTE TOOL (Jenkins API)
  ┌──────────────────────────────────────────┐
  │  dispatcher.execute_tool()                │
  │  → dispatch["find_builds_by_param"](args) │
  │  → jenkins_client.find_builds_by_param()  │
  │    1. GET /job/.../api/json?tree=builds   │
  │    2. ThreadPoolExecutor (8 workers)      │
  │       fetches build params in parallel    │
  │    3. Filters for Profile=qa12            │
  │                                           │
  │  Returns: [{                              │
  │    "build": 4410,                         │
  │    "result": "SUCCESS",                   │
  │    "params": {                            │
  │      "Profile": "qa12",                  │
  │      "TheiaBranch": "RU_2_Feb_2026"      │
  │    }                                      │
  │  }]                                       │
  └──────────────────┬───────────────────────┘
                     │
                     ▼
Step 7: FEED RESULT BACK TO GEMINI (iteration 3)
  ┌──────────────────────────────────────────┐
  │  Gemini sees the build data.              │
  │  No more tool calls needed.               │
  │                                           │
  │  Returns TEXT:                             │
  │  "The branch deployed to theia qa12 is   │
  │   **RU_2_Feb_2026** (build #4410,        │
  │   SUCCESS)"                               │
  └──────────────────┬───────────────────────┘
                     │
                     ▼
Step 8: RENDER RESPONSE
  agent.display_response() renders markdown
  in a Rich panel to the terminal
```

### Trigger Build Flow (with guardrails)

```
User: "Deploy theia to ite with branch main"
                     │
                     ▼
  Gemini calls: lookup_service("theia")
  Gemini calls: get_job_parameters("Preprod-BnR/Deploy-theia-service-e2e")
  Gemini asks user to confirm parameters
                     │
  User: "yes"        │
                     ▼
  Gemini calls: trigger_build(job_name=..., params={Profile: "ite", ...})
                     │
                     ▼
  dispatcher._trigger_build()
    │
    ├── cascade_rules.fill_reactive_params()
    │     Adds: env_devops="pgp_ite", env_qa="pgp_ite",
    │           env_namespace="ite", account_id="929265..."
    │
    ├── guardrails.authorize_trigger()
    │     ├── check_job_allowed()     ← allowlist check
    │     ├── check_rate_limit()      ← max 10/min
    │     └── requires_approval()?    ← if protected → callback
    │           └── _terminal_approval() or custom fn
    │
    └── jenkins_client.trigger_build()
          POST /job/.../buildWithParameters
```

---

## Module Reference

| Module | Responsibility | Key Classes / Functions |
|---|---|---|
| `main.py` | CLI entry point — arg parsing, REPL loop, connectivity check | `main()`, `run_interactive()`, `check_connectivity()` |
| `config.py` | Loads `.env`, defines typed config dataclasses, sets up logging | `AppConfig`, `JenkinsConfig`, `GeminiConfig`, `SafetyConfig` |
| `agent.py` | Core agent loop — sends messages to Gemini, executes tool calls, manages conversation history | `JenkinsAgent`, `JenkinsAgent.chat()` |
| `tool_schemas.py` | Gemini function declarations (13 tools) — what the LLM can call | `FUNCTION_DECLARATIONS`, `get_gemini_tools()` |
| `dispatcher.py` | Maps tool names to callables, serializes results, catches errors | `build_dispatch()`, `execute_tool()` |
| `jenkins_client.py` | Jenkins REST API client with retry adapter and thread pool | `JenkinsClient` (10 methods) |
| `guardrails.py` | Safety — allowlist, rate limit, human approval (pluggable callback) | `Guardrails`, `GuardrailError` |
| `service_registry.py` | Loads `services.json`, resolves service names to Jenkins job paths | `lookup_service()`, `list_services()` |
| `cascade_rules.py` | Auto-fills Jenkins Active Choices Reactive Parameters from Profile | `build_cascade_rules()`, `fill_reactive_params()` |
| `regression.py` | Regression deployment orchestrator — pipeline definition + RegressionRunner | `RegressionRunner`, `REGRESSION_PIPELINE`, `REGRESSION_JOBS` |
| `actions.py` | Write operations — trigger_build and abort_build with guardrail wiring | `trigger_build()`, `abort_build()` |
| `store.py` | SQLite persistence for regression/codecoverage run state | `RunStore`, `get_store()` |
| `codecoverage.py` | 3-step CodeCoverage workflow orchestrator | `CodeCoverageRunner`, `COVERAGE_STEPS` |
| `pipeline.py` | Deploy+test pipeline orchestrator — two modes (targeted pre-deploy or full regression); `test_params` (e.g. `SuiteFileName`) stored on `_PipelineState` and applied in `_phase_test()` | `PipelineManager`, `_PipelineState` |
| `server.py` | MCP server — exposes 24 tools, 3 resources, 4 prompts via MCP protocol | `mcp` FastMCP instance |
| `tools.py` | Backward-compatible re-export facade (delegates to the modules above) | — |
| `services.json` | JSON mapping of 39 service names to their Jenkins build/deploy jobs | — |

### Call Graph

```
main.py
 └── AppConfig (config.py)
 └── JenkinsAgent (agent.py)
      ├── genai.Client                    ← Gemini API
      ├── JenkinsClient (jenkins_client.py)
      │    └── requests.Session           ← Jenkins REST API (with retry)
      ├── Guardrails (guardrails.py)
      │    └── approval_fn callback       ← pluggable (terminal default)
      ├── get_gemini_tools (tool_schemas.py)
      │    └── FUNCTION_DECLARATIONS      ← 13 tool definitions
      └── build_dispatch (dispatcher.py)
           ├── JenkinsClient methods      ← read operations (direct)
           ├── _trigger_build             ← write op (guarded)
           │    ├── fill_reactive_params (cascade_rules.py)
           │    └── guardrails.authorize_trigger
           ├── _abort_build               ← write op (guarded)
           │    └── guardrails.authorize_abort
           ├── lookup_service (service_registry.py)
           └── list_services (service_registry.py)
```

---

## Project Structure

```
jenkins-agent/
├── main.py                CLI entry point (interactive + one-shot)
├── agent.py               Agent loop: observe → think → act (Gemini)
├── config.py              Configuration from .env + logging setup (ServerConfig added)
├── tool_schemas.py        Gemini function declarations (13 CLI tools)
├── dispatcher.py          Tool dispatch table + execute_tool (CLI: 13 tools)
├── jenkins_client.py      Jenkins REST API client (HTTP + retry + threading)
├── guardrails.py          Safety: allowlist, rate limit, approval gate
├── service_registry.py    Service name → Jenkins job mapping
├── cascade_rules.py       Reactive parameter auto-derivation
├── regression.py          Regression deployment orchestrator (pipeline + runner)
├── codecoverage.py        3-step CodeCoverage workflow orchestrator
├── pipeline.py            Deploy+test pipeline orchestrator (targeted or full regression)
├── actions.py             Guarded write operations (trigger_build, abort_build)
├── store.py               SQLite run persistence (survives server restarts)
├── server.py              MCP server entry point (24 tools, 3 resources, 4 prompts)
├── tools.py               Re-export facade (backward compatibility)
├── Dockerfile             Container image for SSE deployment
├── connect_agent.py       Standalone SSE client demo script
├── services.json          39 service-to-job mappings
├── regression_config.json Editable per-job parameter config for regression pipeline
├── requirements.txt       Python dependencies (flexible)
├── requirements.lock      Pinned versions (reproducible)
├── .gitignore             Prevents .env / __pycache__ from being committed
├── examples/
│   └── connect_agent.py   Python MCP client over SSE example
└── tests/
    ├── test_cascade_rules.py   7 tests — parameter derivation
    ├── test_guardrails.py      12 tests — allowlist, rate limit, approval, abort
    ├── test_job_path.py        4 tests — folder path conversion
    └── test_execute_tool.py    7 tests — dispatcher error handling
                                ─────
                                32 tests total
```

---

## Quick Start (CLI)

```bash
cd jenkins-agent

# Create a virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configure credentials
cp .env.example .env
# Edit .env with your Jenkins URL, API token, and Gemini API key

# Verify connectivity
python main.py --check

# Start the interactive CLI agent
python main.py

# --- OR start as an MCP server ---
python server.py                              # stdio (for Cursor / Claude Desktop)
SERVER_TRANSPORT=sse python server.py         # SSE on http://0.0.0.0:9001/sse
```

---

## Usage

### Interactive Mode

```bash
python main.py
```

Then type natural language requests:

```
you> list all jobs
you> what's the status of theia's last build?
you> why did build 4410 on theia fail?
you> which branch is deployed on qa12 for insta?
you> deploy theia to ite with branch RU_2_Feb_2026
you> abort build 4815 on theia
you> what services do you know about?
you> what's in the build queue right now?
```

### One-Shot Mode

```bash
python main.py -q "which branch is on qa12 for theia?"
```

### Connectivity Check

```bash
python main.py --check
```

### Commands

| Command | Description |
|---|---|
| `/reset` | Clear conversation history |
| `/quit` | Exit the agent |

---

## Available Tools (LLM Actions)

The CLI agent has 14 tools. MCP server exposes 24 tools (adds `deploy_service`, CodeCoverage workflow tools, and Pipeline orchestrator tools).

| Tool | Type | Description |
|---|---|---|
| `lookup_service` | Registry | Resolve service name → Jenkins job paths + param names |
| `list_services` | Registry | List all 43 known services and their jobs |
| `list_jobs` | Read | List all Jenkins jobs recursively (folder-aware) |
| `get_job_info` | Read | Detailed info on a specific job |
| `get_job_parameters` | Read | Parameter definitions (names, types, defaults, choices) |
| `get_build_status` | Read | Result, duration, and URL for a build |
| `get_build_params` | Read | Parameters used for a specific build |
| `get_console_log` | Read | Console output (last 3000 chars) |
| `find_builds_by_param` | Read | Search builds by parameter value (threaded, 8 workers) |
| `get_queue_info` | Read | Items currently in the build queue |
| `trigger_build` | Write | Queue a new build (guarded: allowlist + rate limit + approval) |
| `abort_build` | Write | Stop a running build (guarded: allowlist + approval) |
| `run_regression` | Orchestrate | Start regression deployment in background — 17 services, 3 phases. Returns `run_id` immediately; poll with `get_regression_status` |
| `get_regression_status` | Orchestrate | Poll live progress of a background regression run by `run_id` |

**MCP-only tools (not available in CLI mode):**

| Tool | Type | Description |
|---|---|---|
| `deploy_service` | Deploy | Single-call: resolve service + auto-fill cascade params + trigger — no prior lookup needed |
| `list_regression_runs` | Regression | List all regression runs (in-memory + persisted) |
| `start_codecoverage` | CodeCoverage | Step 1 — trigger CodeCoverage build |
| `start_codecoverage_uploader` | CodeCoverage | Step 2 — run Uploader for 11 services sequentially |
| `start_jacoco_comparison` | CodeCoverage | Step 3 — run Jacoco comparison for 10 services |
| `get_codecoverage_status` | CodeCoverage | Poll live progress of a CodeCoverage workflow |
| `list_codecoverage_runs` | CodeCoverage | List all CodeCoverage runs |
| `run_pipeline` | Pipeline | Start a deploy→test pipeline. Two modes: targeted pre-deploy (only given services deployed) or full regression (all 17 services). Any pre-deploy failure aborts. |
| `get_pipeline_status` | Pipeline | Poll live phase, per-service results, and test outcome for a pipeline run |
| `list_pipeline_runs` | Pipeline | List all pipeline runs (in-memory + persisted) |

---

## Safety Guardrails

| Guardrail | Description |
|---|---|
| **Job allowlist** | Only jobs in `ALLOWED_JOBS` can be triggered/aborted (empty = allow all) |
| **Protected jobs** | Jobs in `PROTECTED_JOBS` require interactive human approval before trigger or abort |
| **Rate limiting** | Max `MAX_TRIGGERS_PER_MINUTE` build triggers per rolling 60-second window |
| **Iteration cap** | Agent loop stops after 15 Gemini rounds to prevent runaway loops |
| **Conversation cap** | Sliding window trims history to 40 turns to prevent context overflow |
| **Pluggable approval** | Approval callback can be swapped for Slack, web UI, or any non-terminal backend |

---

## Regression Deployment

The agent includes a built-in regression orchestrator that deploys **17 services across 3 phases** with automatic parallel/sequential execution, build monitoring, and failure diagnosis.

### How to Use

```
you> run regression deployment on qa12 with branch RU_2_Feb_2026
```

The agent will confirm the environment and branch, then execute the full pipeline.

### Pipeline Phases

```
Phase 1 — Core Services + Dependents (3 parallel chains)
┌────────────────────────────────────────────────────────┐
│                                                        │
│  Chain A: FF4j ──────────→ Instaproxy (MW+Insta)      │
│                                                        │
│  Chain B: Mapping Service → PG Proxy Notification      │  ← parallel
│                                                        │
│  Chain C: Theia ─────────→ Payment Option Service      │
│                                                        │
│  (Each chain runs the second job as soon as its        │
│   first job finishes — no waiting for other chains)    │
└────────────────────────────────────────────────────────┘
                         │ wait for all
                         ▼
Phase 2 — Service Chains (3 parallel chains, sequential within)
┌────────────────────────────────────────────────────────┐
│                                                        │
│  Chain D: MerchantStatus → Refund → SavedCard          │
│                                                        │
│  Chain E: Notification Queue → Communication Gateway   │  ← parallel
│                                                        │
│  Chain F: Subscription → Link Service                  │
│                                                        │
└────────────────────────────────────────────────────────┘
                         │ wait for all
                         ▼
Phase 3 — UI Deployments (sequential)
┌────────────────────────────────────────────────────────┐
│                                                        │
│  PaymentPlus App → MerchantPGPUI Client →              │
│  CheckoutJS → MerchantPGPUI Server                     │
│                                                        │
└────────────────────────────────────────────────────────┘
```

### Failure Handling

- If a build **fails**, the agent reads its console log and includes the last 2000 characters in the report
- The **remaining jobs in that chain** are skipped (dependent services won't deploy)
- **Other parallel chains** continue so you see all failures at once
- If any phase has failures, **subsequent phases are skipped entirely**
- The final report includes: succeeded, failed (with log excerpts), and skipped jobs

### All 17 Regression Jobs

| Phase | Job | Label |
|---|---|---|
| 1 | `ff4j-service-fatJar-e2e` | FF4j (FatJar) |
| 1 | `Preprod-BnR/Deploy-mapping-service-e2e` | Mapping Service |
| 1 | `Preprod-BnR/Deploy-theia-service-e2e` | Theia |
| 2 | `Preprod-BnR/middleware+insta-service-e2e` | Instaproxy (MW+Insta) |
| 2 | `Preprod-BnR/Deploy-pgproxy-notification-service-e2e` | PG Proxy Notification |
| 2 | `Preprod-BnR/Deploy-PaymentOptionService-e2e` | Payment Option Service |
| 3 | `Preprod-BnR/merchant-status-service-e2e` | Merchant Status |
| 3 | `Preprod-BnR/refund-service-e2e` | Refund Service |
| 3 | `Preprod-BnR/Deploy-saved-card-service-e2e` | Saved Card |
| 3 | `Preprod-BnR/Deploy-notification-queue-handler-e2e` | Notification Queue |
| 3 | `Preprod-BnR/Deploy-communication-gateway-e2e` | Communication Gateway |
| 3 | `Preprod-BnR/subscription-service-e2e` | Subscription |
| 3 | `Preprod-BnR/link-based-service-e2e` | Link Service |
| 4 | `Preprod-BnR/payment-plus-appui-e2e` | PaymentPlus App UI |
| 4 | `Preprod-BnR/build-merchantpgpui-client-e2e` | MerchantPGPUI Client |
| 4 | `Preprod-BnR/checkoutjs-deployui-e2e` | CheckoutJS |
| 4 | `Preprod-BnR/Deploy-pgp-merchantpgpui-node20-e2e` | MerchantPGPUI Server |

---

## Configuration

All config is read from environment variables (or a `.env` file):

| Variable | Required | Default | Description |
|---|---|---|---|
| `JENKINS_URL` | Yes | — | Base URL of your Jenkins instance |
| `JENKINS_USER` | Yes | — | Jenkins username |
| `JENKINS_API_TOKEN` | Yes | — | Jenkins API token (create at `/me/configure`) |
| `GEMINI_API_KEY` | Yes | — | Google Gemini API key ([AI Studio](https://aistudio.google.com/apikey)) |
| `GEMINI_MODEL` | No | `gemini-2.0-flash` | Gemini model to use |
| `ALLOWED_JOBS` | No | *(empty = all)* | Comma-separated allowlist of job names |
| `PROTECTED_JOBS` | No | *(empty)* | Comma-separated list of jobs requiring approval |
| `MAX_TRIGGERS_PER_MINUTE` | No | `10` | Rate limit for build triggers |
| `AWS_ACCOUNT_ID` | No | *(empty)* | AWS account ID for cascade parameter derivation |
| `LOG_LEVEL` | No | `INFO` | Logging level (DEBUG, INFO, WARNING, ERROR) |
| `SERVER_TRANSPORT` | No | `stdio` | MCP transport: `stdio` (Cursor/Claude Desktop) or `sse` (HTTP agents) |
| `SERVER_HOST` | No | `0.0.0.0` | SSE server bind address |
| `SERVER_PORT` | No | `9001` | SSE server port |
| `MCP_AUTH_TOKEN` | No | *(empty)* | Bearer token for SSE endpoint auth (empty = no auth) |

---

## Testing

```bash
# Run all 32 tests
python -m pytest tests/ -v

# Run a specific test file
python -m pytest tests/test_guardrails.py -v
```

Test coverage:

| Test File | Tests | What It Covers |
|---|---|---|
| `test_cascade_rules.py` | 7 | Parameter derivation, account_id inclusion, immutability |
| `test_guardrails.py` | 12 | Allowlist, rate limit, approval, trigger auth, abort auth |
| `test_job_path.py` | 4 | Folder path conversion (simple, nested, deeply nested) |
| `test_execute_tool.py` | 7 | Dispatch routing, result serialization, error handling |

---

## Current Capabilities

- **Natural language Jenkins management** — ask questions, trigger builds, diagnose failures
- **Single-call deployment** — `deploy_service(name, branch, env)` resolves job, fills all cascade params, triggers in one step
- **Service-aware** — knows 43 services by name and maps them to their Jenkins jobs
- **Regression orchestrator** — deploys 17 services across 4 phases with parallel/sequential execution, build monitoring, and failure diagnosis
- **CodeCoverage workflow** — 3-step pipeline (trigger → uploader → Jacoco comparison) with run-ID tracking
- **Folder-aware** — handles nested Jenkins jobs like `Preprod-BnR/Deploy-theia-service-e2e`
- **Active Choices support** — auto-fills reactive parameters (env_devops, env_qa, env_namespace, account_id) from Profile
- **Parallel build search** — searches up to 100 builds concurrently with 8 threads
- **Safety guardrails** — allowlist, rate limiting, human approval for protected jobs
- **Run persistence** — SQLite store survives server restarts; interrupted runs auto-marked ERROR
- **Pipeline orchestrator** — `run_pipeline` combines deploy + test in one non-blocking workflow; two modes (targeted pre-deploy or full regression) with optional test_branch and test_params
- **Runtime status API** — `/run-status?id=` and `/runs?type=` REST endpoints expose live in-memory run state without RunStore conflicts
- **SSE transport** — MCP server runs in SSE mode (`SERVER_TRANSPORT=sse`) for HTTP agents, LangChain, Claude API
- **Browser UI** — `/ui` endpoint lists all 24 tools with params, accessible without auth
- **Resilient** — retries on Gemini 429s and Jenkins 502/503/504 with backoff
- **Structured logging** — configurable log level, all modules emit structured logs
- **Tested** — 32 unit tests covering critical paths
- **MCP-native** — works as an MCP server with Cursor, Claude Desktop, VS Code, and any MCP client
- **Modular** — split into 16 focused modules with single responsibilities

---

## Future Enhancements

### High Priority

| Enhancement | Description | Effort |
|---|---|---|
| **Slack / Teams integration** | Wrap the agent in a Slack bot so the whole team can use it from chat. The pluggable approval callback already supports this. | 1-2 days |
| **Build polling** | After triggering a build, poll its status until completion and proactively report the result. | 4 hours |
| **Multi-environment comparison** | "Show me what's deployed across all environments for theia" — fetch branches from qa12, ite, staging, prod in parallel and present a matrix. | 4 hours |
| **Pipeline stage visualization** | Parse Jenkins pipeline stages from `/wfapi/` and show pass/fail per stage for faster failure diagnosis. | 1 day |

### Medium Priority

| Enhancement | Description | Effort |
|---|---|---|
| **Rollback support** | "Rollback theia on qa12" — find the last successful deploy and re-trigger with those parameters. | 4 hours |
| **Build history analytics** | "How many builds failed this week?" / "What's the average build time for theia?" | 1 day |
| **Web dashboard UI** | FastAPI + HTMX or React frontend with chat-style UI, build status cards, and pipeline diagrams. | 3-5 days |
| **Persistent conversation history** | Save chat to SQLite so the agent remembers context across restarts. | 4 hours |
| **Scheduled triggers** | "Deploy theia to ite at 2am tonight" — time-based build scheduling. | 1 day |

### Aspirational

| Enhancement | Description | Effort |
|---|---|---|
| **Multi-LLM fallback** | Fall back to OpenAI GPT-4 or local Ollama when Gemini is rate-limited. | 1 day |
| **Audit trail** | Log every trigger/abort to a persistent audit log for compliance. | 4 hours |
| **GitHub/GitLab integration** | "Which PRs are in the branch deployed to qa12?" — bridge CI and source control. | 2-3 days |
| **Auto-diagnosis** | Pattern-match common failure signatures in console logs (OOM, timeout, dependency conflict) and suggest fixes proactively. | 2-3 days |
| **Plugin architecture** | Drop a Python file in `plugins/` to auto-register new tools without modifying core code. | 1-2 days |

---

## Summary

The Jenkins Agent is a **production-grade, agentic AI** that turns natural language into Jenkins API actions. It uses Google Gemini's function calling to autonomously chain multiple API calls together — looking up service mappings, querying build history, reading logs, and triggering deployments — all while enforcing safety guardrails.

The architecture follows clean separation of concerns: the LLM layer (`agent.py`, `tool_schemas.py`) is decoupled from the Jenkins layer (`jenkins_client.py`, `service_registry.py`) via a dispatcher (`dispatcher.py`), with safety (`guardrails.py`) and configuration (`config.py`, `cascade_rules.py`) as independent modules. This makes each piece independently testable, replaceable, and extensible.

**Key numbers:** 24 MCP tools | 13 CLI tools | 3 resources | 4 prompts | 43 services | 32 tests | 16 modules | 3 safety guardrails | 17-service regression pipeline | pipeline orchestrator (deploy→test) | 3 modes (MCP stdio + SSE + CLI)
