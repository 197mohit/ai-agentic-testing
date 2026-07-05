"""Manages git repos under the configured checkout root (e.g. pgRepos)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from ..core.config import (
    force_reload_services_config,
    get_checkout_root,
    get_service_config,
    get_service_repo_path,
)
from ..core.git_client import GitClient

logger = logging.getLogger(__name__)


class RepoAgent:
    def checkout(self, service: str, branch: str, fetch: bool = True, run_id: Optional[str] = None) -> str:
        git = GitClient.for_service(service, run_id=run_id)
        if fetch:
            try:
                git.fetch()
            except RuntimeError as e:
                logger.warning("fetch skipped (no remote access): %s", e)
        git.checkout(branch)
        current = git.current_branch()
        return f"Checked out '{current}' in {git.repo_path}"

    def clone(self, url: str, service: str) -> str:
        target = get_checkout_root() / service
        git = GitClient.clone(url, target)
        return f"Cloned {url} → {git.repo_path}"

    def clone_service(self, service: str) -> str:
        """Clone using clone_url + local_path from configs/services.yaml."""
        cfg = get_service_config(service)
        if not cfg:
            # Config may be stale (TTL not yet expired). Force a reload and retry once.
            logger.warning(
                "Service '%s' not found in cached services.yaml; forcing reload from disk", service
            )
            force_reload_services_config()
            cfg = get_service_config(service)
        if not cfg:
            raise ValueError(
                f"Unknown service '{service}'. Add an entry under services: in configs/services.yaml"
            )
        url = cfg.get("clone_url")
        if not url:
            raise ValueError(f"No clone_url configured for service '{service}'")
        path = get_service_repo_path(service)
        if path.exists():
            return f"Repo already exists at {path}"
        path.parent.mkdir(parents=True, exist_ok=True)
        GitClient.clone(url, path)
        return f"Cloned {url} → {path}"

    def pull(self, service: str) -> str:
        git = GitClient.for_service(service)
        git.pull()
        return f"Pulled latest for {service} at {git.repo_path}"

    def sync(self, service: str) -> str:
        """Fetch remotes and fast-forward pull on the current branch."""
        git = GitClient.for_service(service)
        try:
            git.fetch()
        except RuntimeError as e:
            import typer

            typer.echo(f"  ⚠ fetch failed: {e}", err=True)
        git.pull()
        return f"Synced {service} at {git.repo_path} (branch {git.current_branch()})"

    def current_branch(self, service: str) -> str:
        git = GitClient.for_service(service)
        return git.current_branch()

    def repo_path(self, service: str) -> Path:
        return get_service_repo_path(service)
