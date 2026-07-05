# Commands Reference — JenkinMCP

> Quick reference for all useful commands in this project.

---

## Setup

```bash
# One-command setup (creates venv, installs deps, prompts for credentials)
cd jenkins-agent
chmod +x setup.sh && ./setup.sh

# Manual setup
cd jenkins-agent
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.lock          # use pinned versions
cp .env.example .env                      # then fill in your credentials
```

---

## Running the MCP Server

```bash
cd jenkins-agent
source venv/bin/activate

# Default: stdio transport (for Cursor / Claude Desktop)
python server.py

# SSE transport for remote clients
python server.py --transport sse
```

**Cursor integration**: `.cursor/mcp.json` in workspace root auto-configures this. Toggle in Cursor → Settings → MCP.

---

## Running the CLI Agent

```bash
cd jenkins-agent
source venv/bin/activate

# Interactive REPL
python main.py

# One-shot query (non-interactive)
python main.py -q "which branch is deployed on theia qa12?"
python main.py -q "list all jobs"
python main.py -q "run regression on qa12 with branch RU_2_Feb_2026"

# Connectivity check (tests both Jenkins and Gemini)
python main.py --check
```

**Inside the REPL:**
```
/reset   → clear conversation history
/quit    → exit
```

---

## Testing

```bash
cd jenkins-agent
source venv/bin/activate

# Run all tests
python -m pytest tests/ -v

# Run specific test file
python -m pytest tests/test_guardrails.py -v
python -m pytest tests/test_cascade_rules.py -v
python -m pytest tests/test_execute_tool.py -v
python -m pytest tests/test_job_path.py -v

# Run with coverage report
python -m pytest tests/ --cov=. --cov-report=term-missing
```

---

## Dependencies

```bash
cd jenkins-agent
source venv/bin/activate

# Install pinned (reproducible, recommended)
pip install -r requirements.lock

# Install loose (for development/upgrading)
pip install -r requirements.txt

# Regenerate requirements.lock after upgrading
pip freeze > requirements.lock
```

---

## Useful Development Commands

```bash
# Check Python version (must be 3.11+)
python --version

# Validate config (checks .env is readable)
python -c "from config import AppConfig; c = AppConfig(); print(c.validate())"

# Test Jenkins connectivity manually
python -c "
from config import AppConfig
from jenkins_client import JenkinsClient
cfg = AppConfig()
client = JenkinsClient(cfg.jenkins)
print('Reachable:', client.ping())
"

# List all registered MCP tools from server
python -c "
from server import mcp
for tool in mcp.list_tools():
    print(tool.name)
"

# Verify services.json is valid
python -c "
import json
data = json.load(open('services.json'))
print(f'{len(data)} services loaded')
for k,v in data.items():
    print(f'  {k}: {v.get(\"deploy_job\",\"NO DEPLOY JOB\")}')
"

# Verify regression_config.json
python -c "
import json
data = json.load(open('regression_config.json'))
jobs = {k:v for k,v in data.items() if not k.startswith('_')}
print(f'{len(jobs)} regression jobs configured')
"
```

---

## Git Safety

```bash
# Before pushing — verify no credentials are staged
git diff --cached | grep -E "(API_TOKEN|api_key|password|secret)" && echo "DANGER: Possible secret in staged changes"

# Check if .cursor/mcp.json is tracked
git ls-files .cursor/mcp.json  # should return empty if gitignored

# Add .cursor/mcp.json to gitignore if not already
echo ".cursor/mcp.json" >> .gitignore
git rm --cached .cursor/mcp.json  # untrack if already tracked
```

---

## Common Natural Language Queries (for testing)

```
"List all Jenkins jobs"
"Which branch is deployed on theia qa12?"
"Get build status for Preprod-BnR/Deploy-theia-service-e2e build 123"
"Show me the console log for build 456 of Preprod-BnR/refund-service-e2e"
"Run regression deployment on qa12 with branch RU_2_Feb_2026"
"What's in the build queue?"
"Trigger build for mapping-service on ite with branch feature/payment-fix"
"Find which builds ran on qa12 for Preprod-BnR/Deploy-theia-service-e2e"
"Abort build 789 of Preprod-BnR/Deploy-theia-service-e2e"
"Run CodeCoverage workflow for branch RU_2_Feb_2026"
```
