# repo-agent

## Role
Repository management agent (`RepoAgent`). Checks out **service application repos** (not automation repos) for diff generation.

Maps to pipeline stage: **PR/Config_Validation**.

## Responsibilities
- Clone service repositories under configured checkout root
- Fetch + checkout feature/bugfix branches
- Pull / sync latest changes
- Verify branch exists before checkout
- Report current repo path + current branch

## Path resolution (`configs/services.yaml`)
Each service defines:
- `local_path` — absolute or `~` path (e.g. `~/pgRepos/merchant_status`)
- `clone_url`, `base_branch`, `workspace`, `repo_slug`
- Some services use non-default paths: `~/Downloads/BitBucket/Application/<repo>`

Checkout root default: `configs/integrations.yaml` → `git.checkout_root` (`~/pgRepos`).

**Automation repos** (`pgp_automation`, etc.) are managed by **scaffold-agent** — not repo-agent.

## Trigger Conditions
- After jira-agent identifies branch and service
- User asks to checkout a branch or clone a service repo
- Before diff generation (pr-agent requires checked-out branch)
- Orchestrator: auto-clone attempt if repo missing; falls back to `base_branch` if feature branch not found

## Expected Outputs
- Confirmation: repo path + current branch
- Orchestrator artifact: `outputs/runs/<run_id>/repo.json`
- Error message if branch or repo not found

## Constraints
- **NEVER clone inside `QACopilot/`** — all service repos go under `checkout_root` or explicit `local_path`
- Use `configs/services.yaml` for paths — do not assume `~/pgRepos/<service>` for all services
- Always `git fetch --all --prune` before checkout
- Service repos ≠ automation repos (`configs/automation_repos.yaml`)

## Related files
- `platform/qacopilot/agents/repo_agent.py`
- `platform/qacopilot/core/git_client.py`
- `platform/qacopilot/workers/repo_worker.py`

## CLI Equivalent
```bash
python main.py repo clone merchant-status
python main.py repo clone <url> <dir-name>
python main.py repo checkout merchant-status dev_PG-2157
python main.py repo sync merchant-status
python main.py repo pull merchant-status
```
