# Claude Context — JenkinMCP (Jenkins AI Agent)

> Load this at the start of any new Claude session on this project.
> Last updated: 2026-05-06

---

## What This Project Does

An AI-powered Jenkins CI/CD assistant for the Paytm Payments Gateway (PGP) QA team.

It wraps the Jenkins REST API in natural language. Engineers ask it things like:
- "Which branch is deployed on theia qa12?"
- "Run regression on qa12 with branch RU_2_Feb_2026"
- "Why did build #123 of refund-service fail?"
- "Run CodeCoverage workflow for branch hotfix/payment"

**Three modes:**
1. **MCP Server stdio** (`server.py`) — connects to Cursor/Claude Desktop via stdio, exposes 24 MCP tools
2. **MCP Server SSE** (`SERVER_TRANSPORT=sse python server.py`) — HTTP SSE on port 9001, for Python agents / LangChain / Claude API
3. **CLI Agent** (`main.py`) — standalone terminal chatbot powered by Google Gemini (14 tools)

---

## Folder Map

```
JenkinMCP/
├── .cursor/mcp.json          ← MCP config for Cursor IDE (NOT gitignored — security risk)
├── docker-compose.yml        ← SSE server container setup
└── jenkins-agent/
    ├── server.py             ← MCP entry point (FastMCP, 24 tools, SSE + stdio)
    ├── main.py               ← CLI entry point (REPL loop)
    ├── agent.py              ← Gemini agent loop (Observe→Think→Act)
    ├── config.py             ← AppConfig/JenkinsConfig/GeminiConfig/SafetyConfig/ServerConfig
    ├── jenkins_client.py     ← All Jenkins HTTP API calls
    ├── guardrails.py         ← Allowlist + rate limit + approval
    ├── cascade_rules.py      ← Auto-derives Jenkins reactive params from Profile
    ├── dispatcher.py         ← CLI tool dispatch table (14 tools)
    ├── tool_schemas.py       ← Gemini function declarations (14 CLI tools)
    ├── tools.py              ← Re-export facade (dead weight, ignore it)
    ├── service_registry.py   ← loads services.json, lookup_service()
    ├── regression.py         ← 17-service regression pipeline + RegressionRunner
    ├── codecoverage.py       ← 3-step CodeCoverage workflow + CodeCoverageRunner
    ├── pipeline.py           ← Deploy+test pipeline orchestrator (PipelineManager, two modes)
    ├── actions.py            ← Guarded write ops (trigger_build, abort_build)
    ├── store.py              ← SQLite run persistence (RunStore, survives restarts)
    ├── Dockerfile            ← Container image for SSE deployment
    ├── services.json         ← 43 service → Jenkins job mappings
    ├── regression_config.json ← 17 jobs × params config
    ├── .env                  ← Real credentials (gitignored, but present)
    ├── requirements.txt      ← Loose deps
    ├── requirements.lock     ← Pinned deps
    ├── setup.sh              ← One-command setup
    ├── examples/
    │   └── connect_agent.py  ← Python MCP client over SSE example
    └── tests/
        ├── test_guardrails.py
        ├── test_cascade_rules.py
        ├── test_execute_tool.py
        └── test_job_path.py
```

---

## How to Run

### Prerequisites
- Python 3.11+
- A `.env` file with `JENKINS_URL`, `JENKINS_USER`, `JENKINS_API_TOKEN`
- For CLI mode: also `GEMINI_API_KEY`

### Quick setup
```bash
cd jenkins-agent
chmod +x setup.sh && ./setup.sh
```

### MCP Server (for Cursor/Claude Desktop)
```bash
cd jenkins-agent
source venv/bin/activate
python server.py                          # stdio transport (default for Cursor)
SERVER_TRANSPORT=sse python server.py     # SSE on http://0.0.0.0:9001/sse
open http://localhost:9001/ui             # browser tool dashboard (21 tools)
```

### CLI Agent (Gemini-powered terminal chat)
```bash
cd jenkins-agent
source venv/bin/activate
python main.py             # interactive REPL
python main.py -q "list jobs"   # one-shot query
python main.py --check     # connectivity test
```

### Run Tests
```bash
cd jenkins-agent
source venv/bin/activate
python -m pytest tests/ -v
```

---

## Important Commands

| Task | Command |
|---|---|
| Start MCP server (stdio) | `python jenkins-agent/server.py` |
| Start MCP server (SSE) | `cd jenkins-agent && SERVER_TRANSPORT=sse python server.py` |
| Open tool dashboard | `open http://localhost:9001/ui` (24 tools; auth required in SSE mode) |
| Health check | `curl http://localhost:9001/health` |
| Poll live run state | `curl "http://localhost:9001/run-status?id=<run_id>"` |
| List all runs | `curl "http://localhost:9001/runs?type=pipeline"` |
| Start CLI | `python jenkins-agent/main.py` |
| Check connectivity | `python jenkins-agent/main.py --check` |
| Run all tests | `cd jenkins-agent && python -m pytest tests/ -v` |
| Install pinned deps | `pip install -r jenkins-agent/requirements.lock` |
| Install loose deps | `pip install -r jenkins-agent/requirements.txt` |

---

## Key Risks

1. **CRITICAL**: `.cursor/mcp.json` contains real Jenkins credentials. It is NOT in `.gitignore`. Do not push this repo to any remote without fixing this.
2. **Jenkins over HTTP**: All credential exchange is unencrypted. On the same network = sniffable.
3. **CLI missing CodeCoverage, deploy_service, and pipeline tools**: `dispatcher.py` has 14 tools (includes `get_regression_status`; regression is now non-blocking via `RegressionManager`). MCP server has 24. CLI still cannot run CodeCoverage, `deploy_service`, or `run_pipeline`.
4. **`ALLOWED_JOBS` empty by default** = any job can be triggered.
5. **SSE auth is opt-in**: Set `MCP_AUTH_TOKEN` env var to enable bearer token auth. Without it, any client can connect to the SSE endpoint.

---

## Coding Conventions Found

- Python 3.11+, `from __future__ import annotations` in every file
- Dataclasses for config and state objects (`@dataclass`)
- Type hints on all function signatures (params and return types)
- All public functions have docstrings written for LLM consumption (clear, functional descriptions)
- Internal-only classes and functions prefixed with `_` (e.g., `_RunState`, `_execute_step1`)
- Error results returned as `{"error": "..."}` dicts — never raise exceptions to callers
- `threading.Lock()` wrapping all mutations to shared state dicts
- JSON configs external to code (`services.json`, `regression_config.json`) — not hardcoded in Python
- Tests use class-based structure (`class TestXxx:`) with descriptive method names

---

## Safe Areas to Modify

- `services.json` — add/remove/update service → job mappings freely
- `regression_config.json` — add/modify job params for regression pipeline
- `guardrails.py` — adjust allowlist/rate limit/approval logic (well-tested)
- `cascade_rules.py` — add new reactive param rules (well-tested)
- `tool_schemas.py` — add new Gemini function declarations
- `server.py` — add new `@mcp.tool()` decorators (low risk)
- `tests/` — add tests freely
- `.env.example` — update examples

---

## Dangerous Areas to Modify

| File | Why Dangerous |
|---|---|
| `regression.py` | Complex threading + parallel phases. `_execute()` monkey-patches `_runner`. Easy to introduce subtle race conditions. |
| `pipeline.py` | Two-mode orchestrator with ThreadPoolExecutor for parallel pre-deploy. `_mark_interrupted_runs()` in RunStore will corrupt live run state if a new RunStore is created in a separate process — always use `/run-status` endpoint for external polling. |
| `codecoverage.py` | Step dependency logic (Step 2 requires Step 1 SUCCESS). LRD date capture timing is critical. |
| `jenkins_client.py` | HTTP retry + wait_for_build loop. Changes here affect every Jenkins interaction. |
| `.cursor/mcp.json` | Contains live credentials. Any change should also check gitignore. |
| `config.py` | The `load_dotenv()` call at module level has side effects at import time. |
| `dispatcher.py` | Changes here only affect CLI mode, not MCP mode — easy to create feature parity bugs. |

---

## Next Recommended Actions

1. **Immediate**: Add `.cursor/mcp.json` to `jenkins-agent/.gitignore` (or root `.gitignore`)
2. **Immediate**: Rotate Jenkins API token (`ajeeshnair`'s current token is in this repo)
3. **Short term**: Add `GEMINI_API_KEY` to the `.env` file so CLI mode works
4. **Medium term**: Add `test_jenkins_client.py` using `responses` mock library
5. **Medium term**: Add CodeCoverage and `deploy_service` to `dispatcher.py` for full CLI parity
6. **Medium term**: Set `MCP_AUTH_TOKEN` before exposing SSE endpoint outside localhost
