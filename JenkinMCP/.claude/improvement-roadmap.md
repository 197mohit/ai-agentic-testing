# Improvement Roadmap — JenkinMCP

> Prioritized by: impact first, then effort.
> Status: Generated 2026-04-27 post deep analysis.

---

## P0 — Fix Immediately (Security / Correctness)

### 1. Add `.cursor/mcp.json` to `.gitignore`

**Why**: The file contains live Jenkins credentials (user + API token) and is currently NOT gitignored. One `git push` leaks them.

**Fix**:
```bash
echo ".cursor/mcp.json" >> jenkins-agent/.gitignore
# If it's already tracked in git:
git rm --cached .cursor/mcp.json
git commit -m "gitignore: untrack cursor mcp config with credentials"
```

---

### 2. Rotate Jenkins API Token

**Why**: Token `11b70984d8c26676f51fc57024a25c58fa` for user `ajeeshnair` is committed in `.env` and `.cursor/mcp.json`. Even after gitignoring, the value should be considered compromised if this repo has ever had a remote.

**Fix**: Login to Jenkins → User `ajeeshnair` → Configure → API Token → Revoke + Regenerate. Update `.env` and `.cursor/mcp.json` with the new token.

---

### 3. Add `GEMINI_API_KEY` to `.env`

**Why**: The CLI mode (`main.py`) fails immediately without this. The current `.env` has Jenkins creds but no `GEMINI_API_KEY`. New team members running `python main.py` get a confusing config error.

**Fix**: Add `GEMINI_API_KEY=<your-key>` to `jenkins-agent/.env`.

---

### 4. Enforce HTTPS in `JenkinsConfig.validate()`

**Why**: Current Jenkins URL is `http://` — credentials are sent in clear text over the internal network. At minimum, warn about this.

**Fix** in `config.py`:
```python
def validate(self) -> list[str]:
    errors = []
    if not self.url:
        errors.append("JENKINS_URL is required")
    elif self.url.startswith("http://"):
        errors.append("WARNING: JENKINS_URL uses plain HTTP — credentials are unencrypted")
    ...
```

---

## P1 — High Impact Bugs / Architecture Fixes

### 5. Fix `RegressionManager._execute()` Thread Safety

**Why**: `_execute()` does `self._runner._trigger_and_monitor = ...` — monkey-patching a private method on a shared object. If two regression runs start concurrently, they race on the same `_runner` instance.

**Current (bad)**:
```python
# regression.py:398
original_trigger = self._runner._trigger_and_monitor
def _tracking_trigger(job_key, label, params):
    ...
self._runner._trigger_and_monitor = _tracking_trigger  # <-- shared object mutation
```

**Fix**: Add a `progress_callback` parameter to `RegressionRunner.run()`:
```python
class RegressionRunner:
    def run(self, profile, branch, on_progress=None) -> dict:
        ...
        jr = self._trigger_and_monitor(job_key, label, params)
        if on_progress:
            on_progress(jr)
        ...
```

Then `RegressionManager._execute()` passes a closure:
```python
def on_progress(jr):
    with self._lock:
        state.completed_jobs.append({...})

self._runner.run(profile, branch, on_progress=on_progress)
```

This also eliminates the `_execute()` code duplication — `RegressionRunner.run()` becomes the single implementation.

---

### 6. Add Persistent State for Regression and CodeCoverage Runs

**Why**: Kill the MCP server mid-regression → all run IDs are lost. Any polling from Cursor returns "No regression run found with id '...'". This will happen in production.

**Fix**: Serialize `_runs` to SQLite or a JSON file on disk.

```python
# regression.py
import sqlite3, json

class RegressionManager:
    def __init__(self, runner, state_file="regression_runs.db"):
        self._db = sqlite3.connect(state_file, check_same_thread=False)
        self._init_db()
        ...

    def _init_db(self):
        self._db.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                state_json TEXT,
                created_at REAL
            )
        """)
```

Simplest version: write `_runs` state to a `.json` file after every status update, reload on startup.

---

### 7. Add CodeCoverage Tools to CLI Dispatcher (`dispatcher.py`)

**Why**: CodeCoverage workflow (`start_codecoverage`, `start_codecoverage_uploader`, `start_jacoco_comparison`) only works in MCP mode. CLI users get nothing.

**Fix** in `dispatcher.py`: add a `CodeCoverageManager` to `build_dispatch()`:

```python
from codecoverage import CodeCoverageManager

def build_dispatch(client, guardrails, safety_cfg=None):
    cc_manager = CodeCoverageManager(client)
    return {
        ...existing tools...,
        "start_codecoverage": lambda a: cc_manager.start_step1(a.get("params", {})),
        "start_codecoverage_uploader": lambda a: cc_manager.start_step2(
            a["run_id"], a.get("date"), a.get("executed_on", "CodeCoverage")
        ),
        "start_jacoco_comparison": lambda a: cc_manager.start_step3(a["run_id"]),
        "get_codecoverage_status": lambda a: cc_manager.get_status(a["run_id"]),
        "list_codecoverage_runs": lambda _: cc_manager.list_runs(),
    }
```

Also add the corresponding declarations to `tool_schemas.py` (FUNCTION_DECLARATIONS).

---

### 8. Add TTL / LRU Eviction for `_runs` Dicts

**Why**: `_runs` in both `RegressionManager` and `CodeCoverageManager` grows forever. After 200+ runs the process holds all state in memory.

**Fix**: After every status update, evict runs older than 24 hours or cap at 200 most recent:

```python
def _evict_old_runs(self):
    cutoff = time.time() - 86400  # 24h
    with self._lock:
        expired = [rid for rid, s in self._runs.items()
                   if s.finished_at and s.finished_at < cutoff]
        for rid in expired:
            del self._runs[rid]
```

---

## P2 — Test Coverage (Critical Paths Untested)

### 9. Write `tests/test_jenkins_client.py`

Use the `responses` mock library (already in `requirements.txt`).

Priority test cases:
- `list_jobs()` — flat + recursive with folders
- `get_job_parameters()` — with reactive params
- `get_build_params()` — with ParametersAction + CauseAction
- `find_builds_by_param()` — parallel search, match + no-match
- `trigger_build()` — with and without params
- `wait_for_queue()` — timeout, cancelled item, normal flow
- `wait_for_build()` — timeout, FAILURE result, SUCCESS result
- `ping()` — success and connection error

```python
import responses
from jenkins_client import JenkinsClient
from config import JenkinsConfig

@responses.activate
def test_list_jobs_flat():
    responses.add(responses.GET, "http://jenkins:8080/api/json",
                  json={"jobs": [{"name": "my-job", "_class": "...", "color": "blue"}]})
    client = JenkinsClient(JenkinsConfig(url="http://jenkins:8080", user="u", api_token="t"))
    jobs = client.list_jobs()
    assert jobs[0]["name"] == "my-job"
```

---

### 10. Write `tests/test_regression.py`

Priority test cases:
- `_build_params()` — correct param assembly per job key
- `RegressionRunner.run()` — mock `trigger_and_wait`, verify all jobs run regardless of failures
- `RegressionManager.start()` — verify run_id returned, state tracked
- `RegressionManager.get_status()` — RUNNING and COMPLETED states
- Phase ordering — Phase 2 only starts after Phase 1 completes

---

### 11. Write `tests/test_codecoverage.py`

Priority test cases:
- `start_step1()` → Step 1 triggered, LRD saved from previous build
- `start_step2()` → blocked if Step 1 != SUCCESS
- `start_step3()` → blocked if Step 2 != SUCCESS, LRD passed correctly
- `get_status()` → all 3 steps reflected correctly
- Service iteration — all 11 uploader services run, all 10 jacoco services run

---

### 12. Write `tests/test_service_registry.py`

- Exact match: `lookup_service("theia")` returns correct job
- Partial match: `lookup_service("thei")` still resolves
- Unknown service returns `{"error": ..., "available": [...]}`
- `list_services()` returns all 37 services

---

## P3 — Infrastructure & Developer Experience

### 13. Create Dockerfile

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY jenkins-agent/requirements.lock requirements.lock
RUN pip install --no-cache-dir -r requirements.lock
COPY jenkins-agent/ .
USER nobody
CMD ["python", "server.py", "--transport", "sse"]
```

With `.dockerignore`:
```
.env
venv/
__pycache__/
*.pyc
.pytest_cache/
```

---

### 14. Pin `mcp` in `requirements.txt` ✅ DONE

`requirements.lock` now pins `mcp==1.27.0` along with all server deps (`uvicorn==0.46.0`, `starlette==1.0.0`, `anyio==4.13.0`, `httpx-sse==0.4.3`, `sniffio==1.3.1`). Use `pip install -r requirements.lock` for reproducible installs.

---

### 15. Use `requirements.lock` in `setup.sh`

```bash
# Change line in setup.sh from:
"$VENV_DIR/bin/pip" install --quiet -r "$SCRIPT_DIR/requirements.txt"

# To:
"$VENV_DIR/bin/pip" install --quiet -r "$SCRIPT_DIR/requirements.lock"
```

---

### 16. Remove Org-Specific Defaults from `setup.sh`

```bash
# Change from:
read -p "  Jenkins URL [http://10.170.2.137:8080/]: " JENKINS_URL
JENKINS_URL="${JENKINS_URL:-http://10.170.2.137:8080/}"
...
read -p "  AWS Account ID [929265682896]: " AWS_ACCOUNT_ID
AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID:-929265682896}"

# To:
read -p "  Jenkins URL: " JENKINS_URL
if [ -z "$JENKINS_URL" ]; then
    echo "Jenkins URL is required"
    exit 1
fi
...
read -p "  AWS Account ID (optional): " AWS_ACCOUNT_ID
```

---

### 17. Delete `tools.py`

It's a pure re-export facade. Nothing in the repo needs it. It confuses new engineers.

```bash
rm jenkins-agent/tools.py
git rm jenkins-agent/tools.py
```

First, verify nothing imports from it:
```bash
grep -r "from tools import\|import tools" jenkins-agent/ --include="*.py"
# Should return empty
```

---

### 18. Fix README Tool Count ✅ DONE

`README.md` updated: CLI now shows 14 tools (added `get_regression_status`; regression is non-blocking). MCP server correctly documented as 24 tools. Phase count corrected to 3 throughout.

---

## P4 — Product Enhancements

### 19. Add Service Validation at Startup

Warn if a job path in `services.json` or `regression_config.json` doesn't exist on the connected Jenkins:

```python
# In server.py bootstrap:
def _validate_service_registry(client, services):
    missing = []
    for name, info in services.items():
        job = info.get("deploy_job")
        if job:
            try:
                client.get_job_info(job)
            except Exception:
                missing.append(f"{name} → {job}")
    if missing:
        logger.warning("Services with missing Jenkins jobs: %s", missing)
```

---

### 20. Add MCP Progress Notifications for Regression

Instead of requiring the user to manually call `get_regression_status(run_id)`, push progress updates via MCP notifications:

```python
# In RegressionManager._execute():
# When each job completes:
await mcp.notify("regression/progress", {
    "run_id": run_id,
    "job": jr.label,
    "result": jr.result,
    "phase": state.current_phase,
})
```

This requires switching to async MCP with SSE transport.

---

## Summary Table

| # | Item | Priority | Effort | Risk if skipped |
|---|---|---|---|---|
| 1 | Gitignore `.cursor/mcp.json` | P0 | 5 min | Credential leak on push |
| 2 | Rotate Jenkins API token | P0 | 30 min | Active credential exposure |
| 3 | Add GEMINI_API_KEY to .env | P0 | 5 min | CLI broken for new users |
| 4 | Enforce HTTPS validation | P0 | 30 min | Network credential sniffing |
| 5 | Fix RegressionManager thread safety | P1 | 2h | Silent data corruption on concurrent runs |
| 6 | Add persistent run state | P1 | 4h | Lost run IDs on server restart |
| 7 | Add CodeCoverage to CLI | P1 | 1h | Feature parity gap |
| 8 | Run eviction TTL | P1 | 1h | Memory leak |
| 9 | Test jenkins_client.py | P2 | 4h | Untested core HTTP layer |
| 10 | Test regression.py | P2 | 4h | Untested critical orchestration |
| 11 | Test codecoverage.py | P2 | 3h | Untested workflow logic |
| 12 | Test service_registry.py | P2 | 1h | Silent wrong service resolution |
| 13 | Dockerfile | P3 | 1h | Manual setup friction |
| 14 | ~~Pin mcp version~~ | ~~P3~~ | ✅ Done | — |
| 15 | Use requirements.lock in setup.sh | P3 | 10 min | Non-reproducible installs |
| 16 | Remove IP/account defaults in setup.sh | P3 | 15 min | Info disclosure |
| 17 | Delete tools.py | P3 | 10 min | Confusion |
| 18 | ~~Fix README tool count~~ | ~~P3~~ | ✅ Done | — |
| 19 | Service validation at startup | P4 | 2h | Silent job 404s in regression |
| 20 | MCP progress notifications | P4 | 3h | Manual polling UX friction |
