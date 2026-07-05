"""Compile gate: runs `mvn -q test-compile` against the pgp_automation module.

This is the quality gate run after the scaffold writes Java files but before
any commit / push / PR. It exists because LLM-generated tests routinely
reference symbols that look plausible but do not actually exist on the
`pgp_automation` test classpath.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from .config import get_pgp_automation_root

logger = logging.getLogger(__name__)


@dataclass
class CompileResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    command: str
    cwd: Path
    error: Optional[str] = None

    def tail(self, max_lines: int = 80) -> str:
        """Concatenate the last ``max_lines`` lines of stderr+stdout for prompts."""
        text = (self.stderr or "") + ("\n" + self.stdout if self.stdout else "")
        lines = [ln for ln in text.splitlines() if ln.strip()]
        return "\n".join(lines[-max_lines:])


def _resolve_root(pgp_root: Optional[Path]) -> Path:
    if pgp_root is not None:
        return pgp_root
    return get_pgp_automation_root()


def run_compile(
    pgp_root: Optional[Path] = None,
    timeout_s: int = 240,
    offline: bool = False,
) -> CompileResult:
    """Run ``mvn -q test-compile`` in the pgp_automation module.

    Returns a :class:`CompileResult` describing the outcome. The function does
    not raise on compile failures — callers inspect ``result.ok``.

    Parameters
    ----------
    pgp_root:
        Override for the module root. Defaults to :func:`get_pgp_automation_root`.
    timeout_s:
        Hard timeout for the Maven invocation; on timeout the result has
        ``ok=False`` and ``error`` populated.
    offline:
        If True, passes ``-o`` to Maven for faster reruns when the local
        repository is already populated.
    """
    cwd = _resolve_root(pgp_root)
    mvn = shutil.which("mvn")
    if mvn is None:
        return CompileResult(
            ok=False,
            returncode=-1,
            stdout="",
            stderr="",
            command="mvn -q test-compile",
            cwd=cwd,
            error="`mvn` executable not found on PATH",
        )

    cmd = [mvn, "-q", "test-compile"]
    if offline:
        cmd.insert(1, "-o")

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as e:
        return CompileResult(
            ok=False,
            returncode=-2,
            stdout=e.stdout or "",
            stderr=e.stderr or "",
            command=" ".join(cmd),
            cwd=cwd,
            error=f"Maven timed out after {timeout_s}s",
        )
    except Exception as e:  # pragma: no cover - defensive
        return CompileResult(
            ok=False,
            returncode=-3,
            stdout="",
            stderr="",
            command=" ".join(cmd),
            cwd=cwd,
            error=f"Maven invocation failed: {e}",
        )

    return CompileResult(
        ok=proc.returncode == 0,
        returncode=proc.returncode,
        stdout=proc.stdout or "",
        stderr=proc.stderr or "",
        command=" ".join(cmd),
        cwd=cwd,
    )


def find_dirty_main_java(exclude_paths: Optional[Sequence[Path]] = None) -> List[Path]:
    """Dirty ``src/main/java`` files not in the scaffold's known test file set.

    Catches LLM-written production helpers that would be swept into the PR commit.
    """
    from .pgp_git_client import collect_all_dirty_java_paths

    exclude = {p.resolve() for p in (exclude_paths or []) if p}
    dirty_main: List[Path] = []
    for path in collect_all_dirty_java_paths():
        resolved = path.resolve()
        if resolved in exclude:
            continue
        rel = resolved.as_posix()
        if "/src/main/java/" in rel:
            dirty_main.append(resolved)
    return dirty_main


def should_block_dirty_main() -> bool:
    """When true, compile gate aborts before ``mvn test-compile``."""
    return os.environ.get("QACOPILOT_COMPILE_GATE_BLOCK_MAIN_DIRTY", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def check_dirty_main_before_compile(
    exclude_paths: Optional[Sequence[Path]] = None,
) -> Optional[str]:
    """Return a human-readable warning when unexpected main sources are dirty."""
    dirty = find_dirty_main_java(exclude_paths)
    if not dirty:
        return None
    rels = [str(p.name) for p in dirty[:8]]
    suffix = f" (+{len(dirty) - 8} more)" if len(dirty) > 8 else ""
    msg = (
        "Dirty src/main/java outside scaffold test files: "
        + ", ".join(rels)
        + suffix
        + " — review before commit or set QACOPILOT_COMPILE_GATE_BLOCK_MAIN_DIRTY=1 to block compile."
    )
    if should_block_dirty_main():
        logger.error("[compile_gate] %s", msg)
    else:
        logger.warning("[compile_gate] %s", msg)
    return msg
