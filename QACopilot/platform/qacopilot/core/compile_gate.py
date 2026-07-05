"""Compile gate: runs `mvn -q clean install -DskipTests` against the pgp_automation module.

This is the quality gate run after the scaffold writes Java files but before
any commit / push / PR. It exists because LLM-generated tests routinely
reference symbols that look plausible but do not actually exist on the
`pgp_automation` test classpath.

Note: `mvn clean install -DskipTests` is used (not `mvn test-compile`) because the
project uses gmavenplus-plugin (Groovy compiler) for test compilation. Running
`mvn test-compile` invokes javac directly and fails on Groovy-style constructs in
.java files. The full install lifecycle correctly routes through GMavenPlus.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from .automation_context import current_automation_service
from .config import get_automation_java_home, get_automation_repo_config
from .automation_java import compile_subprocess_env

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


def _resolve_root(pgp_root: Optional[Path], service: Optional[str] = None) -> Path:
    if pgp_root is not None:
        return pgp_root
    return get_automation_repo_config(service or current_automation_service()).root


def _resolve_compile_command(service: Optional[str] = None) -> List[str]:
    return list(get_automation_repo_config(service or current_automation_service()).compile_command)


def run_compile(
    pgp_root: Optional[Path] = None,
    service: Optional[str] = None,
    timeout_s: int = 300,
    offline: bool = False,
) -> CompileResult:
    """Run the configured compile command for the service's automation repo."""
    svc = service or current_automation_service()
    cwd = _resolve_root(pgp_root, svc)
    cmd = _resolve_compile_command(svc)
    if cmd and cmd[0] == "mvn":
        mvn = shutil.which("mvn")
        if mvn is None:
            return CompileResult(
                ok=False,
                returncode=-1,
                stdout="",
                stderr="",
                command=" ".join(cmd),
                cwd=cwd,
                error="`mvn` executable not found on PATH",
            )
        cmd = [mvn, *cmd[1:]]
    elif cmd and not shutil.which(cmd[0]):
        return CompileResult(
            ok=False,
            returncode=-1,
            stdout="",
            stderr="",
            command=" ".join(cmd),
            cwd=cwd,
            error=f"Compile executable not found on PATH: {cmd[0]}",
        )

    if offline and cmd:
        exe_name = Path(cmd[0]).name
        if exe_name == "mvn":
            cmd.insert(1, "-o")

    repo_cfg = get_automation_repo_config(svc)
    java_home = get_automation_java_home(svc)
    if java_home:
        logger.info(
            "[compile_gate] Using Java %s at %s for %s",
            repo_cfg.java_version,
            java_home,
            repo_cfg.key,
        )
    else:
        logger.warning(
            "[compile_gate] No dedicated JAVA_HOME for Java %s (%s) — using shell default",
            repo_cfg.java_version,
            repo_cfg.key,
        )
    env = compile_subprocess_env(java_home)

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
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
    """When true, compile gate aborts before ``mvn clean install -DskipTests``."""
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
