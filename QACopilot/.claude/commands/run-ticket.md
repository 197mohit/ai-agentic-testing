# run-ticket

Run the full QACopilot pipeline for a Jira ticket end-to-end.

## Usage
```
/run-ticket PG-4244
/run-ticket PG-4244 --llm gemini --max-repair-attempts 2
/run-ticket PG-4244 --llm claude --no-compile-gate
```

## Path configuration

Paths are resolved automatically from `configs/integrations.yaml` and env vars.
To deploy on a new server, update one of:

| What to set | Where |
|-------------|-------|
| pgp_automation path | `configs/integrations.yaml` → `pgp_automation.root` |
| pgp_automation path (override) | `.env` → `PGP_AUTOMATION_ROOT=/abs/path` |
| QACopilot root (if not running from the dir) | Shell/env: `export QACOPILOT_ROOT=/abs/path` |

## What this does (5 phases)

```
Phase 1  Jira fetch        → issue object, service name, branch, PR URL
Phase 2  Diff generation   → stat, changed_files, commit_log, full_diff (saved to artifact)
Phase 3  Context-test      → 7-section QA report + test cases → outputs/context_test/
Phase 4  Scaffold          → Java files written → compile gate → commit → push → Bitbucket PR
Phase 5  Memory update     → service memory refreshed in memory/<service>.md
```

## Run command

```bash
# Resolve QACopilot root (set QACOPILOT_ROOT env var to skip auto-detect)
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "
import pathlib, sys
for p in [pathlib.Path.cwd()] + list(pathlib.Path.cwd().parents):
    if (p/'main.py').exists() and (p/'platform').exists():
        print(p); sys.exit()
print(pathlib.Path.cwd())
" 2>/dev/null || pwd)}"

cd "$QACOPILOT_ROOT" && source .venv/bin/activate
python main.py run <TICKET> --full --llm <provider> --max-repair-attempts 2
```

## LLM choice guide

| Provider | Use when |
|----------|----------|
| `gemini` | Large diffs (>100 files), cost-sensitive |
| `claude` | Deep reasoning needed, complex business logic |
| `openai` | Balanced — good default fallback |
| `ollama` | Offline / private (no API key needed) |

## Flags

| Flag | Default | Effect |
|------|---------|--------|
| `--full` | off | Enables context-test-agent + scaffold. Without it, only qa-agent runs (no scaffold). |
| `--llm <provider>` | from llm.yaml | Override LLM for all phases |
| `--max-repair-attempts 0-2` | 1 | After compile failure, how many LLM repair passes to attempt. CLI-only cap — typer enforces `max=2` here (`commands/run.py:47-48`). The HTTP `/workflow` and `/batch` APIs (UI, batch mode) allow `0-4`, reaching deterministic import-injection (L3) and stub-fallback (L4) repair that this CLI flag can never trigger. |
| `--no-compile-gate` | off | Skip `mvn test-compile` check (PR raised regardless) |
| `--skip-memory` | off | Skip Phase 5 memory update |
| `--service <name>` | from Jira components | Override service name when auto-detect fails |
| `--base <branch>` | from services.yaml | Override diff base branch |
| `--direct` | off | Force direct mode, skip orchestrator check |

## Phase-by-phase data flow

### Phase 1 → 2
`issue.key`, `issue.components[0]` → `svc` name used in all later phases.
If components is empty and `--service` not provided → pipeline exits with error.

### Phase 2 → 3
Diff artifact saved: `stat`, `changed_files`, `commit_log`, `full_diff` (up to 8000 chars).
If diff fails → phase 3 still runs but with empty diff context.

### Phase 3 → 4
Context-test artifact: `{"type": "context_test", "output_path": "<abs_path>"}`.
Scaffold skips (not errors) if `type != "context_test"` or file doesn't exist.

### Phase 4 internal
```
parse markdown → validate specs (HARD/WARN)
  → generate Java (LLM impl or stub)
  → generate XML (testsuite/temp/<ticket>.xml)
  → write files
  → mvn -q test-compile
      PASS  → git commit → push → Bitbucket PR (with test cases in description)
      FAIL  → repair pass (up to --max-repair-attempts) → PR only if repair succeeds
              Jira comment posted on failure: branch + last 20 compile error lines
```

## Jira side effects (automatic)

| Event | Action |
|-------|--------|
| Context-test completes | Comment posted: plain-English list of generated test cases |
| PR not raised (compile fail) | Comment posted: failure reason + last 20 compile error lines + rerun command |

## Common failure modes and fixes

**Diff failed / service repo not found**
```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "import pathlib,sys; [print(p) or sys.exit() for p in [pathlib.Path.cwd()]+list(pathlib.Path.cwd().parents) if (p/'main.py').exists() and (p/'platform').exists()]" 2>/dev/null || pwd)}"
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
ls ~/pgRepos/<service>          # check repo is cloned under checkout_root
python main.py repo clone <url> <service>  # clone if missing
```

**Context-test failed: LLM empty response**
- Gemini 503: transient overload — retry the run
- Token limit: switch to `--llm gemini` for larger context window

**Scaffold skipped: no test cases parsed**
- Open `outputs/context_test/<latest>.md`, check Section 5 has `**Class:**` / `**Method:**` format
- Re-run `python main.py scaffold <ticket> --write` after manually fixing the markdown

**Compile gate FAIL after max repair attempts**
```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "import pathlib,sys; [print(p) or sys.exit() for p in [pathlib.Path.cwd()]+list(pathlib.Path.cwd().parents) if (p/'main.py').exists() and (p/'platform').exists()]" 2>/dev/null || pwd)}"
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
PGP_ROOT=$(python3 -c "from platform.qacopilot.core.config import get_pgp_automation_root; print(get_pgp_automation_root())")
cd "$PGP_ROOT"
git checkout <ticket>-branch
# fix the compile errors, then:
mvn -q test-compile
git add <files> && git commit -m "fix: compile errors"
git push origin <ticket>-branch
```

**PR not raised: credentials missing**
```bash
# Ensure QACopilot/.env has:
BITBUCKET_USERNAME=your-username
BITBUCKET_APP_PASSWORD=your-app-password
```

## Full run example
```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "import pathlib,sys; [print(p) or sys.exit() for p in [pathlib.Path.cwd()]+list(pathlib.Path.cwd().parents) if (p/'main.py').exists() and (p/'platform').exists()]" 2>/dev/null || pwd)}"
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
python main.py run PG-4244 --full --llm gemini --max-repair-attempts 2 2>&1 | tee outputs/run_PG-4244.log
```

## Step-by-step manual mode (if full run fails at a specific phase)
```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "import pathlib,sys; [print(p) or sys.exit() for p in [pathlib.Path.cwd()]+list(pathlib.Path.cwd().parents) if (p/'main.py').exists() and (p/'platform').exists()]" 2>/dev/null || pwd)}"
cd "$QACOPILOT_ROOT" && source .venv/bin/activate

# 1. Jira only
python main.py jira analyze PG-4244

# 2. Diff only
python main.py diff PG-4244

# 3. Context-test only (requires diff done)
python main.py qa plan PG-4244 --full --llm gemini

# 4. Scaffold only (requires context-test done)
python main.py scaffold PG-4244 --write --implement --llm gemini

# 5. Memory only
python main.py memory update <service-name>
```
