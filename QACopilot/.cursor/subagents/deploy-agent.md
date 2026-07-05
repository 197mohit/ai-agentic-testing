# deploy-agent

## Role
Deployment and regression orchestration agent (`JenkinsAgent`). Triggers service deploy + TestNG suite execution via **JenkinsMCP**.

Maps to pipeline stages: **Deployment** → **ArgoCD** (verification) → **Test_Execution** (regression).

## Responsibilities
1. Validate deployment payload (service, environment, branches, suite)
2. Resolve Java version via `RuntimeStackResolver` / `JavaVersionResolver`
3. Call JenkinsMCP `deploy_and_test()` (non-blocking)
4. Poll pipeline status until terminal state
5. Publish Kafka events: `deployment.started`, `suite.execution.*`, `deployment.completed` / `deployment.failed`
6. Return result dict for `outputs/runs/<run_id>/deployment.json`

## Prerequisites (orchestrator auto-path)
1. Scaffold completed with `pr_url` (or manual deploy with explicit flags)
2. Config PR merged (if config properties required)
3. `JENKINSMCP_ROOT` set or auto-detected sibling `../JenkinMCP`
4. Jenkins credentials in **JenkinsMCP's `.env`** — never duplicated in QACopilot

## Pipeline position (Kafka)
```
scaffold.done → pr_merge_wait → config_pr → config_pr_merge_wait
  → JenkinsWorker (deployment) → deployment_verification → regression_trigger → jira_completion
  → memory_worker (gates on deployment_completed | deployment_failed)
```

Manual path: `deployment_manual` worker on `deployment.requested` topic.

## Skip conditions
- No `pr_url` from scaffold
- Scaffold skipped (`automation_scaffold.skip_components` for Coft, Settlement, Accounting)
- No `--env` / environment not configured
- Skipped deploy still emits `deployment_completed` so memory-worker fires once

## Configuration
- `configs/jenkins.yaml` — job names, environments, timeouts, `jenkinsmcp.root`
- `JenkinsMCP/jenkins-agent/services.json` — per-service Java version, deploy job mapping
- Override JenkinsMCP service key: `jenkinsmcp_service` in `configs/services.yaml` (e.g. `ui` → `checkoutjs`)

## Expected outputs
| Location | Content |
|----------|---------|
| `outputs/runs/<run_id>/deployment.json` | deploy result, suite result, Jenkins build URLs |
| Kafka events | `deployment_deployed`, `deployment_verified`, `regression_completed` |

## Constraints
- Never store Jenkins API tokens in QACopilot `.env`
- `DeploymentValidator` rejects unsupported Java versions before Jenkins API call
- Default environment from `jenkins.yaml` → `default_environment` (e.g. `qa12`, `ite`)
- Sanity suite fallback: `integrations.yaml` → `automation_scaffold.component_sanity_suites`

## Related files
- `platform/qacopilot/agents/jenkins_agent.py`
- `platform/qacopilot/workers/jenkins_worker.py`
- `platform/qacopilot/integrations/jenkinsmcp/client.py`
- `platform/qacopilot/agents/deployment_verification_agent.py`

## CLI Equivalent
```bash
# Auto from latest run artifacts
python main.py deploy PG-2157 --env qa12

# Explicit flags
python main.py deploy --service theia --env qa12 --branch RT1_Mar_2026 \
  --test-branch PG-2157-branch --suite merchantstatus.xml

# NLP string
python main.py deploy "deploy theia on qa12 using RT1_Mar_2026 and run merchantstatus.xml"

# Status check
python main.py deploy status PG-2157
```
