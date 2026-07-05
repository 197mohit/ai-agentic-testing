# JenkinMCP — Commands Reference

Complete guide to set up, configure, and run the Jenkins AI agent in all modes.

---

## Prerequisites

| Requirement | Version | Check |
|---|---|---|
| Python | 3.10+ | `python --version` |
| pip | any | `pip --version` |
| Jenkins access | API token required | — |
| Google Gemini API key | Required for CLI mode only | — |

---

## 1. First-Time Setup

Dependencies are defined in **`jenkins-agent/requirements.txt`**. You can install either **from the agent folder** (recommended; keeps `venv` next to the code) or **from the `JenkinMCP/` repo root** (root `requirements.txt` includes the same file via `-r`).

```bash
# Step 1 — Go to the agent directory
cd /path/to/pg_automation/JenkinMCP/jenkins-agent

# Step 2 — Create virtual environment
python -m venv venv

# Step 3 — Activate it
source venv/bin/activate          # macOS / Linux
# venv\Scripts\activate           # Windows

# Step 4 — Install dependencies
pip install -r requirements.txt

# Step 5 — Create your .env file
cp .env.example .env
```

**If you already created a venv under `JenkinMCP/`** (repo root) and got `No such file or directory: 'requirements.txt'`, either: `cd jenkins-agent` and use the block above, or from **`JenkinMCP/`** run: `pip install -r requirements.txt` (root file now re-exports `jenkins-agent/requirements.txt`).

---

## 2. Configure `.env`

Edit `jenkins-agent/.env` and fill in all values:

```env
# Jenkins connection (required for both CLI and MCP mode)
JENKINS_URL=http://your-jenkins-host:8080/
JENKINS_USER=your-username
JENKINS_API_TOKEN=your-jenkins-api-token

# Gemini (required for CLI mode only — not needed for MCP/Cursor mode)
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-2.0-flash

# Safety controls
ALLOWED_JOBS=                          # empty = all jobs allowed
PROTECTED_JOBS=Preprod-BnR/Deploy-All-Services
MAX_TRIGGERS_PER_MINUTE=10

# AWS (used for auto-deriving account_id cascade parameter)
AWS_ACCOUNT_ID=your-aws-account-id

# Logging
LOG_LEVEL=INFO                         # DEBUG | INFO | WARNING | ERROR
```

**How to get Jenkins API token:**
1. Jenkins → top-right avatar → Configure
2. API Token → Add new Token → Copy

---

## 3. CLI Mode (Gemini-powered terminal chat)

### Check connectivity first
```bash
python main.py --check
```
Verifies both Jenkins and Gemini API are reachable. Exit 0 = all good.

### Interactive REPL (recommended for daily use)
```bash
python main.py
```
Opens a chat loop. Type natural language. Examples:
```
you> list all jobs
you> which branch is deployed on qa12 for theia?
you> what failed in the last build of Preprod-BnR/Deploy-theia-service-e2e?
you> run regression on qa12 with branch RU_2_Feb_2026
you> deploy theia on qa12 with branch hotfix/payment-fix
you> deploy theia on qa8 with branch RU_2_Feb_2026
you> deploy mapping-service on ite with branch dev_integration
```

Built-in commands inside the REPL:
```
/reset    — clear conversation history (start fresh context)
/quit     — exit the agent
```

### One-shot query (non-interactive, good for scripts)
```bash
python main.py -q "list all jobs"
python main.py -q "what is the last build status of Preprod-BnR/Deploy-theia-service-e2e?"
python main.py -q "which branch is on qa12 for mapping-service?"
python main.py --query "trigger theia build on qa12 with branch dev_integration"
```
Executes query and exits. Exit 1 on error.

---

## 4. MCP Server Mode (for Cursor / Claude Desktop / HTTP Agents)

### Start in stdio mode (Cursor / Claude Desktop)
```bash
python server.py
```
Runs as stdio MCP server. Keeps running until killed (`Ctrl+C`).

> No Gemini key needed — the AI reasoning happens in Cursor/Claude Desktop.
> Only `JENKINS_URL`, `JENKINS_USER`, `JENKINS_API_TOKEN` are required.

### Start in SSE mode (HTTP — for Python agents, LangChain, Claude API)
```bash
SERVER_TRANSPORT=sse python server.py
# → Starts on http://0.0.0.0:9001/sse
```

```bash
# Browser tool dashboard — lists all 24 tools with params (no auth needed)
open http://localhost:9001/ui

# Runtime status — poll a live pipeline/regression/codecoverage run (auth required)
curl -H "Authorization: Bearer <MCP_AUTH_TOKEN>" "http://localhost:9001/run-status?id=<run_id>"

# List all runs by type (pipeline | regression | codecoverage) (auth required)
curl -H "Authorization: Bearer <MCP_AUTH_TOKEN>" "http://localhost:9001/runs?type=pipeline"

# Health check
curl http://localhost:9001/health
# {"status":"ok","jenkins":"reachable","transport":"sse"}

# With auth token
MCP_AUTH_TOKEN=your-token SERVER_TRANSPORT=sse python server.py
# Clients must send: Authorization: Bearer your-token
```

### Configure in Cursor IDE

Edit or create `.cursor/mcp.json` in the project root:
```json
{
  "mcpServers": {
    "jenkins-agent": {
      "command": "/path/to/venv/bin/python",
      "args": ["/path/to/jenkins-agent/server.py"],
      "env": {
        "JENKINS_URL": "http://your-jenkins:8080/",
        "JENKINS_USER": "your-username",
        "JENKINS_API_TOKEN": "your-token",
        "AWS_ACCOUNT_ID": "your-account-id",
        "ALLOWED_JOBS": "",
        "PROTECTED_JOBS": "Preprod-BnR/Deploy-All-Services",
        "MAX_TRIGGERS_PER_MINUTE": "10",
        "LOG_LEVEL": "INFO"
      }
    }
  }
}
```

Replace `/path/to/` with your actual paths. After saving, restart Cursor.

### Configure in Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS):
```json
{
  "mcpServers": {
    "jenkins-agent": {
      "command": "/path/to/venv/bin/python",
      "args": ["/path/to/jenkins-agent/server.py"],
      "env": {
        "JENKINS_URL": "http://your-jenkins:8080/",
        "JENKINS_USER": "your-username",
        "JENKINS_API_TOKEN": "your-token"
      }
    }
  }
}
```

---

## 5. Run Tests

```bash
# Run all tests
python -m pytest tests/ -v

# Run a specific test file
python -m pytest tests/test_guardrails.py -v
python -m pytest tests/test_cascade_rules.py -v
python -m pytest tests/test_execute_tool.py -v
python -m pytest tests/test_job_path.py -v

# Run with coverage report
python -m pytest tests/ --cov=. --cov-report=term-missing

# Run a specific test class
python -m pytest tests/test_guardrails.py::TestRateLimit -v

# Run a specific test function
python -m pytest tests/test_guardrails.py::TestRateLimit::test_blocks_over_limit -v
```

---

## 6. Available MCP Tools (server.py — 24 tools)

When connected via Cursor, Claude Desktop, or any SSE agent, these tools are available:

### Deployment — Single Call (NEW)
| Tool | Parameters | What it does |
|---|---|---|
| `deploy_service` | `component_name`, `branch_name`, `environment` | Deploy any named service in one call — resolves job, fills all cascade params, triggers. No prior lookup needed. |

### Read Operations
| Tool | Parameters | What it does |
|---|---|---|
| `list_jobs` | — | List all 261 Jenkins jobs recursively with folder paths |
| `get_job_info` | `job_name` | Job detail — last builds, health, queue status |
| `get_job_parameters` | `job_name` | Parameter definitions — names, types, defaults, choices |
| `get_build_status` | `job_name`, `build_number` | Build result and duration |
| `get_build_params` | `job_name`, `build_number` | Parameters used + who triggered a specific build |
| `get_console_log` | `job_name`, `build_number` | Last 3000 chars of build console output |
| `find_builds_by_param` | `job_name`, `param_name`, `param_value` | Find builds where param=value (e.g. Profile=qa12) |
| `get_queue_info` | — | What's currently waiting in the build queue |

### Service Registry
| Tool | Parameters | What it does |
|---|---|---|
| `lookup_service_tool` | `service_name` | Resolve service name → Jenkins job paths and param names |
| `list_services_tool` | — | List all 43 known services |

### Write Operations (guarded)
| Tool | Guardrails | What it does |
|---|---|---|
| `trigger_build` | allowlist + rate limit + approval | Trigger a build with raw job name + params dict |
| `abort_build` | allowlist + approval | Stop a running build |

### Regression Pipeline
| Tool | Parameters | What it does |
|---|---|---|
| `run_regression` | `profile`, `branch` | Start 17-service regression deployment in background |
| `get_regression_status` | `run_id` | Poll live progress of a regression run |
| `list_regression_runs` | — | List all regression runs (in-memory + persisted) |

### CodeCoverage Workflow
| Tool | Parameters | What it does |
|---|---|---|
| `start_codecoverage` | `params` | Step 1 — trigger Preprod-BnR/CodeCoverage |
| `start_codecoverage_uploader` | `run_id`, `date`, `executed_on` | Step 2 — run Uploader for 11 services sequentially |
| `start_jacoco_comparison` | `run_id` | Step 3 — run Jacoco comparison for 10 services |
| `get_codecoverage_status` | `run_id` | Poll live progress of a CodeCoverage workflow |
| `list_codecoverage_runs` | — | List all CodeCoverage runs |

### Pipeline Orchestrator (deploy + test in one workflow)
| Tool | Parameters | What it does |
|---|---|---|
| `run_pipeline` | `profile`, `branch`, `pre_deploy?`, `run_tests?`, `test_job?`, `test_branch?`, `test_params?` | Start a full deploy→test pipeline. Two modes: targeted (pre_deploy given) or full regression (pre_deploy empty). Returns run_id immediately. |
| `get_pipeline_status` | `run_id` | Poll live phase, per-service results, and test outcome for a pipeline run |
| `list_pipeline_runs` | — | List all pipeline runs (in-memory + persisted) |

---

## 7. Available CLI Tools (main.py — 14 tools)

When using Gemini CLI mode, these tools are available to the agent:

`list_jobs` · `get_job_info` · `get_build_status` · `get_console_log` ·
`get_build_params` · `find_builds_by_param` · `get_queue_info` ·
`get_job_parameters` · `trigger_build` · `abort_build` ·
`lookup_service` · `list_services` · `run_regression` · `get_regression_status`

> **Note:** `run_regression` returns a `run_id` immediately (non-blocking). Poll progress
> with `get_regression_status`. CodeCoverage tools (`start_codecoverage`,
> `start_codecoverage_uploader`, `start_jacoco_comparison`), `deploy_service`, and
> `run_pipeline` are only available in MCP server mode (Cursor/Claude Desktop).

---

## 8. Common Usage Patterns

### Deploy a service — single call (recommended)
```
"deploy theia on qa8 with branch RU_2_Feb_2026"
# Agent calls deploy_service("theia", "RU_2_Feb_2026", "qa8")
# → queued immediately, all 6 params auto-filled:
#   Profile=qa8, TheiaBranch=RU_2_Feb_2026,
#   env_devops=pgp_qa8, env_qa=pgp_qa8, env_namespace=qa8, account_id=...
#
# Live example result (2026-05-05):
# {"status":"queued","job":"Preprod-BnR/Deploy-theia-service-e2e",
#  "queue_url":"http://10.170.2.137:8080/queue/item/49410/"}
```

### Find which branch is deployed
```
# In Cursor or CLI:
"which branch is deployed on qa12 for theia?"
"what is on ite environment for mapping-service?"
```

### Trigger a deployment (manual — full control)
```
"deploy theia on qa12 with branch hotfix/fix-payment-123"
# Agent will:
# 1. lookup_service("theia")
# 2. get_job_parameters(deploy_job)
# 3. Show params and ask for confirmation
# 4. trigger_build with Profile + TheiaBranch + auto-derived cascade params
```

### Diagnose a failed build
```
"why did the last theia build fail?"
"what is the error in Preprod-BnR/Deploy-theia-service-e2e build #1234?"
```

### Run full regression deployment
```
# MCP mode (background — server stays responsive):
"run regression on qa12 with branch RU_2_Feb_2026"
# Returns run_id immediately. Poll with:
"status of regression run abc123def456"

# CLI mode (non-blocking — returns run_id; poll with get_regression_status):
python main.py -q "run regression on qa12 with branch RU_2_Feb_2026"
```

### Run CodeCoverage workflow (MCP mode only)
```
"run codecoverage workflow for branch dev_integration"
# Agent follows 3-step flow:
# Step 1: get_job_parameters → confirm → start_codecoverage
# Step 2: (after Step 1 SUCCESS) confirm → start_codecoverage_uploader
# Step 3: (after Step 2 SUCCESS) confirm → start_jacoco_comparison (LRD auto-set)
```

### Run a full pipeline (deploy → test)
```
# Mode A: targeted pre-deploy + test (only specified services deployed)
run_pipeline(
  profile="qa12",
  branch="RU_2_Feb_2026",
  pre_deploy=["theia"],          # only theia deployed
  test_branch="master",          # test job uses different branch
  test_params={"SuiteFileName": "merchantstatus.xml"}
)
# → deploys theia in Phase 0, then triggers PGP_OnDemand_Regression
# → any Phase 0 failure → ABORT (no tests run)

# Mode B: full regression → test (no pre_deploy)
run_pipeline(profile="qa12", branch="RU_2_Feb_2026")
# → runs all 17 regression services across 3 phases, then test job
# → regression failure → tests SKIPPED (pipeline still COMPLETED)

# Poll live state
get_pipeline_status("98168b09190a")

# Or hit the REST endpoint directly (no auth needed)
curl "http://localhost:9001/run-status?id=98168b09190a"
```

---

## 9. Persistence

Run state (pipeline, regression, and codecoverage) is persisted to:
```
jenkins-agent/runs.db          # SQLite database, created automatically
```

After a server restart, `get_regression_status(run_id)` and `get_pipeline_status(run_id)` still work for completed runs.
Runs that were `RUNNING` when the server died are automatically marked `ERROR`.

To check live run state without creating a new RunStore (which would corrupt in-flight runs), use the REST endpoint:
```bash
curl "http://localhost:9001/run-status?id=<run_id>"
curl "http://localhost:9001/runs?type=pipeline"
curl "http://localhost:9001/runs?type=regression"
curl "http://localhost:9001/runs"   # all types
```

---

## 10. Environment Activation Reminder

Always activate the venv before running:
```bash
source venv/bin/activate

# Verify you're using the right Python:
which python
# Should show: .../jenkins-agent/venv/bin/python
```
