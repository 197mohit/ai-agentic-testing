# memory-agent

## Role
Service memory updater (`MemoryAgent`). Persists learned patterns after a pipeline run into `memory/<service>.md`.

Maps to pipeline stage: **Context_Saving**.

## Responsibilities
- Read existing `memory/<service>.md` (or create from template)
- LLM-updates **Known Good Patterns**, **Known Bad Patterns**, **Open Observations**
- Append-only **Ticket History** line for the Jira ticket (never rewritten by LLM)
- Bump YAML frontmatter `version` and `last_updated`

## Memory file format (`memory/<service>.md`)
```markdown
---
service: merchant-status
last_updated: 2026-06-23
version: 1.1
---

## Known Good Patterns
## Known Bad Patterns
## Ticket History        ← append-only
## Open Observations
```

Replaces historical `resolution.md` for auto-updated compile/runtime fix patterns.

## Trigger conditions
- **Orchestrator/Kafka:** `MemoryWorker` consumes `deployment.completed` OR `deployment.failed` (terminal gate)
- **CLI:** `python main.py memory update <service>` (runs directly, no deployment gate)
- Skipped when `--skip-memory` passed to `run` / `POST /workflow`

## Expected outputs
- Updated `QACopilot/memory/<service>.md`
- Orchestrator artifact: `outputs/runs/<run_id>/memory.json`
- Kafka event: `memory.updated` → run marked `completed` in SQLite

## Constraints
- MANDATORY context for LLM update: `load_framework_context()` + `load_service_memory()`
- Phase: `memory_update` (haiku tier per `llm-routing.yaml`)
- File lock on `memory/.{service}.lock` prevents concurrent writes (parallel runs)
- `try_complete_run()` atomically sets `status=completed` — must not clobber `failed` state
- Do not expose credentials in memory files

## Downstream consumers
- `context_loader.load_service_memory()` — injected into QA plan and scaffold prompts
- `PromptBuilder` memory section (1500 token budget)
- Future runs for same service benefit from Known Good/Bad Patterns

## Related files
- `platform/qacopilot/agents/memory_agent.py`
- `platform/qacopilot/workers/memory_worker.py`
- `platform/qacopilot/utils/file_utils.py`

## CLI Equivalent
```bash
python main.py memory update merchant-status --llm gemini
python main.py memory show merchant-status
```
