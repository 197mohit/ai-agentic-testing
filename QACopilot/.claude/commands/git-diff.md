# git-diff

Generate an AI-powered diff summary for a Jira ticket.

## Usage
```
/git-diff PG-2157
/git-diff PG-2157 --service merchant-status --llm gemini
```

## What this does
1. Fetches ticket from Jira (identifies service + branch)
2. Runs `git diff master...HEAD` in service repo
3. Reads PROJECT_CONTEXT.md + service memory
4. Uses LLM to generate business-context-aware summary
5. Writes output to outputs/diffs/diff_<ticket>_<timestamp>.md

## Output includes
- Changed files list
- Diff stat
- AI summary: what changed, API impact, risk areas, QA focus

## LLM recommendation
- Default: Claude (deep reasoning for architecture impact)
- Gemini: if diff is very large (>200 files)

## CLI equivalent
```bash
python main.py diff PG-2157
python main.py diff PG-2157 --llm gemini
```
