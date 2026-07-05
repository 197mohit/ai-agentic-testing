# Architecture Reference — JenkinMCP

_Last updated: 2026-05-07 — `pipeline.py` `_PipelineState.test_params` fix documented._

---

## pipeline.py — Deploy+Test Pipeline Orchestrator

`PipelineManager` runs a two-phase pipeline: deploy the service, then run a test job.

### Key classes

| Class | Purpose |
|-------|---------|
| `PipelineManager` | Entry point — `start()` returns `pipeline_run_id`; `get_status()` returns current state |
| `_PipelineState` | Mutable state for one pipeline run; holds `test_params` dict |
| `_phase_deploy()` | Phase 1 — triggers deploy job and polls to STABLE/FAILURE |
| `_phase_test()` | Phase 2 — triggers test job with `test_params` (e.g. `{"SuiteFileName": "temp/PG-2157.xml"}`) |

### Bug fix (2026-05-07): `test_params` were not applied in `_phase_test()`

`PipelineManager.start()` accepted `test_params` and stored it on `_PipelineState`, but `_phase_test()` ignored `self._state.test_params` and called `trigger_build(test_job, {})` with an empty dict. Result: every test run used the job's default `SuiteFileName` regardless of what QACopilot passed.

Fix: `_phase_test()` now passes `self._state.test_params` to `trigger_build()`.

### Called by QACopilot

`JenkinsMCPClient.deploy_and_test()` in `platform/qacopilot/integrations/jenkinsmcp/client.py` calls `PipelineManager.start(...)` with:
- `test_job="pgp-ondemand-regression"`
- `test_params={"SuiteFileName": suite_xml}` — e.g. `"temp/PG-2157.xml"`

---

## System Overview

```
┌──────────────────────────────────────────────────────────┐
│                    USER INTERFACES                        │
│                                                          │
│  ┌─────────────────────┐   ┌──────────────────────────┐  │
│  │  Cursor / Claude    │   │  Terminal (python main.py)│  │
│  │  Desktop (MCP mode) │   │  (Gemini CLI mode)        │  │
│  └──────────┬──────────┘   └─────────────┬────────────┘  │
│             │ stdio/SSE                  │                │
└─────────────┼──────────────────────────-┼────────────────┘
              │                            │
  ┌───────────▼────────────┐  ┌────────────▼──────────────┐
  │      server.py         │  │        main.py            │
  │  FastMCP server        │  │   argparse → agent.py     │
  │  18 tools registered   │  │   Gemini function loop    │
  │  3 resources           │  │   14 tools in dispatcher  │
  │  3 prompts             │  └────────────┬──────────────┘
  └───────────┬────────────┘               │
              │                            │
              └──────────────┬─────────────┘
                             │ shared modules
              ┌──────────────▼─────────────────────────────┐
              │            CORE LAYER                       │
              │                                             │
              │  config.py          guardrails.py           │
              │  (AppConfig)        (allowlist+rate limit)  │
              │                                             │
              │  cascade_rules.py   service_registry.py     │
              │  (reactive params)  (services.json lookup)  │
              └──────────────┬─────────────────────────────┘
                             │
              ┌──────────────▼─────────────────────────────┐
              │         ORCHESTRATORS                       │
              │                                             │
              │  regression.py          codecoverage.py     │
              │  ├─ RegressionRunner    ├─ CodeCoverageManager
              │  └─ RegressionManager  │   (3-step workflow)│
              │    (background threads)│                    │
              └──────────────┬─────────────────────────────┘
                             │
              ┌──────────────▼─────────────────────────────┐
              │         jenkins_client.py                   │
              │  requests.Session + HTTPAdapter(retry)      │
              │  Basic Auth (JENKINS_USER + API_TOKEN)      │
              └──────────────┬─────────────────────────────┘
                             │ HTTP (ideally HTTPS)
              ┌──────────────▼─────────────────────────────┐
              │      Jenkins Server (10.170.2.137:8080)    │
              │      REST API v2                           │
              └────────────────────────────────────────────┘
```

---

## Module Dependency Graph

```
main.py
  └─ agent.py
       ├─ config.py
       ├─ jenkins_client.py ← config.py
       ├─ guardrails.py ← config.py
       ├─ tool_schemas.py
       └─ dispatcher.py
            ├─ jenkins_client.py
            ├─ guardrails.py
            ├─ cascade_rules.py
            ├─ service_registry.py → services.json
            └─ regression.py
                 ├─ jenkins_client.py
                 ├─ cascade_rules.py
                 └─ regression_config.json

server.py
  ├─ config.py
  ├─ jenkins_client.py
  ├─ guardrails.py
  ├─ cascade_rules.py
  ├─ service_registry.py → services.json
  ├─ regression.py
  └─ codecoverage.py → jenkins_client.py
```

---

## Data Flow: Natural Language → Jenkins Build

```
User: "deploy theia on qa12 with branch hotfix/fix-123"
         │
         ▼ (MCP mode)
Cursor sends: lookup_service_tool("theia")
         │
         ▼
service_registry.lookup_service()
  → SERVICES["theia"] from services.json
  → {"deploy_job": "Preprod-BnR/Deploy-theia-service-e2e",
     "env_param": "Profile", "branch_param": "TheiaBranch"}
         │
         ▼
Cursor sends: get_job_parameters("Preprod-BnR/Deploy-theia-service-e2e")
         │
         ▼
jenkins_client.get_job_parameters()
  → GET /job/Preprod-BnR/job/Deploy-theia-service-e2e/api/json?tree=property[...]
  → returns [{name, type, default, choices, reactive?}, ...]
         │
         ▼ (LLM shows params to user, gets confirmation)
         │
Cursor sends: trigger_build("Preprod-BnR/Deploy-theia-service-e2e",
                             {"Profile": "qa12", "TheiaBranch": "hotfix/fix-123"})
         │
         ▼
server.py:trigger_build()
  → fill_reactive_params(params, cascade_rules)
      Profile=qa12 → env_devops="pgp_qa12", env_qa="pgp_qa12",
                      env_namespace="qa12", account_id="929265682896"
  → guardrails.authorize_trigger("Preprod-BnR/Deploy-theia-service-e2e", params)
      check_job_allowed() → passes (ALLOWED_JOBS empty = all allowed)
      check_rate_limit()  → passes
      requires_approval() → False (not in PROTECTED_JOBS)
  → jenkins_client.trigger_build()
      POST /job/Preprod-BnR/job/Deploy-theia-service-e2e/buildWithParameters
           ?Profile=qa12&TheiaBranch=hotfix/fix-123&env_devops=pgp_qa12&...
      response.headers["Location"] = queue URL
         │
         ▼
  → {"status": "queued", "job": "...", "params": {...}, "queue_url": "..."}
```

---

## Regression Pipeline Architecture

```
run_regression(profile="qa12", branch="RU_2_Feb")
       │
       ▼
RegressionManager.start()
  → generates run_id = uuid.hex[:12]
  → spawns daemon thread: regression-{run_id}
  → returns: {"run_id": "abc123", "status": "RUNNING", ...}
       │
       ▼ (background thread)
_execute(run_id, profile, branch):
  ┌─────────────────────────────────────────────────────┐
  │ Phase 1: "Core Services + Dependents"               │
  │  ThreadPoolExecutor(max_workers=3)                  │
  │  ┌─────────────┐ ┌─────────────┐ ┌───────────────┐ │
  │  │ Chain A     │ │ Chain B     │ │ Chain C       │ │
  │  │ FF4j        │ │ Mapping     │ │ Theia         │ │
  │  │    ↓        │ │    ↓        │ │    ↓          │ │
  │  │ Instaproxy  │ │ PGProxy     │ │ PaymentOption │ │
  │  └─────────────┘ └─────────────┘ └───────────────┘ │
  └─────────────────────────────────────────────────────┘
       │ (all 3 chains finish)
  ┌─────────────────────────────────────────────────────┐
  │ Phase 2: "Service Chains"                            │
  │  ThreadPoolExecutor(max_workers=3)                  │
  │  ┌─────────────┐ ┌─────────────┐ ┌───────────────┐ │
  │  │ Chain A     │ │ Chain B     │ │ Chain C       │ │
  │  │ MerchStatus │ │ NotifQueue  │ │ Subscription  │ │
  │  │    ↓        │ │    ↓        │ │    ↓          │ │
  │  │ Refund      │ │ CommGateway │ │ LinkService   │ │
  │  │    ↓        │ │             │ │               │ │
  │  │ SavedCard   │ │             │ │               │ │
  │  └─────────────┘ └─────────────┘ └───────────────┘ │
  └─────────────────────────────────────────────────────┘
       │
  ┌─────────────────────────────────────────────────────┐
  │ Phase 3: "UI Deployments" (sequential)              │
  │  PaymentPlus → MerchantPGPUI Client                │
  │      → CheckoutJS → MerchantPGPUI Server           │
  └─────────────────────────────────────────────────────┘
       │
  RegressionReport.to_dict()
  → {overall_result, succeeded[], failed[{job, result, failure_log_tail}]}
```

Each job in each chain:
1. `_build_params()` — assembles Profile + branch_params + fixed_params + cascade params
2. `client.trigger_and_wait()` — trigger → wait for queue → wait for build
3. On failure: `client.get_console_log()` — fetch last 2000 chars for diagnosis

---

## CodeCoverage Workflow Architecture

```
State machine per run (identified by run_id):

  ┌────────────────────────────────────────────────────────┐
  │ _CCState                                               │
  │   step1_status: PENDING → RUNNING → SUCCESS/FAILURE   │
  │   step1_last_successful_date: saved BEFORE Step 1 runs│
  │   step2_status: PENDING → RUNNING → SUCCESS/FAILURE   │
  │   step3_status: PENDING → RUNNING → SUCCESS/FAILURE   │
  └────────────────────────────────────────────────────────┘

Step 1: Preprod-BnR/CodeCoverage
  → Before triggering: query last successful build date (→ LRD for Step 3)
  → trigger_and_wait(params, build_timeout=3600)
  → On SUCCESS → step1_status = "SUCCESS"

Step 2 (requires Step 1 SUCCESS): PGP_CodeCoverage_Uploader × 11 services
  Sequential:
  Communication-Gateway → InstaProxy → Mapping-Service → Merchant-Status
  → Notification-Queue-Handler → Pgproxy-Notification → Refund → SavedCard
  → Subscription → Theia → upi-psp-processor
  Params: {Service: svc, Date: today, Executed_On: "CodeCoverage"}

Step 3 (requires Step 2 SUCCESS): PGP_JacocoReportComparison × 10 services
  Sequential (same services minus Mapping-Service):
  Communication-Gateway → InstaProxy → Merchant-Status → ...
  Params: {Service: svc, LRD: step1_last_successful_date}
```

---

## Guardrail Decision Tree

```
trigger_build(job_name, params)
        │
        ▼
check_job_allowed(job_name)
  ALLOWED_JOBS empty? → pass all
  ALLOWED_JOBS set?   → job must be in the list
        │ (fail → GuardrailError)
        ▼
check_rate_limit()
  Count triggers in last 60s
  > MAX_TRIGGERS_PER_MINUTE (default 10)? → GuardrailError
        │
        ▼
requires_approval(job_name)?
  job_name in PROTECTED_JOBS? → call approval_fn(job_name, params)
    CLI mode:   terminal input "Type 'yes' to approve"
    MCP mode:   auto-deny (no terminal available)
        │
        ▼
  Approved? → proceed to client.trigger_build()
  Denied?   → GuardrailError("Human denied approval")
```

---

## Config Loading Chain

```
server.py or main.py imports config.py
    │
    ▼
config.py: load_dotenv(Path(__file__).resolve().parent / ".env")
    │
    ▼
AppConfig()
  ├─ JenkinsConfig: JENKINS_URL, JENKINS_USER, JENKINS_API_TOKEN
  ├─ GeminiConfig:  GEMINI_API_KEY, GEMINI_MODEL
  └─ SafetyConfig:  ALLOWED_JOBS, PROTECTED_JOBS,
                    MAX_TRIGGERS_PER_MINUTE, AWS_ACCOUNT_ID

AppConfig.validate() → calls jenkins.validate() + gemini.validate()
  Returns list[str] of error messages (empty = valid)
```

Note: MCP server (`server.py`) only calls `cfg.jenkins.validate()`, not `cfg.validate()` — so it starts successfully even without `GEMINI_API_KEY`.

---

## Cascade Parameter Derivation

Jenkins Active Choices Reactive Parameters don't compute when builds are triggered via the REST API (they only compute in the browser). This module derives them:

```python
Profile = "qa12"
cascade_rules = {
    "env_devops":   {"derive_from": "Profile", "template": "pgp_{value}"},
    "env_qa":       {"derive_from": "Profile", "template": "pgp_{value}"},
    "env_namespace":{"derive_from": "Profile", "template": "{value}"},
    "account_id":   {"default": "929265682896"},  # only if AWS_ACCOUNT_ID set
}

# Result:
env_devops   = "pgp_qa12"
env_qa       = "pgp_qa12"
env_namespace = "qa12"
account_id   = "929265682896"
```

Existing values in `params` are preserved — cascade only fills missing keys.
