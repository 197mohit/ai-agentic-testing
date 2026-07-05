"""
config_repo_client.py — Git ops + file updates for config property repos.

Handles:
  - checkout base branch + pull latest
  - create new branch
  - update .properties files (key=value insert/replace)
  - update .yaml files (deep key merge)
  - commit + push
  - raise Bitbucket PR via API
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Dict, Optional

import yaml

logger = logging.getLogger(__name__)

# ── Config repo registry ───────────────────────────────────────────────────────

_CONFIG_REPOS_CACHE: Optional[dict] = None


def _load_config_repos() -> dict:
    global _CONFIG_REPOS_CACHE
    if _CONFIG_REPOS_CACHE is None:
        from .config import CONFIGS_DIR
        path = CONFIGS_DIR / "config_repos.yaml"
        _CONFIG_REPOS_CACHE = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return _CONFIG_REPOS_CACHE


def get_repo_config(repo_type: str) -> dict:
    """Return config_repos.yaml entry for repo_type (middleware/resources/config_server)."""
    cfg = _load_config_repos().get("config_repos", {})
    entry = cfg.get(repo_type)
    if not entry:
        raise ValueError(f"Unknown repo_type '{repo_type}' — check configs/config_repos.yaml")
    return entry


# ── Git helpers ────────────────────────────────────────────────────────────────

def _run_git(args: list, cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["git"] + args
    logger.debug("git %s  (cwd=%s)", " ".join(args), cwd)
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=check,
    )


def checkout_base_and_pull(repo_path: Path, base_branch: str) -> None:
    """Checkout base branch and pull latest."""
    _run_git(["fetch", "origin"], repo_path)
    _run_git(["checkout", base_branch], repo_path)
    _run_git(["pull", "origin", base_branch], repo_path)
    logger.info("Checked out and pulled %s on %s", base_branch, repo_path)


def create_branch(repo_path: Path, branch_name: str) -> None:
    """Create and checkout a new branch."""
    _run_git(["checkout", "-b", branch_name], repo_path)
    logger.info("Created branch %s on %s", branch_name, repo_path)


def commit_and_push(repo_path: Path, branch_name: str, commit_message: str) -> None:
    """Stage all changes, commit, and push."""
    _run_git(["add", "-A"], repo_path)
    # Check if anything to commit
    status = _run_git(["status", "--porcelain"], repo_path, check=False)
    if not status.stdout.strip():
        logger.info("No changes to commit in %s", repo_path)
        return
    _run_git(["commit", "-m", commit_message], repo_path)
    _run_git(["push", "origin", branch_name], repo_path)
    logger.info("Committed and pushed branch %s on %s", branch_name, repo_path)


# ── File update helpers ────────────────────────────────────────────────────────

def update_properties_file(file_path: Path, changes: Dict[str, str]) -> None:
    """
    Update a .properties file with key=value changes.
    - If key exists: replace the value in-place.
    - If key missing: append at end.
    """
    file_path.parent.mkdir(parents=True, exist_ok=True)

    if file_path.exists():
        lines = file_path.read_text(encoding="utf-8").splitlines(keepends=True)
    else:
        logger.warning("Properties file not found, creating: %s", file_path)
        lines = []

    remaining = dict(changes)  # keys not yet applied

    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in remaining:
            new_lines.append(f"{key}={remaining.pop(key)}\n")
        else:
            new_lines.append(line)

    # Append keys that weren't found
    if remaining:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines.append("\n")
        for k, v in remaining.items():
            new_lines.append(f"{k}={v}\n")

    file_path.write_text("".join(new_lines), encoding="utf-8")
    logger.info("Updated properties file: %s (%d changes)", file_path, len(changes))


def update_yaml_file(file_path: Path, changes: Dict[str, str]) -> None:
    """
    Update a .yaml/.yml file with key: value changes.
    For simple top-level keys: update in-place (preserving comments).
    For keys not found at top-level: append as new entries.
    """
    file_path.parent.mkdir(parents=True, exist_ok=True)

    if file_path.exists():
        lines = file_path.read_text(encoding="utf-8").splitlines(keepends=True)
    else:
        logger.warning("YAML file not found, creating: %s", file_path)
        lines = []

    remaining = dict(changes)
    new_lines = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#") or ":" not in stripped:
            new_lines.append(line)
            continue
        key = stripped.split(":", 1)[0].strip()
        if key in remaining:
            # Preserve leading whitespace/indentation
            indent = re.match(r"^(\s*)", line).group(1)
            new_lines.append(f"{indent}{key}: {remaining.pop(key)}\n")
        else:
            new_lines.append(line)

    if remaining:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines.append("\n")
        for k, v in remaining.items():
            new_lines.append(f"{k}: {v}\n")

    file_path.write_text("".join(new_lines), encoding="utf-8")
    logger.info("Updated YAML file: %s (%d changes)", file_path, len(changes))


# ── PR creation ────────────────────────────────────────────────────────────────

def raise_pr(
    remote_url: str,
    branch: str,
    base_branch: str,
    title: str,
    description: str,
) -> str:
    """
    Raise a Bitbucket Cloud PR and return the PR URL.
    Uses BITBUCKET_USERNAME + BITBUCKET_APP_PASSWORD from env.
    """
    import requests

    username = os.getenv("BITBUCKET_USERNAME", "").strip()
    app_password = os.getenv("BITBUCKET_APP_PASSWORD", "").strip()
    if not username or not app_password:
        raise ValueError(
            "BITBUCKET_USERNAME and BITBUCKET_APP_PASSWORD must be set to raise config PRs."
        )

    # Parse workspace + repo from remote URL
    # Supports: git@bitbucket.org:workspace/repo.git
    #           https://bitbucket.org/workspace/repo.git
    m = re.search(r"bitbucket\.org[:/]([^/]+)/([^/.]+)", remote_url)
    if not m:
        raise ValueError(f"Cannot parse Bitbucket remote URL: {remote_url}")

    workspace, repo = m.group(1), m.group(2)
    api_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}/pullrequests"

    payload = {
        "title": title,
        "description": description,
        "source": {"branch": {"name": branch}},
        "destination": {"branch": {"name": base_branch}},
        "close_source_branch": True,
    }

    resp = requests.post(
        api_url,
        json=payload,
        auth=(username, app_password),
        timeout=30,
    )

    if resp.status_code not in (200, 201):
        raise RuntimeError(
            f"Bitbucket PR creation failed ({resp.status_code}): {resp.text[:300]}"
        )

    pr_url = resp.json().get("links", {}).get("html", {}).get("href", "")
    logger.info("Config PR raised: %s", pr_url)
    return pr_url
