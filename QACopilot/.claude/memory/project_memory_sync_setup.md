---
name: Memory sync hook setup
description: QACopilot/.claude/memory/ is the portable memory source; auto-synced from ~/.claude/projects/ via PostToolUse hook
type: project
originSessionId: 9d81a4ad-2c97-4dd1-a11a-5bea0fde10b7
---
QACopilot uses `QACopilot/.claude/memory/` as the **portable memory source** (travels with git, works for all team members).

**Sync mechanism (automatic):**
- `/Users/mohitkhare/pg_automation/.claude/settings.json` has a `PostToolUse` hook on the `Write` tool
- Hook runs `python3 /Users/mohitkhare/pg_automation/QACopilot/.claude/hooks/sync_memory.py` (absolute path)
- Script: any `.md` file written to `~/.claude/projects/.../memory/` is automatically copied to `QACopilot/.claude/memory/`

**context_loader.py behavior:**
- Prefers `QACopilot/.claude/` (CLAUDE_LOCAL) when it exists → always reads portable memory
- Falls back to `~/.claude/` only if `QACopilot/.claude/` doesn't exist

**Why:** `~/.claude/projects/` is machine-specific; `QACopilot/.claude/memory/` is git-committed and portable. Hook keeps both in sync automatically after each memory write.

**How to apply:** When writing memory files, always write to `~/.claude/projects/-Users-mohitkhare-pg-automation/memory/` as usual — hook handles the sync to `QACopilot/.claude/memory/`. Never manually edit `QACopilot/.claude/memory/` files directly.
