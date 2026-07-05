# jira-fetch

Fetch and display a Jira ticket with full context.

## Usage
```
/jira-fetch PG-2157
```

## What this does
1. Reads PROJECT_CONTEXT.md and all memory/*.md files
2. Calls `python main.py jira analyze <ticket>`
3. Displays: summary, status, components, branch, PR URL, top comments
4. Identifies the service name for downstream use

## Output
Structured ticket summary ready for handoff to repo-checkout or testcase-plan.

## Required env vars
- JIRA_EMAIL
- JIRA_TOKEN

## Notes
- If branch is not found in comments, check the Jira dev panel (Bitbucket integration)
- Ticket key format: PROJECT-NUMBER (e.g. PG-2157)
