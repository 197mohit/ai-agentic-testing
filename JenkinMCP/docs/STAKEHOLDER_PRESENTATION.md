# Jenkins AI Agent — Stakeholder Presentation

**AI-Powered CI/CD Operations Assistant**
**Author:** Ajeesh Nair | **Date:** May 2026 | **Version:** 1.1

---

## 1. Executive Summary

The **Jenkins AI Agent** is an intelligent assistant that allows engineers to manage Jenkins CI/CD pipelines using **natural language** instead of navigating Jenkins UI or writing API scripts manually.

Instead of clicking through dozens of Jenkins screens, finding job names, copying build numbers, and reading raw logs — engineers simply ask:

> *"Which branch is deployed on theia qa12?"*
> *"Why did the last mapping-service build fail?"*
> *"Run regression deployment on qa12 with branch RU_2_Feb_2026"*

The agent autonomously chains multiple API calls, looks up service mappings, queries build history, reads logs, and executes deployments — all while enforcing safety guardrails.

### Key Differentiator

This is **not a chatbot** that answers static questions. It is an **agentic AI** that:
- **Observes** the current Jenkins state via live API calls
- **Thinks** about what action to take next (powered by LLM reasoning)
- **Acts** by executing Jenkins operations and feeding results back into its reasoning loop
- **Iterates** until it arrives at a complete answer (up to 15 reasoning steps per request)

---

## 2. Problem Statement

| Pain Point | Impact | Frequency |
|-----------|--------|-----------|
| Navigating Jenkins UI to check deployments across environments | 5-10 min per lookup | Multiple times daily |
| Manually finding the right job for a service (39 services, nested folders) | Error-prone, 2-5 min | Every deployment |
| Filling complex build parameters (10-20 params per job, reactive fields) | Frequent mistakes, failed builds | Every deployment |
| Reading raw console logs to diagnose failures | 10-30 min per failure | Daily |
| Running regression deployments (17 services, 3 phases, correct ordering) | 2-4 hours manual effort, human error | Every release cycle |
| Tracking what's deployed where across environments | No single source, team friction | Daily standups |

**Total estimated time wasted: 3-5 hours/day across the team on repetitive Jenkins operations.**

---

## 3. Solution Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Engineer's Interface                         │
│                                                                     │
│   Option A: Cursor IDE (MCP)        Option B: Terminal (CLI)        │
│   ┌──────────────────────┐          ┌──────────────────────┐        │
│   │  Cursor / Claude /   │          │  python main.py      │        │
│   │  VS Code chat panel  │          │  Interactive REPL     │        │
│   │  (LLM built-in)      │          │  (Gemini-powered)    │        │
│   └──────────┬───────────┘          └──────────┬───────────┘        │
│                                                                     │
│   Option C: HTTP Agent (SSE)  │
│   ┌──────────────────────┐    │
│   │  Python / LangChain  │    │
│   │  Claude API / Any    │    │
│   │  HTTP agent          │    │
│   └──────────┬───────────┘    │
└──────────────│──────────────────────────────────│────────────────────┘
               │ MCP Protocol (stdio/SSE)         │ Direct
               ▼                                  ▼
┌─────────────────────────────────────────────────────────────────────┐
│                     Jenkins AI Agent Core                            │
│                                                                     │
│   ┌──────────┐  ┌───────────┐  ┌──────────┐  ┌──────────────────┐  │
│   │ 24 Tools │  │ Safety    │  │ Service  │  │  Pipeline        │  │
│   │          │  │ Guardrails│  │ Registry │  │  Orchestrator    │  │
│   │ • list   │  │           │  │          │  │                  │  │
│   │ • query  │  │ • Allow-  │  │ 43 named │  │  deploy → test   │  │
│   │ • search │  │   list    │  │ services │  │  targeted or     │  │
│   │ • trigger│  │ • Rate    │  │ → Jenkins│  │  full regression │  │
│   │ • abort  │  │   limit   │  │   jobs   │  │  + test phase    │  │
│   │ • deploy │  │ • Approval│  │          │  │  auto-monitor    │  │
│   └────┬─────┘  └──────────┘  └──────────┘  └──────────────────┘  │
└────────│────────────────────────────────────────────────────────────┘
         │ REST API (HTTP + retry + threading)
         ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    Jenkins Server (10.170.2.137:8080)                │
│                                                                     │
│  100+ Jobs │ Folders (Preprod-BnR, etc.) │ Build Queue │ REST API   │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 4. Capabilities At A Glance

### 4.1 Natural Language Queries

| What Engineers Ask | What the Agent Does Behind the Scenes |
|-------------------|--------------------------------------|
| *"Which branch is on theia qa12?"* | Looks up `theia` → resolves to Jenkins job → scans 100 recent builds in parallel (8 threads) → finds matching Profile=qa12 → returns the branch |
| *"Why did build 4410 fail?"* | Fetches build status → reads console log (last 3000 chars) → summarizes root cause → suggests fix |
| *"List all active jobs"* | Recursively crawls all Jenkins folders → returns every job with status, last build, health |
| *"What services do you know?"* | Returns all 43 mapped services with their Jenkins job paths |

### 4.2 Single-Call Deployment — `deploy_service` (NEW)

The most common operation now takes exactly **one tool call** with three plain inputs:

| Input | Example values |
|---|---|
| `component_name` | `theia`, `mapping-service`, `insta`, `refund-service` |
| `branch_name` | `RU_2_Feb_2026`, `hotfix/payment-fix`, `dev_integration` |
| `environment` | `qa8`, `qa12`, `qa15`, `ite` |

**Live example — triggered 2026-05-05:**
```
deploy_service("theia", "RU_2_Feb_2026", "qa8")

→ {
    "status":    "queued",
    "job":       "Preprod-BnR/Deploy-theia-service-e2e",
    "params": {
      "Profile":       "qa8",
      "TheiaBranch":   "RU_2_Feb_2026",
      "env_devops":    "pgp_qa8",
      "env_qa":        "pgp_qa8",
      "env_namespace": "qa8",
      "account_id":    "929265682896"
    },
    "queue_url": "http://10.170.2.137:8080/queue/item/49410/"
  }
```

Previously: 4 steps (lookup → get params → confirm → trigger). Now: **1 step**.
All 6 Jenkins parameters auto-filled. Works for all 43 known services.

---

### 4.3 Build Triggering (with Safety)

| What Engineers Ask | What the Agent Does |
|-------------------|---------------------|
| *"Deploy theia to qa8 with branch RU_2_Feb_2026"* | Calls `deploy_service("theia","RU_2_Feb_2026","qa8")` — resolves job, fills all cascade params, queues build in one step |
| *"Deploy theia to ite with branch main"* | Same single-call flow — resolves to correct deploy job and branch param automatically |
| *"Abort build 142 on mapping-service"* | Checks allowlist → checks if protected (requires approval) → sends stop signal |

### 4.4 Regression Deployment (17 Services, Fully Automated)

```
Engineer: "Run regression on qa12 with branch RU_2_Feb_2026"

Agent executes:
┌──────────────────────────────────────────────────────────────────────────┐
│ Phase 1 — Core + Dependents (parallel chains)            ~15-25 min     │
│                                                                          │
│   FF4j ──────→ Instaproxy        ─┐                                    │
│   Mapping ───→ PG Proxy Notif     ├─ 3 chains in parallel              │
│   Theia ─────→ Payment Options   ─┘                                    │
├──────────────────────────────────────────────────────────────────────────┤
│ Phase 2 — Service Chains (parallel chains)               ~20-30 min    │
│                                                                          │
│   MerchantStatus → Refund → SavedCard  ─┐                              │
│   NotifQueue → CommGateway              ├─ 3 chains in parallel        │
│   Subscription → LinkService           ─┘                              │
├──────────────────────────────────────────────────────────────────────────┤
│ Phase 3 — UI Deployments (sequential)                    ~15-20 min    │
│                                                                          │
│   PaymentPlus → MerchantPGPUI Client → CheckoutJS → MerchantPGPUI Svr │
├──────────────────────────────────────────────────────────────────────────┤
│ FINAL REPORT                                                             │
│                                                                          │
│   ✓ 15 succeeded  |  ✗ 2 failed (with console log diagnosis)           │
│   Total time: 48.3 min                                                  │
│   Failed jobs include last 2000 chars of console output for debugging   │
└──────────────────────────────────────────────────────────────────────────┘
```

**Key behaviors:**
- No job is ever skipped — if one fails, all others still run
- Every build is monitored from queue → execution → completion
- Failed builds are auto-diagnosed with console log excerpts
- All 17 jobs have pre-configured parameters — only environment and branch needed

---

## 5. Safety & Governance

| Guardrail | Description | Configuration |
|-----------|-------------|---------------|
| **Job Allowlist** | Restrict which jobs can be triggered (whitelist). Empty = all allowed. | `ALLOWED_JOBS` env var |
| **Rate Limiting** | Max build triggers per minute across all operations | `MAX_TRIGGERS_PER_MINUTE` (default: 10) |
| **Protected Jobs** | High-risk jobs require explicit human approval before execution | `PROTECTED_JOBS` env var |
| **Auto-Deny in MCP Mode** | Protected jobs are automatically denied when running headless (no terminal for approval) | Built-in |
| **Cascade Auto-Fill** | Reactive parameters (env_devops, env_qa, env_namespace, account_id) are derived automatically — cannot be set to wrong values | Built-in |
| **Iteration Cap** | Agent reasoning loop limited to 15 steps to prevent runaway behavior | Built-in |
| **Conversation Window** | Chat history capped at 40 turns to prevent token overflow | Built-in |

---

## 6. Technical Metrics

| Metric | Value |
|--------|-------|
| **MCP Tools** | 24 (8 read + 2 registry + 2 write + 1 deploy + 3 regression + 5 codecoverage + 3 pipeline) |
| **MCP Resources** | 3 (services, pipeline definition, job config) |
| **MCP Prompts** | 3 (regression deploy, check deployment, diagnose failure) |
| **Registered Services** | 43 (mapped to Jenkins jobs with param names) |
| **Regression Pipeline Jobs** | 17 across 3 phases |
| **Source Modules** | 12 (single-responsibility, independently testable) |
| **Unit Tests** | 32 (guardrails, dispatch, cascade rules, path handling) |
| **Safety Guardrails** | 3 (allowlist, rate limit, approval gate) |
| **Jenkins API Retry** | Auto-retry on 502/503/504 (3 attempts, exponential backoff) |
| **Parallel Build Search** | 8-thread pool scanning up to 100 builds concurrently |
| **Supported LLMs** | Google Gemini (CLI), any LLM via MCP client (Cursor/Claude) |

---

## 7. Time Savings Estimate

| Operation | Manual Time | With Agent | Saving |
|-----------|-------------|------------|--------|
| Check deployed branch on an environment | 5-10 min | 10 seconds | **~98%** |
| Diagnose a build failure | 10-30 min | 15-30 seconds | **~95%** |
| Trigger a build with correct params | 3-5 min | 30 seconds (incl. confirmation) | **~85%** |
| Full regression deployment (17 services) | 2-4 hours (manual monitoring) | Single command, auto-monitored | **~90%** |
| Find which builds used a specific branch | 10-20 min (clicking through builds) | 5 seconds (parallel search) | **~99%** |
| Compare deployments across environments | 15-30 min | 30 seconds | **~95%** |

**Estimated team-level savings: 15-25 hours/week** (for a team of 5-8 engineers doing daily deployments).

---

## 8. Demo Scenarios

These can be demonstrated live using the Cursor IDE:

### Scenario 1: Deployment Investigation
> **Engineer:** "Which branch is deployed on theia qa12?"
>
> **Agent:** Resolves `theia` → scans recent builds → responds with branch name, build number, and timestamp.

### Scenario 2: Failure Diagnosis
> **Engineer:** "Why did the last mapping-service build fail?"
>
> **Agent:** Looks up the service → finds the latest failed build → reads console log → identifies root cause (e.g., compilation error, dependency conflict, timeout) → suggests fix.

### Scenario 3: Safe Build Trigger
> **Engineer:** "Deploy refund-service to ite with branch hotfix/payment-fix"
>
> **Agent:** Resolves service → fetches 15+ parameter definitions → shows key params with defaults → asks for confirmation → auto-fills reactive params → triggers build.

### Scenario 4: Full Regression Deployment
> **Engineer:** "Run regression deployment on qa12 with branch RU_2_Feb_2026"
>
> **Agent:** Launches 17-service pipeline → monitors all builds across 3 phases → reports successes and failures with console log excerpts.

### Scenario 5: Queue and Status Overview
> **Engineer:** "How many jobs are currently active? Is anything queued?"
>
> **Agent:** Lists all running/queued builds with job names and wait reasons.

### Scenario 6: Single-Call Deployment
> **Engineer:** "Deploy theia to qa8 with branch RU_2_Feb_2026"
>
> **Agent:** Calls `deploy_service("theia", "RU_2_Feb_2026", "qa8")` — resolves job path, auto-fills all 6 cascade parameters, queues build immediately.
>
> **Result:** `{"status":"queued","job":"Preprod-BnR/Deploy-theia-service-e2e","queue_url":"http://10.170.2.137:8080/queue/item/49410/"}`

### Scenario 7: Pipeline (Deploy + Test in One Workflow)
> **Engineer:** "Deploy theia on qa12 with branch RU_2_Feb_2026, run merchantstatus tests on master branch"
>
> **Agent:** Calls `run_pipeline(profile="qa12", branch="RU_2_Feb_2026", pre_deploy=["theia"], test_branch="master", test_params={"SuiteFileName":"merchantstatus.xml"})`
>
> Phase 0 — deploys theia (parallel, hard stop on failure) → Phase Final — triggers PGP_OnDemand_Regression with master branch + merchantstatus.xml
>
> **Live result (2026-05-06, run_id=98168b09190a):** theia deployed as build #4674 (SUCCESS) → PGP_OnDemand_Regression #1719 triggered → total time 11.7 min

---

## 9. Enhancement Roadmap

### Phase 1 — Immediate Value (1-2 weeks)

| # | Enhancement | Business Value | Effort |
|---|-------------|---------------|--------|
| 1 | **Slack / Teams Bot Integration** | Entire team gets Jenkins access from chat — no IDE needed. Uses the existing pluggable approval callback for interactive approvals in Slack. | 2-3 days |
| 2 | **Multi-Environment Deployment Matrix** | *"Show me what's deployed across all envs for theia"* — fetches branches from qa12, ite, staging, prod in parallel and presents a comparison table. Eliminates the "what's deployed where?" question from standups. | 4-6 hours |
| 3 | **Build Completion Notifications** | After triggering a build, the agent proactively reports success/failure when it completes — no need to poll Jenkins manually. | 4 hours |
| 4 | **Audit Trail & Compliance Log** | Every trigger, abort, and regression run is logged to a persistent store (JSON/SQLite) with timestamp, user, job, params. Useful for compliance and post-incident review. | 4-6 hours |

### Phase 2 — Operational Intelligence (2-4 weeks)

| # | Enhancement | Business Value | Effort |
|---|-------------|---------------|--------|
| 5 | **Automated Rollback** | *"Rollback theia on qa12"* — finds the last successful deployment's exact parameters and re-triggers with those values. Reduces MTTR during incidents. | 1 day |
| 6 | **Pipeline Stage Visualization** | Parse Jenkins Pipeline stages via `/wfapi/` endpoint and display per-stage pass/fail breakdown. Pinpoints exactly which stage failed without reading full logs. | 1-2 days |
| 7 | **Build Analytics Dashboard** | *"How many builds failed this week?"*, *"What's the average build time for theia?"* — aggregate build history into metrics for reliability tracking. | 1-2 days |
| 8 | **Smart Failure Pattern Detection** | Auto-classify common failure patterns (OOM, timeout, dependency conflict, test failure, infrastructure error) by pattern-matching console logs. Provides instant root-cause categories without manual log reading. | 2-3 days |
| 9 | **Scheduled Deployments** | *"Deploy theia to ite at 2am tonight"* — time-based trigger scheduling for off-hours deployments. | 1 day |

### Phase 3 — Platform Expansion (1-2 months)

| # | Enhancement | Business Value | Effort |
|---|-------------|---------------|--------|
| 10 | **Web Dashboard UI** | Browser-based interface with chat panel, live build status cards, pipeline visualization, and regression progress tracker. Accessible to non-IDE users (QA, managers, ops). | 1-2 weeks |
| 11 | **GitHub / GitLab Integration** | *"Which PRs are in the branch deployed to qa12?"* — bridge CI and source control. Show commit history, PR authors, and JIRA ticket links alongside deployment info. | 3-5 days |
| 12 | **Multi-Jenkins Support** | Connect to multiple Jenkins instances (e.g., preprod + prod) from a single agent. Compare states across environments on different servers. | 3-5 days |
| 13 | **Custom Pipeline Builder** | *"Create a new deployment pipeline for service X"* — define custom multi-step pipelines through conversation, saved to config files. Extends beyond the fixed regression pipeline. | 1-2 weeks |
| 14 | **Webhook-Driven Alerts** | Jenkins build webhooks trigger proactive notifications — the agent notifies the team in Slack/Teams when critical builds fail, without anyone asking. | 2-3 days |

### Phase 4 — Advanced Intelligence (2-3 months)

| # | Enhancement | Business Value | Effort |
|---|-------------|---------------|--------|
| 15 | **Predictive Build Failure** | Analyze historical build data to predict which builds are likely to fail based on branch, time of day, and recent code changes. Flag risky deployments before triggering. | 2-3 weeks |
| 16 | **Infrastructure Health Correlation** | Integrate with monitoring tools (Grafana, CloudWatch, Datadog) to correlate build failures with infrastructure events (CPU spikes, memory pressure, network issues). | 2-3 weeks |
| 17 | **Natural Language Pipeline Authoring** | *"After theia deploys, run smoke tests, then if they pass, deploy to the next env"* — create Jenkins pipelines from conversation. | 3-4 weeks |
| 18 | **Multi-LLM Fallback** | Automatically fall back to OpenAI GPT-4o or local Ollama models when the primary LLM is rate-limited or unavailable. Ensures zero-downtime for the agent. | 2-3 days |

---

## 10. Enhancement Priority Matrix

```
                          HIGH BUSINESS VALUE
                                 │
         Phase 1                 │              Phase 2
   ┌─────────────────────┐       │       ┌──────────────────────┐
   │                     │       │       │                      │
   │  1. Slack Bot       │       │       │  5. Auto Rollback    │
   │  2. Env Matrix      │       │       │  6. Stage Visual     │
   │  3. Notifications   │       │       │  8. Failure Patterns │
   │  4. Audit Trail     │       │       │                      │
   │                     │       │       │                      │
   └─────────────────────┘       │       └──────────────────────┘
                                 │
   LOW EFFORT ───────────────────┼──────────────────── HIGH EFFORT
                                 │
         Quick Wins              │              Phase 3-4
   ┌─────────────────────┐       │       ┌──────────────────────┐
   │                     │       │       │                      │
   │  9. Scheduling      │       │       │ 10. Web Dashboard    │
   │  7. Analytics       │       │       │ 11. GitHub/GitLab    │
   │ 18. Multi-LLM       │       │       │ 15. Predictive       │
   │                     │       │       │ 16. Infra Correlation│
   │                     │       │       │ 17. NL Pipelines     │
   └─────────────────────┘       │       └──────────────────────┘
                                 │
                          LOW BUSINESS VALUE
```

---

## 11. Technology Stack

| Layer | Technology | Purpose |
|-------|-----------|---------|
| **Protocol** | MCP (Model Context Protocol) | Open standard for AI tool integration — works with Cursor, Claude Desktop, VS Code |
| **LLM (CLI mode)** | Google Gemini 2.0 Flash | Function calling, multi-step reasoning |
| **Language** | Python 3.11+ | Core implementation |
| **Jenkins API** | REST API over HTTP | All Jenkins interactions |
| **HTTP Client** | `requests` + `urllib3` retry adapter | Resilient API calls with automatic retries |
| **Concurrency** | `concurrent.futures.ThreadPoolExecutor` | Parallel build search (8 threads), parallel chain execution |
| **Configuration** | `python-dotenv` + dataclasses | Type-safe config from environment variables |
| **Testing** | `pytest` | 32 unit tests |
| **MCP SDK** | `mcp[cli]` (FastMCP) | MCP server implementation |
| **SSE Transport** | `uvicorn` + `starlette` | HTTP SSE mode — connects Python agents, LangChain, Claude API |
| **Browser UI** | `/ui` HTML endpoint | Tool dashboard listing all 24 tools with params (no auth needed) |

---

## 12. Risk & Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|-----------|
| Accidental production deployment | Low | High | Job allowlist, protected jobs with approval gate, rate limiting |
| Jenkins API rate limiting | Medium | Low | HTTP retry adapter with exponential backoff (502/503/504) |
| LLM hallucination (wrong job name) | Medium | Medium | Service registry forces lookup before triggering — agent cannot guess job paths |
| LLM API downtime | Low | Medium | CLI mode retries with backoff; MCP mode unaffected (LLM is client-side) |
| Credential exposure | Low | High | `.gitignore` excludes `.env`; env vars passed via MCP config, never in code |
| Runaway agent loop | Low | Low | 15-iteration cap per request, 40-turn conversation window |

---

## 13. Current State Summary

```
┌─────────────────────────────────────────────────────────┐
│                    Jenkins AI Agent v1.1                  │
│                                                          │
│  24 Tools │ 3 Resources │ 4 Prompts │ 43 Services       │
│  Pipeline Orchestrator (deploy → test) │ 32 Unit Tests  │
│  3 Modes (MCP stdio + SSE + CLI) │ 3 Safety Guardrails  │
│                                                          │
│  Status: ✅ Production-ready for team use                │
│  Sharing: Git repository + Cursor MCP config             │
└─────────────────────────────────────────────────────────┘
```

---

## 14. Next Steps

1. **Share with the team** via Git repository — teammates clone and configure their `.cursor/mcp.json`
2. **Collect feedback** from 2-3 pilot users over 1 week
3. **Prioritize Phase 1 enhancements** based on feedback (Slack bot and env matrix are top candidates)
4. **Track time savings** — before/after metrics on deployment-related tasks
5. **Present v1.1 roadmap** with selected enhancements and timeline

---

*Document generated from the Jenkins AI Agent project — an internally developed tool for CI/CD operations automation.*
