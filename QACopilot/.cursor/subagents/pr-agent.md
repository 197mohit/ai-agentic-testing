# pr-agent

## Role
PR diff generation and AI-powered diff summarization (`PRAgent`). Feeds TA_Plan/Creation stage and downstream QA agents.

## Responsibilities
- Generate git diff stat, full diff, changed files, commit log
- Score Bitbucket PR sufficiency (PR-first path) before falling back to raw git diff
- Use LLM to produce business-context-aware diff summary
- Write diff summary to `outputs/diffs/`

## Trigger Conditions
- After repo-agent confirms branch is checked out
- User asks for diff summary of a ticket
- Before qa-agent or context-test-agent activation

## Diff generation
- Base branch from `configs/services.yaml` → `base_branch` per service (e.g. `RT1_Mar_2026`, `release`) — **not hardcoded `master`**
- Uses three-dot diff: `git diff <base_ref>...HEAD` via `GitClient.resolve_diff_base()`
- Kafka mode: full diff written to `outputs/diffs/full_diff_{ticket}_{ts}.txt` (QAWorker reads from disk, not Kafka payload)

## PR-first strategy (`configs/integrations.yaml` → `pr_first`)
`DiffWorker` calls `pr_sufficiency.score_or_fallback()`:

| Score | Decision | Behavior |
|-------|----------|----------|
| ≥ 0.65 (`pr_analysis_threshold`) | `pr_analysis` | Use PR data only, skip git diff |
| ≥ 0.40 (`hybrid_threshold`) | `hybrid` | Merge PR data + git diff |
| < 0.40 | `git_diff` | Git diff only |

Decision tracked in `outputs/metrics.csv` via `metrics_writer.py`.

## LLM diff summary
- Phase: `diff_summary` (haiku tier per `llm-routing.yaml`)
- Full diff compacted via `_smart_diff_slice()` — budget `6000` chars (`diff_summary_prompt.py`)
- Stat and changed-files list always included in full

## Expected Outputs
- diff stat (files changed, insertions, deletions)
- List of changed files
- Commit log
- AI-generated summary: what changed, API impact, risk areas, QA focus
- Output file: `outputs/diffs/diff_<ticket>_<timestamp>.md`
- Orchestrator artifact: `outputs/runs/<run_id>/diff.json` (includes `full_diff_path`)

## Constraints
- Read `memory/<service>.md` and service cookbook when summarizing
- Read `configs/pgp-automation.mdc` for Java/API context
- Override LLM: `--llm claude|gemini|openai|ollama`

## Related files
- `platform/qacopilot/agents/pr_agent.py`
- `platform/qacopilot/workers/diff_worker.py`
- `platform/qacopilot/core/pr_sufficiency.py`
- `platform/qacopilot/core/diff_summary_prompt.py`

## CLI Equivalent
```bash
python main.py diff PG-2157
python main.py diff PG-2157 --service merchant-status --llm gemini
```
