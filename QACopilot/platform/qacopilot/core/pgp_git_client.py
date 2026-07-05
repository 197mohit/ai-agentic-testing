"""Git client scoped to the automation repo resolved for the current service."""
from __future__ import annotations

import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from .automation_context import current_automation_service
from .config import AutomationRepoConfig, get_automation_repo_config

BATCH_BRANCH_PREFIX = "qacopilot"


def _cfg(service: Optional[str] = None) -> AutomationRepoConfig:
    return get_automation_repo_config(service or current_automation_service())


def _root(service: Optional[str] = None) -> Path:
    return _cfg(service).root


def _base_branch(service: Optional[str] = None) -> str:
    return _cfg(service).base_branch


def _git_src_dir(service: Optional[str] = None) -> str:
    return _cfg(service).git_src_dir


# Backward-compatible module attribute (default repo base branch at import time).
BASE_BRANCH = get_automation_repo_config(None).base_branch


def _run(*args: str, cwd: Path | None = None, service: Optional[str] = None, check: bool = True) -> Tuple[str, str, int]:
    cwd = cwd or _root(service)
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout.strip(), result.stderr.strip(), result.returncode


def _repo_relative(path: Path, service: Optional[str] = None) -> str:
    """Path relative to the automation repo root (for git CLI args)."""
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(_root(service).resolve()))
    except ValueError:
        return str(resolved)


def branch_name_for(jira_id: str, batch_id: Optional[str] = None, service: Optional[str] = None) -> str:
    if batch_id:
        return f"{BATCH_BRANCH_PREFIX}/{jira_id}-{batch_id[:8]}"
    suffix = _cfg(service).branch_suffix
    return f"{jira_id}{suffix}"


def current_branch(service: Optional[str] = None) -> str:
    out, _, _ = _run("rev-parse", "--abbrev-ref", "HEAD", service=service)
    return out


def branch_exists(branch: str, service: Optional[str] = None) -> bool:
    out, _, _ = _run("branch", "--list", branch, service=service, check=False)
    return bool(out.strip())


def fetch(service: Optional[str] = None) -> str:
    _run("fetch", "--all", "--prune", service=service)
    return "Fetched origin"


def checkout(branch: str, service: Optional[str] = None) -> str:
    _run("checkout", branch, service=service)
    return f"Switched to {branch}"


def pull(service: Optional[str] = None) -> str:
    branch = current_branch(service)
    _run("pull", "origin", branch, service=service)
    return f"Pulled latest for {branch}"


def create_branch(branch: str, from_branch: Optional[str] = None, service: Optional[str] = None) -> str:
    base = from_branch or _base_branch(service)
    _run("checkout", "-b", branch, base, service=service)
    return f"Created and switched to {branch} (from {base})"


@contextmanager
def _repo_lock(service: Optional[str] = None):
    """File lock serializing concurrent git operations on the shared automation clone."""
    lock_path = _root(service) / ".qacopilot.lock"
    try:
        import filelock
    except ImportError:
        yield
        return
    try:
        with filelock.FileLock(str(lock_path), timeout=1200):
            yield
    except filelock.Timeout:
        raise RuntimeError(
            f"automation repo lock timed out after 1200s — another scaffold operation is "
            f"still running. Retry when it completes, or delete the stale lock at {lock_path}."
        )


def _setup_branch_for_ticket_unlocked(
    jira_id: str,
    batch_id: Optional[str] = None,
    service: Optional[str] = None,
) -> List[str]:
    """Core branch setup logic. Caller is responsible for holding _repo_lock()."""
    log: List[str] = []
    base = _base_branch(service)
    log.append(fetch(service))
    cb = current_branch(service)
    if cb != base:
        log.append(checkout(base, service))
    else:
        log.append(f"Already on {base}")
    log.append(pull(service))
    target = branch_name_for(jira_id, batch_id=batch_id, service=service)
    if branch_exists(target, service):
        log.append(checkout(target, service))
        log.append(f"Branch '{target}' already existed — checked out")
    else:
        log.append(create_branch(target, from_branch=base, service=service))
        log.append(f"New branch '{target}' created from {base}")
    return log


def setup_branch_for_ticket(
    jira_id: str,
    batch_id: Optional[str] = None,
    service: Optional[str] = None,
) -> List[str]:
    with _repo_lock(service):
        return _setup_branch_for_ticket_unlocked(jira_id, batch_id=batch_id, service=service)


def status(service: Optional[str] = None) -> str:
    out, _, _ = _run("status", "--short", service=service)
    return out or "(clean)"


def is_tracked(path: Path, service: Optional[str] = None) -> bool:
    """True if path is in the git index for the current branch."""
    _, _, code = _run(
        "ls-files", "--error-unmatch", _repo_relative(path, service),
        service=service, check=False,
    )
    return code == 0


def path_has_uncommitted_changes(path: Path, service: Optional[str] = None) -> bool:
    """True if git status shows modifications for this path."""
    out, _, _ = _run(
        "status", "--porcelain", "--", _repo_relative(path, service),
        service=service, check=False,
    )
    return bool(out.strip())


def path_needs_commit(path: Path, service: Optional[str] = None) -> bool:
    """True if the path exists and is untracked or has local modifications."""
    resolved = Path(path).resolve()
    if not resolved.exists():
        return False
    return not is_tracked(resolved, service) or path_has_uncommitted_changes(resolved, service)


def filter_paths_needing_commit(paths: Iterable[Path], service: Optional[str] = None) -> List[Path]:
    """Return existing paths that still need to be staged and committed."""
    result: List[Path] = []
    seen: set[str] = set()
    for raw in paths:
        resolved = Path(raw).resolve()
        key = str(resolved)
        if key in seen:
            continue
        if path_needs_commit(resolved, service):
            seen.add(key)
            result.append(resolved)
    return result


def clean_untracked_scaffold_artifacts(
    java_paths: Iterable[Path],
    xml_path: Path,
    service: Optional[str] = None,
) -> List[str]:
    """
    Remove untracked scaffold outputs left from a prior failed run.
    """
    log: List[str] = []
    seen: set[str] = set()
    for raw in list(java_paths) + [xml_path]:
        path = Path(raw).resolve()
        key = str(path)
        if key in seen or not path.exists():
            continue
        seen.add(key)
        if is_tracked(path, service):
            continue
        try:
            path.unlink()
            log.append(f"Removed untracked scaffold artifact: {path}")
        except OSError as e:
            log.append(f"Could not remove untracked {path}: {e}")
    return log


def collect_all_dirty_java_paths(service: Optional[str] = None) -> List[Path]:
    """Return every .java file under git_src_dir that git considers dirty."""
    src = _git_src_dir(service)
    out, _, _ = _run("status", "--porcelain", "--", f"{src}/", service=service, check=False)
    root = _root(service).resolve()
    paths: List[Path] = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        rel = rel.strip('"')
        if rel.endswith(".java"):
            paths.append(root / rel)
    return paths


def collect_scaffold_commit_paths(
    java_files: List,
    xml_path: Path,
    service: Optional[str] = None,
) -> List[Path]:
    """Paths to include in the scaffold commit."""
    commit: List[Path] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        resolved = path.resolve()
        key = str(resolved)
        if key in seen or not resolved.exists():
            return
        seen.add(key)
        commit.append(resolved)

    for gf in java_files:
        if gf.methods_added > 0 and gf.path.exists():
            _add(gf.path)

    for gf in java_files:
        if not gf.path.exists():
            continue
        if gf.path.resolve() in {p.resolve() for p in commit}:
            continue
        if not is_tracked(gf.path, service) or path_has_uncommitted_changes(gf.path, service):
            _add(gf.path)

    if xml_path.exists():
        if not is_tracked(xml_path, service) or path_has_uncommitted_changes(xml_path, service):
            _add(xml_path)

    for extra in collect_all_dirty_java_paths(service):
        _add(extra)

    return filter_paths_needing_commit(commit, service)


def get_remote_url(remote: str = "origin", service: Optional[str] = None) -> str:
    """Return the URL of the given git remote."""
    out, _, _ = _run("remote", "get-url", remote, service=service)
    return out


def commit_scaffold_files(
    ticket_id: str,
    paths: List[Path],
    xml_path: Optional[Path] = None,
    service: Optional[str] = None,
) -> str:
    """Stage scaffold-generated files and create a commit. Returns short commit hash."""
    files_to_add: List[str] = []
    seen: set[str] = set()
    candidates = list(paths)
    if xml_path is not None:
        candidates.append(xml_path)
    for p in candidates:
        path = Path(p)
        if not path.exists():
            continue
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        files_to_add.append(key)
    if not files_to_add:
        raise RuntimeError("No generated files found to commit.")
    _run("add", *files_to_add, service=service)
    _run("commit", "-m", f"PR for {ticket_id} - Automation cases [Codion]", service=service)
    out, _, _ = _run("rev-parse", "--short", "HEAD", service=service)
    return out


def push_branch(branch: Optional[str] = None, service: Optional[str] = None) -> str:
    """Push branch to origin. Uses current branch if branch is None."""
    if branch is None:
        branch = current_branch(service)
    _run("push", "origin", branch, "--set-upstream", "--force-with-lease", service=service)
    return f"Pushed {branch} → origin"
