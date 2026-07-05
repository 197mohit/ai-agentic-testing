# Skill: context-synthesis

Synthesize all loaded context sources into a coherent understanding before generation.

## Context loading order (MANDATORY)
1. `QACopilot/PROJECT_CONTEXT.md` — full framework context
2. `QACopilot/CLAUDE.md` — governance rules
3. `QACopilot/configs/pgp-automation.mdc` — Java pattern rules (bundled)
4. `QACopilot/Allure.md` — reporting context (if present)
5. `QACopilot/CARDCheck.md` — card-specific context (if present)
6. `QACopilot/resolution.md` — known issue resolutions (if present)
7. `~/.claude/**` — user-level memory and preferences
8. `QACopilot/memory/<service>.md` — service memory
9. `QACopilot/docs/*.md` — additional docs
10. Diff / ticket context (provided at runtime)

## Synthesis output
After loading, produce an internal understanding of:
- What the service does
- What the change impacts
- What test infrastructure exists
- What patterns to follow
- What risks exist

## Anti-patterns to avoid
- Using only ticket description without reading context
- Generating tests that conflict with existing infrastructure
- Ignoring the BaseTest → PGPBaseTest inheritance chain
- Suggesting Spring Boot test patterns (wrong — this is RestAssured/TestNG)
- Suggesting JUnit patterns (wrong — use TestNG)

## Use this skill
Before: testcase-generation, summarize-diff, risk-analysis, service-memory updates
