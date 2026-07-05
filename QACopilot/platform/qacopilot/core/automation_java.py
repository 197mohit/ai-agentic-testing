"""Resolve JDK for automation-repo Maven compile (scaffold compile gate)."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def resolve_java_home(
    java_version: int,
    explicit_home: Optional[str | Path] = None,
) -> Optional[Path]:
    """Return JAVA_HOME for *java_version*, or None to use the process default.

    Resolution order:
      1. explicit_home from automation_repos.yaml (repo or java_homes map)
      2. QACOPILOT_JAVA_HOME_{version} env var
      3. JAVA_HOME_{version} env var
      4. macOS: /usr/libexec/java_home -v {version}
    """
    candidates: list[str] = []

    if explicit_home:
        candidates.append(str(explicit_home).strip())

    for key in (f"QACOPILOT_JAVA_HOME_{java_version}", f"JAVA_HOME_{java_version}"):
        val = os.getenv(key, "").strip()
        if val:
            candidates.append(val)

    for raw in candidates:
        home = Path(raw).expanduser()
        if home.is_dir() and (home / "bin" / "java").exists():
            return home.resolve()
        if home.is_dir():
            return home.resolve()

    if shutil.which("/usr/libexec/java_home"):
        try:
            proc = subprocess.run(
                ["/usr/libexec/java_home", "-v", str(java_version)],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                home = Path(proc.stdout.strip())
                if home.is_dir():
                    return home.resolve()
        except (OSError, subprocess.TimeoutExpired):
            pass

    logger.warning(
        "Could not resolve JAVA_HOME for Java %s — compile gate will use the current shell JDK. "
        "Set java_home in automation_repos.yaml, java_homes.%s, or QACOPILOT_JAVA_HOME_%s.",
        java_version,
        java_version,
        java_version,
    )
    return None


def compile_subprocess_env(java_home: Optional[Path]) -> dict[str, str]:
    """Copy os.environ and pin JAVA_HOME + PATH for Maven subprocesses."""
    env = os.environ.copy()
    if java_home is None:
        return env
    env["JAVA_HOME"] = str(java_home)
    bin_dir = java_home / "bin"
    if bin_dir.is_dir():
        env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    return env
