# Skill: llm-routing

Phase-based LLM routing with provider chains (implemented in `platform/qacopilot/llm/`).

## Config

| File | Purpose |
|------|---------|
| `configs/llm-routing.yaml` | Provider chains, phase tiers, per-phase chain overrides |
| `configs/llm.yaml` | Default provider + claudecode per-tier models |

## Environment

| Variable | Values | Effect |
|----------|--------|--------|
| `QACOPILOT_LLM_CHAIN` | `cursor_first`, `cursor_only`, `claude_only` | Global chain override (when set, bypasses per-phase `chain:`) |
| `QACOPILOT_EXECUTION_MODE` | `local_dev`, `ci` | `ci` → `ci_chain` and skips `cursor_auto` |
| `CURSOR_API_KEY` | API key | Required for `cursor_auto` slot |
| `CURSOR_LLM_CWD` | path | Working dir for Cursor Agent.prompt |
| `CURSOR_LLM_TIMEOUT_SECONDS` | seconds | Overrides `cursor_auto.timeout_seconds` in YAML (default 900) |

## Provider chains (`configs/llm-routing.yaml`)

**default_chain: `cursor_first`** — used when `QACOPILOT_LLM_CHAIN` is unset and a phase has no `chain:` override. (`configs/llm-routing.yaml:31`; code fallback in `routing_config.py:49` also defaults to `cursor_first`.)

**cursor_first**: `cursor_auto` → `claudecode_sonnet` → `claudecode_haiku` → `claude_api` → `openai` → `gemini` → `ollama`

**cursor_only**: `cursor_auto` only — no fallback (fails if Cursor bridge errors)

**claude_only**: claudecode + API providers (no Cursor)

### Per-phase overrides (when `QACOPILOT_LLM_CHAIN` unset)

| Phase | Chain |
|-------|--------|
| `testcase_generation` (scaffold) | `cursor_first` |
| `compile_repair` | `cursor_first` |
| all others | `default_chain` (`cursor_first`) |

## Phase tiers (Opus governance)

Opus is only used when the phase is in `opus_only_phases`:

- `architecture_analysis`
- `semantic_coverage_reasoning`
- `adaptive_learning_governance`
- `multi_jira_risk_analysis`
- `failure_root_cause_deep`

All other phases use haiku/sonnet per `phases:` in `llm-routing.yaml` (e.g. `context_test_plan` → sonnet, not Opus).

## Code API

```python
from qacopilot.llm.phases import CONTEXT_TEST_PLAN
from qacopilot.llm.router import get_provider_for_phase, llm_complete

# Preferred for one-shot calls
resp = llm_complete(CONTEXT_TEST_PLAN, prompt, llm_override=None)

# For agents that call .complete() on a provider object
llm = get_provider_for_phase(CONTEXT_TEST_PLAN, llm_override=None)
resp = llm.complete(prompt)
```

Legacy `get_provider(override, task_tier=...)` still works without chain fallback.

## Cursor Auto setup

```bash
cd QACopilot
npm install
export CURSOR_API_KEY=your_key
# Optional: export CURSOR_LLM_TIMEOUT_SECONDS=900
```

Bridge script: `scripts/cursor_llm_prompt.mjs` (stdin prompt → JSON stdout).

## Observability

Logs: `[llm_routing] phase=... chain=... selected=...`

Thread-local: `get_last_routing_decision()` from `chain_executor`.

## CLI override

```bash
python main.py run PG-2157 --llm claudecode
```

`--llm` still overrides the default provider name; chain selection is via `QACOPILOT_LLM_CHAIN` or per-phase `chain:` in YAML.
