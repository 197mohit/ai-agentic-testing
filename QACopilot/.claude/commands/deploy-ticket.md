# deploy-ticket

Deploy a service to Jenkins and run the TestNG suite for a Jira ticket.

## Usage
```
/deploy-ticket PG-2157
/deploy-ticket PG-2157 --env qa8
/deploy-ticket PG-2157 --env qa12 --service merchant-status --branch feature/PG-2157-fix
```

## Path configuration

| What to set | Where |
|-------------|-------|
| JenkinMCP path | `configs/jenkins.yaml` → `jenkinsmcp.root` |
| JenkinMCP path (override) | Shell/env: `export JENKINSMCP_ROOT=/abs/path` |
| Jenkins credentials | `JenkinMCP/.env` → `JENKINS_URL`, `JENKINS_USER`, `JENKINS_API_TOKEN` |
| QACopilot root | Shell/env: `export QACOPILOT_ROOT=/abs/path` (auto-detected if not set) |

## What this does

```
Step 1  Resolve payload    → service, env, service_branch, automation_branch, suite_xml
                               from run artifacts (jira.json, scaffold.json)
Step 2  Deploy service     → JenkinMCP PipelineManager.start() — non-blocking
Step 3  Poll status        → every 30s until COMPLETED / ERROR / ABORTED
Step 4  Run TestNG suite   → pgp-ondemand-regression job with temp/<ticket>.xml
Step 5  Save artifact      → outputs/runs/<run_id>/deployment.json
```

## Deploy command

```bash
# Resolve QACopilot root (set QACOPILOT_ROOT env var to skip auto-detect)
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "
import pathlib, sys
for p in [pathlib.Path.cwd()] + list(pathlib.Path.cwd().parents):
    if (p/'main.py').exists() and (p/'platform').exists():
        print(p); sys.exit()
print(pathlib.Path.cwd())
" 2>/dev/null || pwd)}"

cd "$QACOPILOT_ROOT" && source .venv/bin/activate

# Standard — resolves everything from run artifacts
python main.py deploy <TICKET>

# With environment override
python main.py deploy <TICKET> --env qa8

# All fields explicit
python main.py deploy <TICKET> \
  --service <service-name> \
  --env qa12 \
  --branch feature/<TICKET>-fix \
  --test-branch <TICKET>-branch \
  --suite temp/<TICKET>.xml

# Check deployment status
python main.py deploy status <TICKET>
```

## Flags

| Flag | Default | Effect |
|------|---------|--------|
| `--env <env>` | from `jenkins.yaml` or `qa12` | Jenkins environment to deploy to (qa1–qa12, preprod, uat) |
| `--service <name>` | from jira.json artifact | Service name override |
| `--branch <branch>` | from jira.json artifact | Service feature branch to deploy |
| `--test-branch <branch>` | `<ticket>-branch` | pgp_automation branch with generated tests |
| `--suite <path>` | from scaffold.json artifact | TestNG XML path (e.g. `temp/PG-2157.xml`) |
| `--run-id <id>` | latest run for ticket | Specific run_id to read artifacts from |

## Payload resolution (auto-mode)

When only a ticket ID is given, deploy resolves fields in this order:

| Field | Resolution order |
|-------|-----------------|
| `service` | `jira.json` → `issue.components[0]` |
| `service_branch` | `jira.json` → `issue.branch` |
| `environment` | CLI `--env` → `event.metadata.environment` → `jenkins.yaml default_environment` |
| `automation_branch` | `{ticket_id}-branch` (the pushed pgp_automation branch) |
| `suite_xml` | `scaffold.json` → `xml_path` (after `testsuite/` marker) → `temp/{ticket}.xml` |

## Deployment artifact

Written to `outputs/runs/<run_id>/deployment.json`:
```json
{
  "pipeline_run_id": "...",
  "service": "merchant-status",
  "environment": "qa12",
  "service_branch": "feature/PG-2157-fix",
  "automation_branch": "PG-2157-branch",
  "suite_xml": "temp/PG-2157.xml",
  "status": "COMPLETED",
  "suite_results": {"passed": 12, "failed": 0, "skipped": 1},
  "allure_url": "https://allure.../...",
  "pr_url": "https://bitbucket.../pull-requests/42",
  "duration_seconds": 847
}
```

## Common failure modes and fixes

**JenkinMCP not found**
```bash
# Set env var or update configs/jenkins.yaml
export JENKINSMCP_ROOT=/path/to/JenkinMCP
# or: edit configs/jenkins.yaml → jenkinsmcp.root: "/path/to/JenkinMCP"
```

**Jenkins credentials missing**
```bash
# Ensure JenkinMCP/.env has all three:
JENKINS_URL=https://jenkins.paytm.internal
JENKINS_USER=your.email@paytmpayments.com
JENKINS_API_TOKEN=<token>
```

**Deployment skipped (no pr_url in scaffold artifact)**
- Scaffold ran in dry-run mode (`--write` not used) or compile gate failed
- Fix scaffold first, then run deploy manually

**Invalid environment**
```bash
# Valid values: qa1–qa12, preprod, uat
# Add custom envs in configs/jenkins.yaml → jenkins.valid_environments
```

**Deployment event in DLQ**
```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "import pathlib,sys; [print(p) or sys.exit() for p in [pathlib.Path.cwd()]+list(pathlib.Path.cwd().parents) if (p/'main.py').exists() and (p/'platform').exists()]" 2>/dev/null || pwd)}"
cd "$QACOPILOT_ROOT" && source .venv/bin/activate

# Check DLQ via REST
curl http://127.0.0.1:8000/dlq | python3 -m json.tool

# Or SQLite
sqlite3 outputs/qacopilot.db \
  "SELECT dlq_id, error FROM dlq_events WHERE stage = 'deployment';"

# Requeue after fixing the issue
curl -X POST http://127.0.0.1:8000/dlq/<dlq_id>/requeue
```

## Full example
```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "import pathlib,sys; [print(p) or sys.exit() for p in [pathlib.Path.cwd()]+list(pathlib.Path.cwd().parents) if (p/'main.py').exists() and (p/'platform').exists()]" 2>/dev/null || pwd)}"
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
python main.py deploy PG-2157 --env qa12 2>&1 | tee outputs/deploy_PG-2157.log
```

## Related skills
- `/run-ticket` — full pipeline including scaffold (deploy runs automatically after scaffold in Kafka mode)
- `/pipeline-status` — check status of a run including deployment stage
- `/debug-scaffold` — debug scaffold failures before deploying
