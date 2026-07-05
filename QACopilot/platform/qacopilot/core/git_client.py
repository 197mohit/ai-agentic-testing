"""Git operations wrapper using subprocess."""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import quote, urlparse, urlunparse

from .config import get_checkout_root, get_service_repo_path, get_service_worktree_path

logger = logging.getLogger(__name__)


def _authenticated_url(url: str) -> str:
    """Inject BITBUCKET_USERNAME + BITBUCKET_APP_PASSWORD into an HTTPS clone URL."""
    username = os.environ.get("BITBUCKET_USERNAME", "")
    password = os.environ.get("BITBUCKET_APP_PASSWORD", "")
    if not username or not password:
        return url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return url  # SSH URLs don't need this
    enc_user = quote(username, safe="")
    enc_pass = quote(password, safe="")
    host = parsed.hostname + (f":{parsed.port}" if parsed.port else "")
    authed = parsed._replace(netloc=f"{enc_user}:{enc_pass}@{host}")
    return urlunparse(authed)


def _to_ssh_url(https_url: str) -> Optional[str]:
    """Convert an HTTPS clone URL to its SSH equivalent.

    https://bitbucket.org/paytmteam/repo.git  →  git@bitbucket.org:paytmteam/repo.git
    https://github.com/org/repo.git            →  git@github.com:org/repo.git
    Returns None if the URL is not HTTP/HTTPS.
    """
    parsed = urlparse(https_url)
    if parsed.scheme not in ("http", "https"):
        return None
    path = parsed.path.lstrip("/")
    return f"git@{parsed.hostname}:{path}"


class GitClient:
    def __init__(self, repo_path: Path) -> None:
        self.repo_path = repo_path

    def _run(self, *args: str, check: bool = True) -> Tuple[str, str, int]:
        result = subprocess.run(
            ["git", *args],
            cwd=self.repo_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if check and result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed:\n{result.stderr}")
        return result.stdout.strip(), result.stderr.strip(), result.returncode

    def fetch(self) -> None:
        self._run("fetch", "--all", "--prune")

    def checkout(self, branch: str) -> None:
        self._run("checkout", branch)

    def current_branch(self) -> str:
        out, _, _ = self._run("rev-parse", "--abbrev-ref", "HEAD")
        return out

    def _ref_resolves(self, ref: str) -> bool:
        _, _, code = self._run("rev-parse", "--verify", ref, check=False)
        return code == 0

    def resolve_diff_base(self, base: str) -> str:
        """
        Return a ref that works in `git diff base...HEAD` when `base_branch` from
        config exists on the remote but has never been checked out locally (no local
        `refs/heads/<base>`). Tries: local name, then `origin/<base>`, then
        `git fetch origin <base>:<base>`.
        """
        if self._ref_resolves(base):
            return base
        logger.info(
            "git: diff base %r not found as a local ref — fetching origin and trying origin/%s",
            base,
            base,
        )
        try:
            self._run("fetch", "origin")
        except RuntimeError as e:
            logger.warning("git fetch origin failed: %s", e)
        origin_ref = f"origin/{base}"
        if self._ref_resolves(origin_ref):
            logger.info("git: using %s for diff (no local branch %s)", origin_ref, base)
            return origin_ref
        try:
            self._run("fetch", "origin", f"{base}:{base}")
            if self._ref_resolves(base):
                logger.info("git: fetched %s from origin into local branch", base)
                return base
        except RuntimeError as e:
            logger.warning("git fetch origin %s:%s failed: %s", base, base, e)
        raise RuntimeError(
            f"Cannot resolve diff base {base!r}. The branch may exist on the server but is not "
            f"fetched. Try: git -C <repo> fetch origin {base} && git -C <repo> checkout {base} "
            f"(or ensure origin/{base} exists after fetch)."
        )

    def diff(self, base: str, head: str = "HEAD") -> str:
        out, _, _ = self._run("diff", f"{base}...{head}", "--stat", "--no-color")
        return out

    def diff_full(self, base: str, head: str = "HEAD") -> str:
        out, _, _ = self._run("diff", f"{base}...{head}", "--no-color")
        return out

    def changed_files(self, base: str, head: str = "HEAD") -> List[str]:
        out, _, _ = self._run("diff", "--name-only", f"{base}...{head}")
        return [f for f in out.splitlines() if f.strip()]

    def log(self, base: str, head: str = "HEAD", n: int = 20) -> str:
        out, _, _ = self._run("log", "--oneline", f"{base}...{head}", f"-{n}")
        return out

    def pull(self) -> None:
        self._run("pull", "--ff-only")

    @classmethod
    def clone(cls, repo_url: str, target_dir: Path) -> "GitClient":
        if target_dir.exists():
            raise FileExistsError(f"{target_dir} already exists. Use fetch/checkout instead.")

        target_dir.parent.mkdir(parents=True, exist_ok=True)

        # Build candidate URLs: authenticated HTTPS first, then plain HTTPS, then SSH
        candidates: list[tuple[str, str]] = []
        authed = _authenticated_url(repo_url)
        if authed != repo_url:
            candidates.append((authed, repo_url))       # (actual_url, display_url)
        candidates.append((repo_url, repo_url))         # plain HTTPS (no creds)
        ssh_url = _to_ssh_url(repo_url)
        if ssh_url:
            candidates.append((ssh_url, ssh_url))

        last_err = ""
        for actual_url, display_url in candidates:
            logger.info("cloning %s → %s", display_url, target_dir)
            result = subprocess.run(
                ["git", "clone", actual_url, str(target_dir)],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                logger.info("clone succeeded via %s", display_url)
                return cls(target_dir)
            # Scrub credentials before storing error
            safe_err = result.stderr.replace(actual_url, display_url)
            logger.warning("clone attempt failed (%s): %s", display_url, safe_err.strip()[:200])
            last_err = safe_err
            # Clean up partial clone dir before retrying
            if target_dir.exists():
                import shutil
                shutil.rmtree(target_dir)

        raise RuntimeError(f"git clone failed (tried HTTPS + SSH):\n{last_err}")

    @classmethod
    def add_worktree(cls, main_repo_path: Path, worktree_path: Path) -> None:
        """Add a detached git worktree from main_repo_path at worktree_path."""
        worktree_path.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            ["git", "worktree", "add", "--detach", str(worktree_path)],
            cwd=main_repo_path,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"git worktree add failed:\n{result.stderr}")
        logger.info("worktree created: %s", worktree_path)

    @classmethod
    def remove_worktree(cls, main_repo_path: Path, worktree_path: Path) -> None:
        """Remove a worktree and prune stale refs. No-op if path is absent."""
        if not worktree_path.exists():
            return
        result = subprocess.run(
            ["git", "worktree", "remove", "--force", str(worktree_path)],
            cwd=main_repo_path,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            logger.warning("git worktree remove failed for %s: %s", worktree_path, result.stderr.strip())
        else:
            logger.info("worktree removed: %s", worktree_path)
        subprocess.run(["git", "worktree", "prune"], cwd=main_repo_path, capture_output=True, text=True)

    @classmethod
    def for_service(cls, service: str, run_id: Optional[str] = None) -> "GitClient":
        main_path = get_service_repo_path(service)
        if not main_path.exists():
            raise FileNotFoundError(
                f"Repo for '{service}' not found at {main_path}. "
                f"Run: python main.py repo clone <url> <dir-name> or clone from configs/services.yaml"
            )
        if run_id:
            worktree_path = get_service_worktree_path(service, run_id)
            if not worktree_path.exists():
                try:
                    cls.add_worktree(main_path, worktree_path)
                except RuntimeError as exc:
                    # H1: two workers racing for the same worktree — the loser finds
                    # the directory already created by the winner.  Reuse it rather
                    # than crashing; if it's a genuine git error, re-raise.
                    if worktree_path.exists():
                        logger.debug("worktree race: %s already exists — reusing", worktree_path)
                    else:
                        raise
            return cls(worktree_path)
        return cls(main_path)
