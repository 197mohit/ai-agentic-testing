# repo-sync

Fetch all remotes and fast-forward pull for a service repository (current branch).

## Usage
```
/repo-sync merchant-status
```

## What this does
1. Resolves local repo path from `configs/services.yaml` (`local_path` or `repo_path`), or `git.checkout_root/<service>`
2. Runs `git fetch --all --prune`
3. Runs `git pull --ff-only` on the current branch

## Output
- Confirmed repo path and branch after sync

## Important
- Service repos live only under `git.checkout_root` from `configs/integrations.yaml` (never inside QACopilot)

## CLI equivalent
```bash
python main.py repo sync merchant-status
```
