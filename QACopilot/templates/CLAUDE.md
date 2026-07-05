# QACopilot — Claude / AI agent instructions

## Before generating tests, QA plans, or memory updates

Read in this order:

1. `QACopilot/PROJECT_CONTEXT.md`
2. `QACopilot/CLAUDE.md` (this file)
3. `~/.claude/**` (user-level commands/skills)
4. All `.md` under `QACopilot/` (`docs/`, `memory/`, root stubs)
5. Optional monorepo docs if configured (`PG_AUTOMATION_MONOREPO_ROOT` / inferred parent of `pgp_automation`)
6. Ticket / diff / branch context supplied for the task

## Repo policy

- **Service repos:** only under `git.checkout_root` from `configs/integrations.yaml` — default pattern `~/pgRepos` or team-standard absolute path.
- **Never** clone Paytm microservice repos inside `QACopilot/`.

## Safe editing

- QACopilot may **read** `pgp_automation` and other monorepo paths for context and optional scaffold flows.
- Do **not** edit Java or Maven files unless the user explicitly requests implementation/scaffold **with write**.
- Keep secrets in `.env`; never print tokens or passwords in logs.

## CLI

From `QACopilot/`:

```bash
python main.py --help
python main.py jira analyze PG-2157 --llm claude
python main.py repo clone merchant-status
python main.py repo sync merchant-status

# Single Jira — full pipeline
python main.py run PG-2157 --full --llm claude

# Multiple Jiras — batch pipeline (requires orchestrator + Kafka running)
python main.py batch PG-2157 PG-2201 PG-2215
python main.py batch PG-2157 PG-2201 --env qa8 --llm claude --name "Sprint-42"
python main.py batch PG-2157 PG-2201 PG-2215 --on-context-failure best_effort --max-repair-attempts 2
```

## LLM config

`configs/llm.yaml` — override provider per command with `--llm <claude|openai|gemini|ollama>` where supported.

---

## Java Test Code Conventions

These rules apply whenever QACopilot generates or reviews Java test code in `pgp_automation`.

## Code Style

- **Java:** PascalCase classes, camelCase methods, UPPER_SNAKE_CASE constants
- **Packages:** all lowercase (`com.paytm.framework.*`, `com.paytm.pgpautomation.*`)
- **Annotations:** Use Spring stereotypes consistently; prefer constructor injection in new code
- **Logging:** log4j2 with `private static final` loggers
- **Lombok:** Use `@Data`, `@Getter`, `@Setter` where already in use
- **No wildcard imports** in production code
- Match existing code style — read neighboring files before writing new code

## Key Patterns

- **Thread-local WebDriver** for parallel test execution (DriverManager)
- **Page Object Model** via BasePage/WebPage hierarchy
- **Strategy + Composite** for reporting (Report interface → MultiReport)
- **JSON template system** for API request bodies (BaseApi/BaseApiV2)
- **Data-driven testing** via DataReaderUtil (CSV, Excel, JSON, YAML providers)
- **Resource pool management** for test users (ResourceManager<User, Label>)

## Test Inheritance

```
BaseTest (autumn) → PGPBaseTest (pgp_automation) → Actual Test Classes
```

## Configuration

- **Framework-level:** `ExecutionConfig` reads JVM system properties
- **Project-level:** `LocalConfig` reads `localconfig.properties` (profile-specific via Maven resource filtering)
- System properties override file properties (enables Jenkins parameterization)

## Git & Collaboration

- No force push
- No direct push to master — use branches and PRs
- Branch naming: `feature/<desc>`, `bugs/<desc>`, `tests/<desc>`, `refactor/<desc>`
- Commit format: `<type>: <what changed>` (types: feature, bug, tests, refactor, docs, perf)
- One logical change per commit

## Security

- Never hardcode secrets or commit `.env` files
- No dynamic code execution from user input
- Use parameterized queries — no string concatenation for SQL
- Treat all untrusted input as hostile
