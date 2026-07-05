# QACopilot × JenkinMCP — Integration Guide

_Last updated: 2026-05-13 — Java version resolution via javaVersion Active Choices param; automation_branch now via branch_name_for(); base_branch configurable. Bug fixes: _find() empty-service guard, resolver exception now falls back to default_java_version instead of None._

---

## What this integration does

After QACopilot scaffolds a PR into `pgp_automation`, this pipeline automatically:

1. Deploys the target service on the requested environment (e.g. `qa12`)
2. Triggers the TestNG regression suite for that ticket
3. Publishes Allure results back into the run artifacts

Both systems stay independent — JenkinMCP is the Jenkins orchestrator, QACopilot is the test-gen platform. The bridge is a thin adapter (`JenkinsMCPClient`) that calls JenkinMCP's existing `PipelineManager` API without duplicating credentials or logic.

---

## Architecture overview

```
QACopilot                                    JenkinMCP
─────────────────────────────────────────    ─────────────────────────
ScaffoldWorker → scaffold.done topic         JenkinsClient (HTTP)
                     │                            ↑
                     ▼                            │
              JenkinsWorker ──→ JenkinsMCPClient ─┘
              (deployment consumer)     │
                                        ▼
                               PipelineManager.start(
                                 profile, branch,
                                 run_tests=True,
                                 test_job="pgp-ondemand-regression",
                                 test_branch="PG-2157-branch",
                                 test_params={suiteXmlFile: "temp/PG-2157.xml"},
                                 java_version=21  ← resolved by JavaVersionResolver
                               )
                                        │
                                        ▼
                          deployment.started → poll every 30s
                          suite.execution.started (on TESTING phase)
                          deployment.completed / deployment.failed
```

**Key principle:** QACopilot never stores Jenkins credentials. They live in JenkinMCP's own `.env` file, read at runtime via `dotenv_values()` (no `os.environ` mutation).

**pgp_automation base branch:** The branch that ScaffoldWorker commits push against is configurable — no code change needed:
```yaml
# configs/integrations.yaml
pgp_automation:
  base_branch: release_qa   # override with PGP_AUTOMATION_BASE_BRANCH env var or edit here
```

---

## Repository structure

```
pg_automation/
├── QACopilot/
│   ├── configs/jenkins.yaml                  ← deployment config (incl. Java version config)
│   ├── platform/qacopilot/
│   │   ├── integrations/jenkinsmcp/
│   │   │   └── client.py                     ← JenkinsMCPClient
│   │   ├── parsers/
│   │   │   └── deployment_parser.py          ← NLP parser (no LLM); DeploymentPayload has java_version
│   │   ├── resolvers/
│   │   │   └── java_version_resolver.py      ← JavaVersionResolver (reads services.json)
│   │   ├── validators/
│   │   │   └── deployment_validator.py       ← DeploymentValidator (fail-fast checks)
│   │   ├── agents/
│   │   │   └── jenkins_agent.py              ← orchestration + polling + java_version resolution
│   │   ├── workers/
│   │   │   └── jenkins_worker.py             ← JenkinsWorker + ManualDeploymentWorker
│   │   └── commands/
│   │       └── deploy.py                     ← `python main.py deploy …`
│   └── docs/
│       └── pilotJenkins.md                   ← this file
└── JenkinMCP/                               ← sibling repo (independent)
    ├── .env                                  ← Jenkins credentials (never committed)
    ├── jenkins-agent/
    │   ├── pipeline.py                       ← PipelineManager (java_version in _PipelineState)
    │   ├── jenkins_client.py                 ← Jenkins HTTP client
    │   ├── service_registry.py               ← lookup_service, get_deploy_job_for_java
    │   ├── run_store.py                      ← RunStore
    │   └── config.py                         ← JenkinsConfig
    └── services.json                         ← service registry (java_version per service)
```

---

## Setup

### 1. JenkinMCP path

QACopilot locates JenkinMCP automatically as a sibling directory `../JenkinMCP`. Override if needed:

```bash
# Option A: env var
export JENKINSMCP_ROOT=/absolute/path/to/JenkinMCP

# Option B: configs/jenkins.yaml
jenkinsmcp:
  root: "/absolute/path/to/JenkinMCP"
```

Priority: `JENKINSMCP_ROOT` env var → `configs/jenkins.yaml` → auto-detect sibling.

### 2. Jenkins credentials

Set in **JenkinMCP's own `.env`** (not QACopilot's):

```bash
# JenkinMCP/.env
JENKINS_URL=https://jenkins.paytm.internal
JENKINS_USER=mohit.khare@paytmpayments.com
JENKINS_API_TOKEN=<your-token>
```

QACopilot reads these at runtime via `dotenv_values(jenkinsmcp_root/.env)`. Nothing is copied into QACopilot's environment.

### 3. configs/jenkins.yaml

```yaml
jenkinsmcp:
  root: ""                          # leave empty for auto-detect

jenkins:
  test_job: "pgp-ondemand-regression"
  default_environment: "qa12"
  valid_environments:
    - qa1
    - qa2
    - qa3
    - qa4
    - qa5
    - qa6
    - qa7
    - qa8
    - qa9
    - qa10
    - qa11
    - qa12
    - preprod
    - uat
  # Java version management
  supported_java_versions: [8, 11, 17, 21]    # any value outside this list is rejected
  default_java_version: 17                     # fallback when services.json has no java_version
  java_param_name: "javaVersion"              # Jenkins Active Choices build param name
  deploy_timeout: 1800       # 30 minutes
  suite_timeout: 3600        # 60 minutes
  queue_timeout: 300         # 5 minutes
  poll_interval: 30          # seconds between status polls
```

---

## Event flow (Kafka mode)

```
[scaffold.done]
      │  JenkinsWorker consumes — skips if scaffold failed or no pr_url
      ▼
JenkinsAgent.run()
      │  resolves: service, env, service_branch, automation_branch, suite_xml
      │  calls JenkinsMCPClient.deploy_and_test()
      ▼
[deployment.started]          ← published immediately with pipeline_run_id
      │  poll loop every 30s
      │  when phase == "TESTING":
      ▼
[suite.execution.started]     ← published when Jenkins switches to test phase
      │  continue polling
      │  terminal: COMPLETED / ERROR / ABORTED
      ▼
[deployment.completed]        ← with suite_results, allure_url, pr_url
       or
[deployment.failed]           ← with error detail
```

Consumer group: `deployment-workers` — independent from `memory-workers`; both consume `scaffold.done` without interfering.

### Kafka topics added

| Topic key | Topic name | Producer | Consumer |
|-----------|-----------|----------|----------|
| `deployment_requested` | `qacopilot.deployment.requested` | CLI / UI | ManualDeploymentWorker |
| `deployment_started` | `qacopilot.deployment.started` | JenkinsWorker | Orchestrator/UI |
| `deployment_completed` | `qacopilot.deployment.completed` | JenkinsWorker | — |
| `deployment_failed` | `qacopilot.deployment.failed` | JenkinsWorker | — |
| `suite_execution_started` | `qacopilot.suite.execution.started` | JenkinsWorker | — |
| `suite_execution_completed` | `qacopilot.suite.execution.completed` | JenkinsWorker | — |
| `suite_execution_failed` | `qacopilot.suite.execution.failed` | JenkinsWorker | — |

---

## Payload resolution

When `JenkinsWorker` receives a `scaffold.done` event, it auto-resolves the deployment payload:

| Field | Source |
|-------|--------|
| `service` | `event.service` |
| `environment` | `event.metadata.environment` → `jenkins.yaml default_environment` |
| `service_branch` | `jira.json` artifact → `issue.branch` |
| `automation_branch` | `pgp_git.branch_name_for(jira_id)` — derives from `BRANCH_SUFFIX` constant in `pgp_git_client.py`; default: `"{jira_id}-branch"` |
| `suite_xml` | `scaffold.json` artifact → `xml_path` parsed after `testsuite/` marker → `temp/PG-2157.xml` |
| `java_version` | `event.metadata.java_version` if present; else `JavaVersionResolver.resolve(service)` reads `services.json`; falls back to `default_java_version` (17) with a WARN log |

### Suite XML format

ScaffoldAgent writes `pgp_automation/testsuite/temp/PG-2157.xml`. JenkinMCP receives the relative path `temp/PG-2157.xml`. This is auto-normalized by `DeploymentParser._normalise_xml()`:

- `/pgp_automation/testsuite/temp/PG-2157.xml` → `temp/PG-2157.xml`
- `PG-2157.xml` → `temp/PG-2157.xml`
- `temp/PG-2157.xml` → unchanged

---

## CLI usage

### Manual deploy from a ticket

```bash
# Standard — resolves everything from run artifacts
python main.py deploy PG-2157

# Override environment
python main.py deploy PG-2157 --env qa8

# Override all fields
python main.py deploy PG-2157 \
  --service merchant-status \
  --env qa12 \
  --branch feature/PG-2157-fix \
  --test-branch PG-2157-branch \
  --suite temp/PG-2157.xml \
  --java-version 21

# NLP string (no ticket lookup needed)
python main.py deploy "deploy merchant-status on qa12 using branch feature/PG-2157-fix"

# Check deployment status
python main.py deploy status PG-2157
```

### With orchestrator running (Kafka mode)

When `serve` + `workers start` are running, `run --full` includes auto-deployment after scaffold:

```bash
python main.py run PG-2157 --full --llm gemini
```

Pipeline stages in order:
```
jira → repo → diff → qa_plan → scaffold → memory → deployment (auto)
```

To pass a specific environment through the pipeline:

```bash
# POST /workflow with environment field:
curl -X POST http://127.0.0.1:8000/workflow \
  -H "Content-Type: application/json" \
  -d '{
    "jira_id": "PG-2157",
    "full": true,
    "llm": "gemini",
    "environment": "qa8"
  }'
```

Or from the browser UI (`GET /ui`) → New Run form → Environment field.

---

## JenkinsMCPClient internals

```python
# platform/qacopilot/integrations/jenkinsmcp/client.py

class JenkinsMCPClient:
    def __init__(self):
        agent_dir = _get_agent_dir()          # locates JenkinMCP/jenkins-agent/
        _load_jmcp_module("config", ...)      # collision-safe sys.modules key: _jmcp_config
        _load_jmcp_module("pipeline", ...)
        _load_jmcp_module("run_store", ...)
        env = _read_jmcp_env(agent_dir)       # dotenv_values() — no os.environ mutation
        config = JenkinsConfig(
            url=env["JENKINS_URL"],
            user=env["JENKINS_USER"],
            api_token=env["JENKINS_API_TOKEN"],
        )
        self._pipeline = PipelineManager(jenkins_client, cascade_rules, RunStore())

    def deploy_and_test(self, service, environment, service_branch,
                        automation_branch, suite_xml,
                        java_version: Optional[int] = None) -> str:
        """Returns pipeline_run_id immediately (non-blocking).
        java_version is forwarded to PipelineManager.start() and injected
        as the javaVersion build param when triggering the Jenkins deploy job.
        """

    def get_pipeline_status(self, pipeline_run_id) -> dict:
        """Poll for status. Terminal: COMPLETED / ERROR / ABORTED."""
```

Module loading is collision-safe: JenkinMCP's `config.py`, `pipeline.py`, `run_store.py` are loaded with `_jmcp_<name>` keys in `sys.modules`, avoiding conflicts with any same-named modules in QACopilot or its dependencies.

---

## DeploymentParser (NLP — no LLM)

Pure regex, zero network calls. Used by `ManualDeploymentWorker` and `deploy run` CLI when a natural-language string is given instead of a structured payload.

```python
from qacopilot.parsers.deployment_parser import DeploymentParser

p = DeploymentParser()

# From NLP string
payload = p.parse("deploy merchant-status on qa12 using branch feature/PG-2157-fix from PG-2157-branch")
# DeploymentPayload(service="merchant-status", environment="qa12",
#                   service_branch="feature/PG-2157-fix", automation_branch="PG-2157-branch")

# From structured event dict (passthrough + normalisation)
payload = p.parse({"service": "merchant-status", "environment": "qa12",
                   "suite_xml": "PG-2157.xml"})
# suite_xml normalised → "temp/PG-2157.xml"
```

Patterns recognized:

| Field | Regex triggers |
|-------|---------------|
| `environment` | `qa1`–`qa12`, `preprod`, `uat`, `staging` (bare word) |
| `service_branch` | after `using`, `with branch`, `deploy branch` |
| `automation_branch` | after `from`, `test branch`, `automation branch` |
| `suite_xml` | any `*.xml` filename |
| `jira_id` | `[A-Z]+-\d+` pattern |

---

## Java Version Resolution

Jenkins deploy jobs expose a `javaVersion` **Active Choices dropdown** (build parameter) with values `java8` / `java17` / `java21`. QACopilot resolves the correct integer version from config and injects it as a build parameter — same job, JDK selected at trigger time.

### Resolution chain

```
JenkinsWorker receives scaffold.done
        │
        ▼
JenkinsAgent.run()
        │  payload.java_version is None?
        │      YES → JavaVersionResolver.resolve(service)
        │             ├─ guard: empty service → return None → default_java_version (17)
        │             ├─ exact match in services.json → uses declared java_version
        │             ├─ fuzzy substring match → uses matched entry's java_version
        │             └─ no match → falls back to default_java_version (17) + logs WARN
        │      NO  → use value from event.metadata.java_version
        │      RESOLVER RAISES → falls back to default_java_version (17) + logs WARN
        │
        ▼
DeploymentValidator.validate_all(service, java_version, environment)
        │  checks: service known, version in supported_java_versions, deploy job exists, env valid
        │
        ▼
JenkinsMCPClient.deploy_and_test(..., java_version=21)
        │
        ▼
PipelineManager.start(..., java_version=21)
        │
        ▼
_deploy_one() builds Jenkins params:
  params = {
    "Profile":      "qa12",
    "Branch":       "feature/PG-2157-fix",
    "javaVersion":  "java21",          ← formatted as f"java{version}"
    ...                                 (cascade rules fill the rest)
  }
  → trigger_and_wait(deploy_job, params)
```

**Critical invariant:** `java_version` must never be `None` when `_deploy_one()` runs — a `None` causes Jenkins to use the job-level default (typically `java8` for legacy jobs), silently deploying with the wrong JDK. The resolver and agent are both hardened against this.

### Service Java version map (services.json)

| Java version | Services |
|---|---|
| 8 | theia, payment-option, insta, ff4j-admin |
| 17 | pgproxy-notification, notification-queue-handler, communication-gateway, mapping-service |
| 21 | merchant-status, refund, saved-cards, subscription-service, links, api-gateway |

Services not listed in `services.json` fall back to `default_java_version: 17`.

### Config-only upgrades

To change a service from Java 17 → 21:
1. Edit `JenkinMCP/jenkins-agent/services.json` — update `java_version` field.
2. No code changes required. Next deployment picks up the new value automatically.

To add a version-specific deploy job for a service:
```json
"subscription-service": {
  "java_version": 21,
  "deploy_job": "Preprod-BnR/subscription-service-e2e",
  "deploy_jobs": {
    "21": "Preprod-BnR/Subscription-job-java21"
  }
}
```
`deploy_jobs[version]` takes precedence over `deploy_job`. The `javaVersion` param is always injected regardless of which job is selected.

---

## Artifact written by JenkinsWorker

`outputs/runs/<run_id>/deployment.json`:

```json
{
  "pipeline_run_id": "jmcp-uuid",
  "service": "merchant-status",
  "environment": "qa12",
  "service_branch": "feature/PG-2157-fix",
  "automation_branch": "PG-2157-branch",
  "suite_xml": "temp/PG-2157.xml",
  "java_version": 21,
  "status": "COMPLETED",
  "suite_results": {
    "passed": 12,
    "failed": 0,
    "skipped": 1
  },
  "allure_url": "https://allure.paytm.internal/...",
  "pr_url": "https://bitbucket.../pull-requests/42",
  "duration_seconds": 847
}
```

---

## Workers reference

| Worker class | topic_in | topic_out | Triggered by |
|---|---|---|---|
| `JenkinsWorker` | `qacopilot.scaffold.done` | `qacopilot.deployment.completed` | Auto after scaffold (Kafka pipeline) |
| `ManualDeploymentWorker` | `qacopilot.deployment.requested` | `qacopilot.deployment.completed` | CLI `deploy run` or UI button |

Start both via:

```bash
python main.py workers start
# or just the deployment worker:
python main.py workers start --worker deployment
```

---

## Troubleshooting

### JenkinMCP not found

```
JenkinMCPError: Cannot locate JenkinMCP. Set JENKINSMCP_ROOT or add jenkinsmcp.root to configs/jenkins.yaml
```

Fix: set `JENKINSMCP_ROOT=/path/to/JenkinMCP` in your shell or `.env`.

### Jenkins credentials missing

```
JenkinMCPError: JENKINS_URL not found in JenkinMCP .env
```

Fix: ensure `JenkinMCP/.env` has `JENKINS_URL`, `JENKINS_USER`, `JENKINS_API_TOKEN`.

### Scaffold has no PR URL — deployment skipped

JenkinsWorker skips the deployment stage when:
- `event.metadata.get("scaffold_status") == "failed"` — compile gate failed, no PR was raised
- `scaffold.json` has no `pr_url` — scaffold ran in dry-run mode or PR creation was skipped

This is expected behavior. Fix the scaffold failure first, then re-run `deploy PG-2157` manually.

### Environment not in valid list

```
DeploymentError: 'qa99' is not a valid environment. Valid: qa1–qa12, preprod, uat
```

Fix: update `valid_environments` in `configs/jenkins.yaml` or use a different env.

### Suite XML not found in scaffold artifacts

If scaffold ran without `--write` (dry-run), no XML was written. JenkinsWorker falls back to `temp/{jira_id}.xml`. Pass `--suite` explicitly when using `deploy run`:

```bash
python main.py deploy PG-2157 --suite temp/PG-2157.xml
```

### Unsupported Java version

```
DeploymentError: java_version=99 is not in supported_java_versions: [8, 11, 17, 21]
```

Fix: use a supported version or update `supported_java_versions` in `configs/jenkins.yaml`.

### Java version not configured for service

```
WARNING  qacopilot.resolvers.java_version_resolver: Service 'new-service' not found in
services.json — defaulting java_version to 17
```

This is a soft warning — deployment proceeds with the default JDK. Fix: add `java_version` to the service entry in `JenkinMCP/jenkins-agent/services.json`.

### Deploy job not found for Java version

```
DeploymentError: No deploy job found for 'subscription-service' with java_version=21
```

Fix: add `deploy_jobs.21` or ensure `deploy_job` is set in `services.json` for that service.

### Wrong Java version sent to Jenkins (e.g. `javaVersion: java8` for a Java 21 service)

Two root causes, both now fixed:

**Cause A — empty service name:** If `event.service` was empty when `JavaVersionResolver._find()` was called, the fuzzy-match (`"" in key`) returned the **first service** in `services.json` (`theia`, `java_version: 8`). The resolver would return `8` for any service with an empty name.

Fix applied: `_find()` now returns `None` immediately for empty/blank service names, falling back to `default_java_version: 17` instead.

**Cause B — resolver init exception silently swallowed:** If `JavaVersionResolver.__init__()` raised (e.g. JenkinMCP path not found), the exception was caught and `java_version` was left as `None`. A `None` is not injected as a param, causing Jenkins to use the job-level default (`java8`).

Fix applied: on resolver exception, `jenkins_agent.py` now explicitly sets `java_version` to `default_java_version` from `jenkins.yaml` (default: 17) instead of leaving it `None`.

**If you see this in production:** Check the `jenkins_agent` log for `"JavaVersionResolver failed"` or `"not found in services.json"` warnings. Also restart the FastAPI/workers process after any edit to `pipeline.py` — `_load_jmcp_module()` caches modules in `sys.modules` at first call; a stale cache means the old code (without `javaVersion` injection) stays in memory until restart.

### Deployment event in DLQ

```bash
# Check DLQ
curl http://127.0.0.1:8000/dlq | python3 -m json.tool
# Filter by stage
sqlite3 outputs/qacopilot.db "SELECT dlq_id, error FROM dlq_events WHERE stage = 'deployment';"

# Requeue after fixing the issue
curl -X POST http://127.0.0.1:8000/dlq/<dlq_id>/requeue
```

---

## Configuration reference

### `configs/jenkins.yaml`

| Key | Default | Description |
|-----|---------|-------------|
| `jenkinsmcp.root` | `""` | Absolute path to JenkinMCP checkout. Empty = auto-detect. |
| `jenkins.test_job` | `pgp-ondemand-regression` | Jenkins job name for test execution. |
| `jenkins.default_environment` | `qa12` | Used when no environment specified in the event. |
| `jenkins.valid_environments` | qa1–qa12, preprod, uat | Validation list for environment values. |
| `jenkins.supported_java_versions` | `[8, 11, 17, 21]` | Valid java version integers. Values outside this list are rejected by DeploymentValidator. |
| `jenkins.default_java_version` | `17` | Fallback when `services.json` has no `java_version` for a service. Logs WARN. |
| `jenkins.java_param_name` | `javaVersion` | Jenkins build parameter name for the JDK Active Choices dropdown. Value format: `java{version}`. |
| `jenkins.deploy_timeout` | `1800` | Seconds before deploy phase times out. |
| `jenkins.suite_timeout` | `3600` | Seconds before test suite phase times out. |
| `jenkins.queue_timeout` | `300` | Seconds to wait for Jenkins to pick up the job. |
| `jenkins.poll_interval` | `30` | Seconds between `get_pipeline_status()` calls. |

### Environment variables

| Variable | Purpose |
|----------|---------|
| `JENKINSMCP_ROOT` | Absolute path to JenkinMCP checkout. Overrides `configs/jenkins.yaml`. |
| `JENKINS_URL` | **JenkinMCP's `.env`** — Jenkins server URL. |
| `JENKINS_USER` | **JenkinMCP's `.env`** — Jenkins login username. |
| `JENKINS_API_TOKEN` | **JenkinMCP's `.env`** — Jenkins API token. |

QACopilot does **not** read `JENKINS_*` from its own environment — only from JenkinMCP's `.env`.

---

## Related docs

- [OverallFlow.md](OverallFlow.md) — full E2E pipeline including deploy step
- [Architecture_phasewise.md](Architecture_phasewise.md) — Phase 5 deployment section
- [OrchestratorCommands.md](OrchestratorCommands.md) — CLI deploy command reference
- [USAGE.md](USAGE.md) — env vars and CLI quick-reference
