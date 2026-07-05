# repo-clone

Clone a service repository into the configured checkout root (default `~/pgRepos`).

## Usage
```
/repo-clone <git-url> <service-name>
```

## Example
```
/repo-clone git@bitbucket.paytm.com:pg/refund-service.git refund-service
```

## What this does
1. Validates target does not already exist
2. Clones repo to `git.checkout_root/<service-name>` (see `configs/integrations.yaml`)
3. Returns confirmation with repo path

## After cloning
Add the service to configs/services.yaml:
```yaml
refund-service:
  repo_path: ~/pgRepos/refund-service
  base_branch: master
```

## CLI equivalent
```bash
python main.py repo clone <url> refund-service
```
