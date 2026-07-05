---
description: Systematic code review of a file, directory, or diff — covers Java, Python, TypeScript and more
---

Do a thorough code review of: $ARGUMENTS

Follow this process from the code-review-excellence skill:

**Phase 1 — Context (quick)**
- Understand what the code is supposed to do
- Note the language and framework in use
- Check relevant CLAUDE.md rules that apply

**Phase 2 — High-level**
- Architecture and design fit
- Performance concerns (N+1, complexity, memory)
- Test coverage gaps

**Phase 3 — Line-by-line**
For each file or change, check:
- Logic correctness, edge cases, off-by-one, null checks, race conditions
- Security: input validation, injection risks, sensitive data exposure
- Performance: unnecessary work, memory leaks
- Maintainability: naming, single responsibility, dead code

**Phase 4 — Summary and verdict**
Use severity labels on every finding:
- 🔴 `[blocking]` — must fix before merge
- 🟡 `[important]` — should fix, discuss if you disagree
- 🟢 `[nit]` — nice to have, not blocking
- 💡 `[suggestion]` — alternative approach worth considering
- 🎉 `[praise]` — good work, call it out

For Java code, apply the Java-specific guide (Spring Boot 3, virtual threads, Stream/Optional best practices).
For Python code, apply the Python-specific guide (mutable defaults, exception handling, class attributes).

End with a clear verdict: Approve / Comment / Request Changes, and one sentence on the most important finding.
