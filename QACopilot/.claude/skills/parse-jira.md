# Skill: parse-jira

Extract structured information from a Jira ticket response.

## Inputs
- Raw Jira API response (JSON)
- Ticket comments list

## Outputs
- ticket key, summary, status
- components list → mapped to service name
- branch name (from comments, regex patterns)
- PR URL (from comments)
- assignee
- labels
- description excerpt

## Branch extraction patterns
```
branch: <name>
Branch: <name>
feature/<name>
bugfix/<name>
hotfix/<name>
```

## Service mapping
Map Jira components to service names:
- "Merchant Status" → merchant-status
- "Instaproxy" → instaproxy
- "Theia" → theia
- "Refund" → refund-service

## Notes
- If branch not found in comments, return null (do not guess)
- PR URL pattern: https://*.atlassian.net/*/pullrequests/* or bitbucket URLs
