# jira-agent

## Role
Jira workflow intelligence agent (`JiraAgent`). First stage of the pipeline — **Jira_Validation**.

## Responsibilities
- Fetch Jira tickets by key or JQL query
- Identify tickets with status "Ready For QA"
- Extract branch name, PR URL, components, labels from ticket + dev-status API + comments
- Extract Confluence design doc URLs (`extract_design_doc_urls`) for `DesignDocWorker`
- Summarize ticket context for downstream agents
- Map Jira component → QACopilot service via `configs/services.yaml`

## Trigger Conditions
- User mentions a Jira ticket key (e.g. PG-2157)
- User asks "what's ready for QA"
- User wants to analyze a ticket
- Any workflow starting with a Jira ticket
- Poller (`orchestrator/poller.py`) auto-triggers on Ready For QA tickets

## Expected Outputs
- Structured ticket summary (key, summary, status, components, branch, PR, comments)
- Identified service name + `skill_key`
- Branch name for repo-agent checkout
- `design_doc_urls` list (if present in description/comments)
- Orchestrator artifact: `outputs/runs/<run_id>/jira.json`
- Handoff context for repo-agent, design-doc-agent, context-test-agent

## Branch / PR resolution order
1. Jira dev-status API (`/rest/dev-status/1.0/issue/detail`) — linked branches + PRs
2. Scan ticket comments for branch name patterns
3. If not found: report `"branch not identified — check Jira dev panel"`

## API notes
- Jira search uses `POST /rest/api/3/search/jql` (legacy `/search` returns **410 Gone**)
- Requires `JIRA_EMAIL` + `JIRA_TOKEN` in `.env`; optional `JIRA_BASE_URL`
- TA doc generation (`integrations.yaml` → `ta_doc`) may run post-validation (non-fatal)

## Poller env vars (`.env`)
```
POLLER_TASK_ASSIGNEE=you@paytmpayments.com    # Pass 1: direct tasks
POLLER_EPIC_ASSIGNEE=other@paytmpayments.com  # Pass 2: epic children
POLLER_ENV=ite                                 # default deploy environment
```

## Constraints
- Never guess branch names — extract or report missing
- Do not fetch more than 50 comments per ticket
- Fail fast with clear message if Jira credentials missing

## Related files
- `platform/qacopilot/agents/jira_agent.py`
- `platform/qacopilot/core/jira_client.py`
- `platform/qacopilot/workers/jira_worker.py`

## CLI Equivalent
```bash
python main.py jira analyze PG-2157
python main.py jira scan
python main.py jira ready-for-qa
```
