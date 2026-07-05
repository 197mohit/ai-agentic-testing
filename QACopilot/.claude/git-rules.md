# Git Rules

Global rules for all repositories. These MUST be followed on every commit.

---

## General Commit Rules

- MUST create a new commit rather than amending an existing one (unless explicitly instructed)
- MUST NOT force-push to `main` or `master`
- MUST NOT skip pre-commit hooks (`--no-verify`)
- MUST NOT commit secrets, `.env` files, or credentials
- MUST stage specific files by name — do NOT use `git add -A` or `git add .` blindly
- MUST follow the repository's commit message format (read recent `git log` before committing)
- MUST NOT push to remote unless explicitly asked

---

## Branch Rules

- MUST NOT push directly to `main` or `master`
- MUST use branches for all changes: `feature/<desc>`, `bugs/<desc>`, `tests/<desc>`, `refactor/<desc>`
- MUST confirm before any destructive operation: `reset --hard`, `checkout .`, `restore .`, `clean -f`, `branch -D`

---

## Documentation Sync Rules

Before any commit, MUST verify that `CLAUDE.md` reflects the current codebase.

### When CLAUDE.md MUST be updated before committing:

If the commit includes changes to any of the following:
- Controllers (new endpoints added, removed, or modified)
- Services (new service classes, modified logic, removed services)
- Dependencies (new libraries added to `pom.xml` / `build.gradle`, version changes)
- Configuration (new properties files, changed context paths, new Spring profiles)
- Module structure (new modules added or removed)
- External integrations (new clients, APIs, data stores)

Then:

1. MUST update `CLAUDE.md` to reflect those changes BEFORE creating the commit
2. MUST include the `CLAUDE.md` update in the same commit as the code change
3. If `CLAUDE.md` is outdated → MUST run the CLAUDE.md auto-sync process first

### How to trigger CLAUDE.md auto-sync:

Use the task prompt:
> "Keep CLAUDE.md in sync with the current codebase."

Claude will read the existing `CLAUDE.md`, compare it against the actual source files, and update only the changed sections.

### DO NOT:

- DO NOT commit code changes that affect the above areas without updating `CLAUDE.md`
- DO NOT rewrite `CLAUDE.md` entirely when only a section changed — update only what changed
- DO NOT leave `CLAUDE.md` stale across multiple commits

---

## Pull Request Rules

- MUST write a clear PR title (under 70 characters)
- MUST include a summary of what changed and why
- MUST include a test plan
- MUST NOT merge without review (unless working solo on a personal branch)
