# Skill: service-memory

Read, create, and update service memory markdown files.

## Memory file location
`QACopilot/memory/<service-name>.md`

## Memory file structure

Enforced by `agents/memory_agent.py` (`_SECTIONS` constant) — exactly 4 sections, no others:

```markdown
---
service: <name>
last_updated: YYYY-MM-DD
version: 1.0
---

## Known Good Patterns
<!-- Things that work and should be reused -->

## Known Bad Patterns
<!-- Things that fail at compile or runtime -->

## Ticket History
<!-- One line per ticket, most recent first — append-only, NEVER rewritten by LLM -->

## Open Observations
<!-- Things observed but not yet confirmed patterns -->
```

`MemoryAgent.update()` only sends "Known Good Patterns", "Known Bad Patterns", and "Open Observations" to the LLM for rewrite. "Ticket History" is appended programmatically (`_append_ticket_entry()`) and is never passed to the LLM — editing it by hand or via prompt has no effect, it gets overwritten by the next `update()` call from the preserved value.

## When to update
- After any PR merge for the service
- After a new ticket is analyzed
- After resolving a known issue

## Read order
Always read memory BEFORE generating test cases, diffs, or QA plans.
Memory is the institutional knowledge layer — it captures what the code doesn't.
