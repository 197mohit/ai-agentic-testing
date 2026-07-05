# pr-analyze

Analyze a PR diff from a Jira ticket or direct PR URL.

## Usage
```
/pr-analyze PG-2157
/pr-analyze PG-2157 --service merchant-status --base master
```

## What this does
1. Identifies service from ticket components
2. Generates full git diff (stat + full + files + commit log)
3. Runs AI analysis with PROJECT_CONTEXT + service memory
4. Produces risk-annotated summary

## Output
- What APIs/endpoints changed
- DB schema changes (if any)
- Integration impact
- Recommended test focus
- Regression risk level

## CLI equivalent
```bash
python main.py diff PG-2157
```
