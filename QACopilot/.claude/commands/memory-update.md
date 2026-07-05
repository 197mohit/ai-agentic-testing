# memory-update

Generate or update a service memory markdown file.

## Usage
```
/memory-update merchant-status
/memory-update merchant-status --llm claude
```

## What this does
1. Reads existing memory from memory/<service>.md
2. Reads recent git log for the service repo
3. Reads global context (PROJECT_CONTEXT.md, etc.)
4. Uses LLM to generate/update structured memory
5. Writes to memory/<service>.md

## Memory file structure

Enforced by `agents/memory_agent.py` (`_SECTIONS` constant) — exactly 4 sections:

```markdown
---
service: <name>
last_updated: YYYY-MM-DD
version: 1.0
---

## Known Good Patterns
## Known Bad Patterns
## Ticket History        ← append-only, never rewritten by LLM
## Open Observations
```

Only "Known Good Patterns", "Known Bad Patterns", and "Open Observations" are LLM-rewritten. "Ticket History" is appended programmatically and is never sent to the LLM.

## When to run
- After a significant release
- After a PR is merged for the service
- When starting work on a new ticket for the service

## CLI equivalent
```bash
python main.py memory update merchant-status
python main.py memory show merchant-status
```
