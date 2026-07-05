"""Git client scoped exclusively to the pgp_automation repo."""
from __future__ import annotations

import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from .config import get_pgp_automation_base_branch, get_pgp_automation_root

BASE_BRANCH = get_pgp_automation_base_branch()
BRANCH_SUFFIX = "-branch"
BATCH_BRANCH_PREFIX = "qacopilot"


def _root() -> Path:
    return get_pgp_automation_root()


def _run(*args: str, cwd: Path | None = None, check: bool = True) -> Tuple[str, str, int]:
    cwd = cwd or _root()
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout.strip(), result.stderr.strip(), result.returncode


def _repo_relative(path: Path) -> str:
    """Path relative to the pgp_automation repo root (for git CLI args)."""
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(_root().resolve()))
    except ValueError:
        return str(resolved)


def branch_name_for(jira_id: str, batch_id: Optional[str] = None) -> str:
    if batch_id:
        return f"{BATCH_BRANCH_PREFIX}/{jira_id}-{batch_id[:8]}"
    return f"{jira_id}{BRANCH_SUFFIX}"


def current_branch() -> str:
    out, _, _ = _run("rev-parse", "--abbrev-ref", "HEAD")
    return out


def branch_exists(branch: str) -> bool:
    out, _, _ = _run("branch", "--list", branch, check=False)
    return bool(out.strip())


def fetch() -> str:
    _run("fetch", "--all", "--prune")
    return "Fetched origin"


def checkout(branch: str) -> str:
    _run("checkout", branch)
    return f"Switched to {branch}"


def pull() -> str:
    branch = current_branch()
    _run("pull", "origin", branch)
    return f"Pulled latest for {branch}"


def create_branch(branch: str, from_branch: str = BASE_BRANCH) -> str:
    _run("checkout", "-b", branch, from_branch)
    return f"Created and switched to {branch} (from {from_branch})"


@contextmanager
def _repo_lock():
    """File lock serializing concurrent git operations on the shared pgp_automation clone."""
    lock_path = _root() / ".qacopilot.lock"
    try:
        import filelock
    except ImportError:
        # filelock not installed — safe for single-worker deployments, warn for multi-worker
        yield
        return
    try:
        with filelock.FileLock(str(lock_path), timeout=1200):  # 20 min — matches scaffold max.poll.interval.ms
            yield
    except filelock.Timeout:
        raise RuntimeError(
            f"pgp_automation repo lock timed out after 1200s — another scaffold operation is "
            f"still running. Retry when it completes, or delete the stale lock at {lock_path}."
        )


def _setup_branch_for_ticket_unlocked(jira_id: str, batch_id: Optional[str] = None) -> List[str]:
    """Core branch setup logic. Caller is responsible for holding _repo_lock()."""
    log: List[str] = []
    log.append(fetch())
    cb = current_branch()
    if cb != BASE_BRANCH:
        log.append(checkout(BASE_BRANCH))
    else:
        log.append(f"Already on {BASE_BRANCH}")
    log.append(pull())
    target = branch_name_for(jira_id, batch_id=batch_id)
    if branch_exists(target):
        log.append(checkout(target))
        log.append(f"Branch '{target}' already existed — checked out")
    else:
        log.append(create_branch(target, from_branch=BASE_BRANCH))
        log.append(f"New branch '{target}' created from {BASE_BRANCH}")
    return log


def setup_branch_for_ticket(jira_id: str, batch_id: Optional[str] = None) -> List[str]:
    with _repo_lock():
        return _setup_branch_for_ticket_unlocked(jira_id, batch_id=batch_id)


def status() -> str:
    out, _, _ = _run("status", "--short")
    return out or "(clean)"


def is_tracked(path: Path) -> bool:
    """True if path is in the git index for the current branch."""
    _, _, code = _run("ls-files", "--error-unmatch", _repo_relative(path), check=False)
    return code == 0


def path_has_uncommitted_changes(path: Path) -> bool:
    """True if git status shows modifications for this path (untracked, staged, or modified)."""
    out, _, _ = _run("status", "--porcelain", "--", _repo_relative(path), check=False)
    return bool(out.strip())


def path_needs_commit(path: Path) -> bool:
    """True if the path exists and is untracked or has local modifications."""
    resolved = Path(path).resolve()
    if not resolved.exists():
        return False
    return not is_tracked(resolved) or path_has_uncommitted_changes(resolved)


def filter_paths_needing_commit(paths: Iterable[Path]) -> List[Path]:
    """Return existing paths that still need to be staged and committed."""
    result: List[Path] = []
    seen: set[str] = set()
    for raw in paths:
        resolved = Path(raw).resolve()
        key = str(resolved)
        if key in seen:
            continue
        if path_needs_commit(resolved):
            seen.add(key)
            result.append(resolved)
    return result


def clean_untracked_scaffold_artifacts(
    java_paths: Iterable[Path],
    xml_path: Path,
) -> List[str]:
    """
    Remove untracked scaffold outputs left from a prior failed run.

    Untracked files survive ``git checkout`` and make ``generate()`` think all
    @Test methods already exist (methods_added=0), which skips write and PR.
    """
    log: List[str] = []
    seen: set[str] = set()
    for raw in list(java_paths) + [xml_path]:
        path = Path(raw).resolve()
        key = str(path)
        if key in seen or not path.exists():
            continue
        seen.add(key)
        if is_tracked(path):
            continue
        try:
            path.unlink()
            log.append(f"Removed untracked scaffold artifact: {path}")
        except OSError as e:
            log.append(f"Could not remove untracked {path}: {e}")
    return log


def collect_all_dirty_java_paths() -> List[Path]:
    """
    Return every .java file under src/ in the pgp_automation repo that git
    considers dirty (modified, staged, or untracked).

    This is used as a final sweep so that files written by the LLM outside the
    known java_files list (e.g. src/main/java/ helpers added during compile
    repair) are always included in the scaffold commit.
    """
    out, _, _ = _run("status", "--porcelain", "--", "src/", check=False)
    root = _root().resolve()
    paths: List[Path] = []
    for line in out.splitlines():
        # git status --porcelain format: "XY filename"
        # XY is a two-char status code followed by a space.
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        # Rename lines: "R  old -> new" — take the new name after " -> "
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        # Strip surrounding quotes that git adds for paths with spaces
        rel = rel.strip('"')
        if rel.endswith(".java"):
            paths.append(root / rel)
    return paths


def collect_scaffold_commit_paths(
    java_files: List,
    xml_path: Path,
) -> List[Path]:
    """
    Paths to include in the scaffold commit.

    Includes:
    1. Files written this run (methods_added > 0)
    2. Existing scaffold artifacts still uncommitted (untracked or modified)
    3. Any other dirty .java files anywhere under src/ — catches src/main/java/
       helpers that the LLM added during compile repair but are not in java_files.
    """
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
        if not is_tracked(gf.path) or path_has_uncommitted_changes(gf.path):
            _add(gf.path)

    if xml_path.exists():
        if not is_tracked(xml_path) or path_has_uncommitted_changes(xml_path):
            _add(xml_path)

    # ── Whole-repo dirty sweep ──────────────────────────────────────────────
    # Pick up any .java file the LLM wrote outside the known java_files list
    # (e.g. src/main/java/ method stubs added during compile repair).
    # filter_paths_needing_commit() below will re-confirm each one is actually dirty.
    for extra in collect_all_dirty_java_paths():
        _add(extra)

    return filter_paths_needing_commit(commit)


def get_remote_url(remote: str = "origin") -> str:
    """Return the URL of the given git remote."""
    out, _, _ = _run("remote", "get-url", remote)
    return out


def commit_scaffold_files(
    ticket_id: str,
    paths: List[Path],
    xml_path: Optional[Path] = None,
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
    _run("add", *files_to_add)
    _run("commit", "-m", f"tests: {ticket_id} automation scaffold [QACopilot]")
    out, _, _ = _run("rev-parse", "--short", "HEAD")
    return out


def push_branch(branch: Optional[str] = None) -> str:
    """Push branch to origin. Uses current branch if branch is None."""
    if branch is None:
        branch = current_branch()
    _run("push", "origin", branch, "--set-upstream")
    return f"Pushed {branch} → origin"
