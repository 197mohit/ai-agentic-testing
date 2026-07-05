---
name: Git Safety and Context Loading Protocol
description: Mandatory workflow to follow before any task in pg_automation — git check, context load, plan, then execute
type: feedback
---

Before doing ANY task in this repo, strictly follow this order:

## Step 1 — Git Safety Check (MANDATORY)
1. Run `git status`
2. If uncommitted changes exist → STOP, ask user: "There are uncommitted changes. Do you want to commit/stash/discard them before proceeding?" Do NOT proceed until confirmed.
3. If clean → run `git fetch`, check if local branch is behind/diverged. If yes → ask before pulling or rebasing.

## Step 2 — Context Loading (MANDATORY BEFORE PLANNING)
Read all of:
- All `.md` files in the repo
- `.claude/` directory
- `CLAUDE.md`, `README.md`, `ARCHITECTURE.md`, `MEMORY.md`
- Any project-specific docs

Summarize relevant context internally and use it while planning and coding. NEVER ignore these files.

## Step 3 — Planning Discipline
- Output a plan before writing any code
- Plan must align with existing architecture and conventions
- If unclear → ask, don't assume

## Step 4 — Execution Rules
- Do NOT overwrite existing logic blindly
- Prefer incremental changes over rewrites
- Highlight risks before structural changes

## Step 5 — Failure Handling
If repo state is unclear, docs are missing, or architecture conflicts → STOP and ask.

**Why:** User explicitly defined this as a strict mandatory protocol for all work in this workspace.

**How to apply:** Every single task — no exceptions, no skipping steps.
