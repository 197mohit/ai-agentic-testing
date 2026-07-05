# pipeline-status

Check the status of all pipeline runs and artifacts for a ticket.

## Usage
```
/pipeline-status PG-4244
```

## Path setup

```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "
import pathlib, sys
for p in [pathlib.Path.cwd()] + list(pathlib.Path.cwd().parents):
    if (p/'main.py').exists() and (p/'platform').exists():
        print(p); sys.exit()
print(pathlib.Path.cwd())
" 2>/dev/null || pwd)}"
RUNDIR="$QACOPILOT_ROOT/outputs/runs"
```

## Step 1 — List all runs for the ticket

```bash
grep -rl '"ticket_id": "PG-4244"' "$RUNDIR" 2>/dev/null \
  | xargs -I{} dirname {} \
  | sort -r \
  | head -5
```

Or just list recent runs:
```bash
ls -lt "$RUNDIR" | head -10
```

## Step 2 — Read the run meta for the latest run

```bash
# Replace <run_id> with the actual UUID from step 1
cat "$RUNDIR/<run_id>/run_meta.json"
```

Fields to check:
- `status`: `running` | `completed` | `failed`
- `stages`: each stage shows `status` and `at` timestamp
- `options`: what flags were used (`full`, `max_repair_attempts`, etc.)

## Step 3 — Check each stage artifact

```bash
# Jira
cat "$RUNDIR/<run_id>/jira.json"

# Diff
cat "$RUNDIR/<run_id>/diff.json"

# QA plan (context-test)
cat "$RUNDIR/<run_id>/qa_plan.json"

# Scaffold
cat "$RUNDIR/<run_id>/scaffold.json"
```

## Step 4 — Check scaffold result

From `scaffold.json`, key fields:

| Field | Meaning |
|-------|---------|
| `skipped: true` | Scaffold didn't run — check `reason` |
| `compile_ok: true` | Java compiled cleanly |
| `compile_ok: false` | Compile failed — check `compile_error_tail` |
| `compile_ok: null` | Compile gate skipped (mvn not found or `--no-compile-gate`) |
| `compile_attempts` | Total passes (1 = initial only, 2+ = repair ran) |
| `pr_url` | PR was raised — link here |
| `pr_error` | PR was not raised — reason here |
| `java_files` | List of Java files written |
| `xml_path` | TestNG XML path |

## Step 5 — Check generated files on the branch

```bash
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
PGP_ROOT=$(python3 -c "from platform.qacopilot.core.config import get_pgp_automation_root; print(get_pgp_automation_root())")

git -C "$PGP_ROOT" branch | grep PG-4244
git -C "$PGP_ROOT" log --oneline PG-4244-branch | head -5
git -C "$PGP_ROOT" diff release_qa...PG-4244-branch --name-only
```

## Step 6 — Check context-test output

```bash
ls -lt "$QACOPILOT_ROOT/outputs/context_test/" | grep PG-4244 | head -3
```

## Quick health summary

Run all checks in one shot:

```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "
import pathlib, sys
for p in [pathlib.Path.cwd()] + list(pathlib.Path.cwd().parents):
    if (p/'main.py').exists() and (p/'platform').exists():
        print(p); sys.exit()
print(pathlib.Path.cwd())
" 2>/dev/null || pwd)}"

TICKET=PG-4244
RUNDIR="$QACOPILOT_ROOT/outputs/runs"
LATEST=$(grep -rl "\"ticket_id\": \"$TICKET\"" "$RUNDIR" 2>/dev/null | xargs -I{} dirname {} | sort -r | head -1)
echo "=== Latest run: $LATEST ==="
cat "$LATEST/run_meta.json" | python3 -c "import json,sys; m=json.load(sys.stdin); print('Status:', m['status']); [print(f'  {k}:', v['status']) for k,v in m.get('stages',{}).items()]"
echo "=== Scaffold ==="
cat "$LATEST/scaffold.json" 2>/dev/null | python3 -c "import json,sys; s=json.load(sys.stdin); [print(f'{k}: {v}') for k,v in s.items() if k not in ('java_files','compile_error_tail')]" 2>/dev/null || echo "scaffold.json not found"
echo "=== Context-test output ==="
ls -lt "$QACOPILOT_ROOT/outputs/context_test/" | grep "$TICKET" | head -3
```
