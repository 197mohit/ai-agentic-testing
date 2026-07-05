# repo-checkout

Fetch and checkout a branch for a service repository.

## Usage
```
/repo-checkout merchant-status feature/PG-2157-fix
```

## What this does
1. Looks up service path in configs/services.yaml
2. Falls back to `git.checkout_root/<service>` (see `configs/integrations.yaml`) if not in config
3. Runs `git fetch --all --prune`
4. Runs `git checkout <branch>`
5. Confirms current branch

## Output
- Confirmed branch and repo path
- Error if branch doesn't exist (run repo-clone first)

## Important
- Never clones inside QACopilot/
- ALL service repos live under `git.checkout_root` (default `~/pgRepos`)
- This includes merchant_status and instaproxy — checkout_root only, never inside QACopilot

## CLI equivalent
```bash
python main.py repo checkout merchant-status feature/PG-2157-fix
```
