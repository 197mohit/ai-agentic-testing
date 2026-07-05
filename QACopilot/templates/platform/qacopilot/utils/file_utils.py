"""Safe file read/write helpers."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..core.config import get_platform_root

OUTPUTS_DIR = get_platform_root() / "outputs"
MEMORY_DIR = get_platform_root() / "memory"


def safe_read(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="ignore")


def write_output(name: str, content: str, subdir: str = "") -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    target_dir = OUTPUTS_DIR / subdir if subdir else OUTPUTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"{name}_{ts}.md"
    out_path.write_text(content, encoding="utf-8")
    return out_path


def read_memory(service: str) -> str:
    return safe_read(MEMORY_DIR / f"{service}.md")


def write_memory(service: str, content: str) -> Path:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    path = MEMORY_DIR / f"{service}.md"
    path.write_text(content, encoding="utf-8")
    return path


def append_memory(service: str, section: str) -> Path:
    path = MEMORY_DIR / f"{service}.md"
    existing = safe_read(path)
    updated = existing + "\n\n" + section if existing else section
    path.write_text(updated, encoding="utf-8")
    return path
