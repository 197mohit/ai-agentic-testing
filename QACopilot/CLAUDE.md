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

`configs/llm.yaml` / `configs/llm-routing.yaml` — override provider per command with `--llm <claudecode|claude|openai|gemini|ollama|cursor_auto>` where supported (full list of recognized override names in `llm/router.py`; `claudecode` uses the Claude Code CLI session, no API key needed; `cursor_auto` is the default chain's first slot, requires `CURSOR_API_KEY`).

## CLI command reference

| Group | Purpose |
|-------|---------|
| `jira` | Analyze/fetch Jira tickets |
| `repo` | Clone/sync service repos |
| `qa` | Generate QA plans |
| `coverage` | Coverage gap analysis |
| `allure` | Parse Allure reports |
| `memory` | Manage service memory files |
| `scaffold` | Generate test scaffolds |
| `metrics` | Run/report metrics |
| `run` | Full single-ticket pipeline |
| `batch` | Multi-ticket batch pipeline |
| `serve` | Start orchestrator API server |
| `workers` | Manage Kafka workers |
| `deploy` | Deploy generated tests |
| `skill` | Service skill management |
| `knowledge` | Knowledge indexing and curation |
| `wrapper` | LLM wrapper utilities |

---

## Orchestrator REST API & Web UI

FastAPI orchestrator (`platform/qacopilot/orchestrator/app.py`) is the recommended entry point for production use.

- Start: `python main.py serve`
- Key route groups: `/workflow`, `/batch`, `/dlq`, `/retrieval/stats`, `/knowledge/candidates`, `/ui`
- Web UI at `/ui` — golden test review, knowledge curation, batch status

---

## Kafka architecture & direct-mode fallback

Two execution modes exist — **same CLI invocation, different real-world effects**:

- **Kafka up** → full 17-worker pipeline including deployment to staging
- **Kafka down** → direct-mode fallback: scaffold + memory only, **no deployment**

Use orchestrator (REST API) for production. Use CLI direct-mode for local dev only.
Reference: `new_doc/QACopilot_claude_contrext.md`, `docs/kafka-driven.md`

---

## Elasticsearch / RAG retrieval

5 ES indices: `framework`, `golden_tests`, `providers`, `cookbooks`, `java_api`

- Embedding model: `jinaai/jina-embeddings-v2-base-code` (768-dim, Java-code-specific)
  - Upgraded from `all-MiniLM-L6-v2` (384-dim) on 2026-06-24
  - Requires `transformers>=4.52,<5` — Jina breaks on v5
  - Override via `QACOPILOT_EMBEDDING_MODEL` env var
  - ~5-6s cold-start latency on first retrieval post-startup (warmup runs at boot)
- Reranker (`platform/qacopilot/retrieval/reranker.py`): composite confidence score (compile-success weighted), wired into 4 of 6 retrieval paths; exact-symbol and exclusionary paths skip it by design
- Reference: `docs/ES_Indexing_Rulebook.md`, `new_doc/Semantic_RAG_QACopilot_Integration_Plan.md`

---

## Knowledge Intelligence Layer (KIL)

7-phase knowledge system layered on top of ES retrieval:
P1 framework extraction → P2 test scoring → P3 human review UI → P4 behavioral extraction → P4b business YAMLs → P5 provider intelligence → P7 coverage ontology

```bash
python main.py knowledge index-framework
python main.py knowledge index-golden-tests
python main.py knowledge build-coverage
```

Reference: `docs/KIL_Phase1_to_Phase4.md`

---

## Multi-repo service support

28 services configured in `configs/services.yaml` (merchant-status, refund-service, insta, theia, upi-psp-processor, refunds, savedcards, promo, settlement, and more).

Each service maps to an automation repo; non-default repos declared in `configs/integrations.yaml`.

To onboard a new service: add entry to `configs/services.yaml` → create `skills/services/<key>/` → register custom automation repo in `configs/integrations.yaml` if needed.

---

## Compile gate & repair ladder

All generated tests **must compile** or the PR is blocked (anti-fake-green guarantee).

4-level repair ladder:
1. LLM repair attempt 1
2. LLM repair attempt 2
3. Deterministic import injection
4. Stub fallback → triggers PR block with explanation

`--max-repair-attempts` controls LLM repair count (default: 2).

---

## Memory system

Two separate systems — do not confuse:

- **Runtime memory** (`memory/<service>.md`): live artifact updated after each run; injected into future QA/scaffold prompts for that service
  - Ticket History: append-only, never LLM-modified (audit trail)
  - Patterns: LLM-rewritten after each run
- **Session memory** (`.claude/memory/*.md`): Claude Code session continuity only — not injected into QA prompts

---

## Skill learning post-scaffold loop

After scaffold completes, a 7-step deterministic (non-LLM) pipeline runs:
compile analysis → pattern extraction → overlay scoring → confidence gate → auto-promotion → memory write → forbidden-token update

Overlay files are re-injected into future prompts for the same service. Auto-promotion gates are opt-in; overlays accumulate confidence scores over multiple runs.

---

## Golden test review & audit trail

- Review UI: orchestrator `/ui` → Golden Test Review
- Every review decision logged to `knowledge/golden_tests/review_log.yaml` with `reviewer_id`, name/email, decision type, and timestamp
- Reviewer identity stored in browser localStorage (`reviewerName`, `reviewerEmail`)
- Source: `orchestrator/app.py` (`_append_review_log()`), `frontend/src/lib/reviewerIdentity.ts`

---

## Phase-specific LLM routing & CI mode

13 pipeline phases each have tier assignments in `configs/llm-routing.yaml`:
- `diff_summary` → haiku | `qa_plan_basic` → sonnet | `context_test_plan` → sonnet | `compile_repair` → haiku (pinned to cursor_first)

CI mode: set `QACOPILOT_EXECUTION_MODE=ci` to strip cursor_first slots and use only API providers.
Reference: `configs/llm-routing.yaml`, `new_doc/COPilot_cur_context.md`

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
