#!/usr/bin/env python3
"""
Memory sync hook — fires after every Write tool call.
If the written file is in Claude Code's auto-memory location (~/.claude/projects/.../memory/),
copies it to QACopilot/.claude/memory/ so the portable project memory stays in sync.
"""
import sys
import json
import shutil
from pathlib import Path


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, EOFError):
        sys.exit(0)

    file_path = data.get("tool_input", {}).get("file_path", "")
    if not file_path:
        sys.exit(0)

    src = Path(file_path)

    # Only act on .md files inside any ~/.claude/projects/.../memory/ path
    auto_memory_base = Path.home() / ".claude" / "projects"
    try:
        relative = src.relative_to(auto_memory_base)
    except ValueError:
        sys.exit(0)  # not in auto-memory — nothing to do

    # Must be exactly: <project-slug>/memory/<file>.md
    parts = relative.parts
    if len(parts) != 3 or parts[1] != "memory" or src.suffix != ".md":
        sys.exit(0)

    # Portable memory = this hook's parent's parent / memory
    # __file__ = QACopilot/.claude/hooks/sync_memory.py
    portable_memory = Path(__file__).parent.parent / "memory"
    if not portable_memory.exists():
        sys.exit(0)

    dst = portable_memory / src.name
    shutil.copy2(src, dst)


if __name__ == "__main__":
    main()
