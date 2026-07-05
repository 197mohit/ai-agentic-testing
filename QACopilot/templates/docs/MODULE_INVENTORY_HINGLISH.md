# QACopilot — module inventory (Hinglish + machine JSON)

> **JSON (machine-readable):** [`qacopilot_module_inventory.json`](qacopilot_module_inventory.json) — `meta` + `modules[]` with `module`, `file`, `docstring_one_liner_en`, `description_hinglish`.
> **Regenerate:** `python platform/scripts/generate_module_inventory.py` (QACopilot root se).

## Kyun useful hai

- **Onboarding:** naye developer ko pure `platform/qacopilot` ka map ek jagah.
- **Automation:** CI / docs bot JSON read karke coverage ya drift check kar sakta hai.
- **Hinglish column:** Roman Hindi + English mix — standup / team doc ke liye fast recall.

## Phase 13 + G modules (2026-05-15 — manually added, regenerate JSON when convenient)

| Module | File | English | Hinglish |
|--------|------|---------|---------|
| `qacopilot.core.pr_reader` | `core/pr_reader.py` | Fetch and parse PR data from Bitbucket Cloud/Server and GitHub. | PR URL parse karta hai (Server/Cloud/GitHub); `PRData`, `ReviewComment`, `PRCoordinates` — semaphore se rate limited. |
| `qacopilot.core.pr_sufficiency` | `core/pr_sufficiency.py` | Rule-based PR confidence scorer — drives PR-First source decision in DiffWorker. | 0–1 score baatata hai: `pr_analysis` / `hybrid` / `git_diff` — thresholds `integrations.yaml` se. |
| `qacopilot.core.change_context` | `core/change_context.py` | Unified change-understanding model — wraps PR and git diff data into one object. | PR + git diff ka unified model — `from_pr()`, `from_git()`, `from_hybrid()`, `jira_only()` factories. |
| `qacopilot.utils.metrics_writer` | `utils/metrics_writer.py` | Append-only CSV writer for PR-First diff decision tracking. | `outputs/metrics.csv` mein row append — source, confidence, jira_id, service track karo threshold tuning ke liye. |

## Phase 5 modules (2026-05-06 — manually added, regenerate JSON when convenient)

| Module | File | English | Hinglish |
|--------|------|---------|---------|
| `qacopilot.integrations.jenkinsmcp.client` | `integrations/jenkinsmcp/client.py` | Thin adapter over JenkinMCP PipelineManager for deploy + test orchestration. | JenkinMCP ka bridge — credentials uski `.env` se; `deploy_and_test()` non-blocking pipeline start. |
| `qacopilot.parsers.deployment_parser` | `parsers/deployment_parser.py` | Pure-regex NLP parser for deployment payloads — no LLM required. | NLP se deployment fields nikalta hai — env, service, branch, XML; LLM nahi, sirf regex. |
| `qacopilot.agents.jenkins_agent` | `agents/jenkins_agent.py` | Orchestrates deploy + suite run via JenkinsMCPClient; polls until terminal status. | Deploy + suite polling agent — 30s pe status check, terminal pe event publish. |
| `qacopilot.workers.jenkins_worker` | `workers/jenkins_worker.py` | JenkinsWorker (scaffold.done consumer) + ManualDeploymentWorker (deployment.requested). | Do workers: auto (scaffold ke baad) aur manual (CLI/UI trigger). |
| `qacopilot.commands.deploy` | `commands/deploy.py` | CLI command: deploy run \| deploy status | `python main.py deploy PG-2157` — manual trigger ya status check. |

## Snapshot (2026-05-03T20:12:15.249385+00:00)

| Module | File | English (1st line of docstring) | Hinglish (short) |
|--------|------|-----------------------------------|------------------|
| `qacopilot.__init__` | `qacopilot/__init__.py` | QACopilot — QA engineering automation platform (CLI + agents). | Package root — QACopilot Python product ka namespace; version/docs yahi anchor. |
| `qacopilot.agents.__init__` | `qacopilot/agents/__init__.py` | LLM-backed agents. | Agent `__init__` — business logic + LLM calls; English: LLM-backed agents. |
| `qacopilot.agents.allure_agent` | `qacopilot/agents/allure_agent.py` | Delegates to AllureAIAnalyzer and wraps output. | AllureAIAnalyzer delegate — reports path se read/summarize. |
| `qacopilot.agents.context_agent` | `qacopilot/agents/context_agent.py` | Loads and synthesizes all project context files. | Project context files load/synthesize — LLM prompt stuffing helper. |
| `qacopilot.agents.context_test_agent` | `qacopilot/agents/context_test_agent.py` | context-test-agent: Activates after Jira issue identified, repo checked out, | Deep QA analysis (7-section style) — diff + ticket se test suggestions. |
| `qacopilot.agents.coverage_agent` | `qacopilot/agents/coverage_agent.py` | Analyzes test coverage gaps for a service. | Coverage gaps analysis — service/module level LLM-assisted report. |
| `qacopilot.agents.jira_agent` | `qacopilot/agents/jira_agent.py` | Fetches and enriches Jira ticket data. | Jira ticket fetch + enrich — branch/PR/dev-status hints yahan se downstream ko jaate hain. |
| `qacopilot.agents.memory_agent` | `qacopilot/agents/memory_agent.py` | Reads and writes service memory markdown files. | `memory/<service>.md` read/write — har run ke baad service context update. |
| `qacopilot.agents.pr_agent` | `qacopilot/agents/pr_agent.py` | Generates PR diffs and LLM-powered diff summaries. | Service repo par diff + LLM summary — QA / context-test ke prompts ka input. |
| `qacopilot.agents.qa_agent` | `qacopilot/agents/qa_agent.py` | Generates QA scope and test case suggestions from a Jira ticket. | Short QA plan markdown — ticket + diff summary se test ideas. |
| `qacopilot.agents.repo_agent` | `qacopilot/agents/repo_agent.py` | Manages git repos under the configured checkout root (e.g. pgRepos). | Git clone/checkout/pull — `services.yaml` + `~/pgRepos` layout; service repo sync yahi. |
| `qacopilot.agents.scaffold_agent` | `qacopilot/agents/scaffold_agent.py` | Scaffold agent — orchestrates 6 steps: | Java + TestNG scaffold — `pgp_automation` mein files likhne ka orchestration. |
| `qacopilot.agents.test_impl_agent` | `qacopilot/agents/test_impl_agent.py` | test-impl-agent: Takes parsed TestCase objects and generates complete Java method bodies | Stub ke baad full Java body LLM se generate karne wala agent. |
| `qacopilot.cli` | `qacopilot/cli.py` | QACopilot — CLI entry (Typer). | Typer ka root — `python main.py` se yahi `jira`/`repo`/`run` sab register hote hain. |
| `qacopilot.commands.__init__` | `qacopilot/commands/__init__.py` | Typer CLI command groups. | CLI command module `__init__` — Typer se user invoke karta hai; English: Typer CLI command groups. |
| `qacopilot.commands.allure_cmd` | `qacopilot/commands/allure_cmd.py` | CLI command: allure latest \| allure analyze \| allure suites | CLI command module `allure_cmd` — Typer se user invoke karta hai; English: CLI command: allure latest \| allure analyze \| allure suites |
| `qacopilot.commands.coverage` | `qacopilot/commands/coverage.py` | CLI command: coverage <service> [--llm] | CLI command module `coverage` — Typer se user invoke karta hai; English: CLI command: coverage <service> [--llm] |
| `qacopilot.commands.diff` | `qacopilot/commands/diff.py` | CLI command: diff <ticket> [--service] [--base] [--llm] | CLI command module `diff` — Typer se user invoke karta hai; English: CLI command: diff <ticket> [--service] [--base] [--llm] |
| `qacopilot.commands.jira` | `qacopilot/commands/jira.py` | CLI commands: jira scan \| jira ready-for-qa \| jira analyze <ticket> | CLI command module `jira` — Typer se user invoke karta hai; English: CLI commands: jira scan \| jira ready-for-qa \| jira analyze <ticket> |
| `qacopilot.commands.memory` | `qacopilot/commands/memory.py` | CLI commands: memory update <service> \| memory show <service> | CLI command module `memory` — Typer se user invoke karta hai; English: CLI commands: memory update <service> \| memory show <service> |
| `qacopilot.commands.metrics_cmd` | `qacopilot/commands/metrics_cmd.py` | CLI: qacopilot metrics — inspect scaffold dogfood metrics. | CLI command module `metrics_cmd` — Typer se user invoke karta hai; English: CLI: qacopilot metrics — inspect scaffold dogfood metrics. |
| `qacopilot.commands.qa` | `qacopilot/commands/qa.py` | CLI command: qa plan <ticket> [--llm] [--service] | CLI command module `qa` — Typer se user invoke karta hai; English: CLI command: qa plan <ticket> [--llm] [--service] |
| `qacopilot.commands.repo` | `qacopilot/commands/repo.py` | CLI commands: repo checkout \| clone \| pull \| sync | CLI command module `repo` — Typer se user invoke karta hai; English: CLI commands: repo checkout \| clone \| pull \| sync |
| `qacopilot.commands.run` | `qacopilot/commands/run.py` | CLI command: run <ticket> — full pipeline with run_id correlation. | Full pipeline trigger — pehle orchestrator try, warna direct agents thread mein. |
| `qacopilot.commands.scaffold` | `qacopilot/commands/scaffold.py` | CLI command: scaffold — generate Java tests + TestNG XML from context-test-agent output. | CLI command module `scaffold` — Typer se user invoke karta hai; English: CLI command: scaffold — generate Java tests + TestNG XML from context-test-agent output. |
| `qacopilot.commands.serve` | `qacopilot/commands/serve.py` | CLI command: serve — start the QACopilot orchestrator (FastAPI + SQLite). | FastAPI + SQLite server start — `/workflow` aur `/ui` yahi se. |
| `qacopilot.commands.workers_cmd` | `qacopilot/commands/workers_cmd.py` | CLI command: workers — start and manage Kafka workers. | CLI command module `workers_cmd` — Typer se user invoke karta hai; English: CLI command: workers — start and manage Kafka workers. |
| `qacopilot.core.__init__` | `qacopilot/core/__init__.py` | Config, Jira, Git, context loading. | Core library `__init__` — shared plumbing (API/git/config); English: Config, Jira, Git, context loading. |
| `qacopilot.core.bitbucket_client` | `qacopilot/core/bitbucket_client.py` | Bitbucket PR client — supports Bitbucket Cloud and Bitbucket Server. | Core library `bitbucket_client` — shared plumbing (API/git/config); English: Bitbucket PR client — supports Bitbucket Cloud and Bitbucket Server. |
| `qacopilot.core.compile_gate` | `qacopilot/core/compile_gate.py` | Compile gate: runs `mvn -q test-compile` against the pgp_automation module. | Core library `compile_gate` — shared plumbing (API/git/config); English: Compile gate: runs `mvn -q test-compile` against the pgp_automation module. |
| `qacopilot.core.config` | `qacopilot/core/config.py` | Loads all YAML configs and exposes typed accessors for QACopilot. | YAML + `.env` load — paths jaise `pgRepos`, `pgp_automation` yahi resolve. |
| `qacopilot.core.context_loader` | `qacopilot/core/context_loader.py` | Scans and loads all .md context files required before any AI generation. | Saari markdown / .mdc context jodta hai — LLM se pehle mandatory read. |
| `qacopilot.core.git_client` | `qacopilot/core/git_client.py` | Git operations wrapper using subprocess. | Core library `git_client` — shared plumbing (API/git/config); English: Git operations wrapper using subprocess. |
| `qacopilot.core.java_generator` | `qacopilot/core/java_generator.py` | Generate Java TestNG source from parsed TestCase objects. | Parsed test cases se Java source string banata hai. |
| `qacopilot.core.jira_client` | `qacopilot/core/jira_client.py` | Jira REST API v3 client. | Core library `jira_client` — shared plumbing (API/git/config); English: Jira REST API v3 client. |
| `qacopilot.core.kafka_config` | `qacopilot/core/kafka_config.py` | Kafka configuration reader — reads configs/kafka.yaml. | Core library `kafka_config` — shared plumbing (API/git/config); English: Kafka configuration reader — reads configs/kafka.yaml. |
| `qacopilot.core.metrics` | `qacopilot/core/metrics.py` | Lightweight metrics logger for scaffold runs. | Core library `metrics` — shared plumbing (API/git/config); English: Lightweight metrics logger for scaffold runs. |
| `qacopilot.core.pgp_git_client` | `qacopilot/core/pgp_git_client.py` | Git client scoped exclusively to the pgp_automation repo. | Sirf `pgp_automation` repo par git ops — scaffold branch/commit flow. |
| `qacopilot.core.run_state` | `qacopilot/core/run_state.py` | Run state management — correlates all artifacts from a single pipeline execution. | Ek `run_id` ke neeche artifacts (`outputs/runs/...`) correlate karta hai. |
| `qacopilot.core.test_parser` | `qacopilot/core/test_parser.py` | Parse context-test-agent markdown output into structured TestCase objects. | context-test markdown ko structured `TestCase` objects mein todta hai. |
| `qacopilot.core.testng_xml_generator` | `qacopilot/core/testng_xml_generator.py` | Generate TestNG XML suite files matching the existing pg_automation format. | Maven/TestNG suite XML template — existing repo format match. |
| `qacopilot.events.__init__` | `qacopilot/events/__init__.py` | QACopilot event schema — shared across orchestrator, workers, and publishers. | Event schema `__init__` — Kafka payload typing; English: QACopilot event schema — shared across orchestrator, workers, and publishers. |
| `qacopilot.events.schema` | `qacopilot/events/schema.py` | QACopilotEvent — canonical event schema flowing through all Kafka topics. | `QACopilotEvent` dataclass — saare workers ka common envelope. |
| `qacopilot.llm.__init__` | `qacopilot/llm/__init__.py` | Pluggable LLM providers. | LLM layer `__init__` — model vendor abstraction; English: Pluggable LLM providers. |
| `qacopilot.llm.base` | `qacopilot/llm/base.py` | Abstract LLM provider interface. | LLM layer `base` — model vendor abstraction; English: Abstract LLM provider interface. |
| `qacopilot.llm.claude_provider` | `qacopilot/llm/claude_provider.py` | Anthropic Claude provider — preferred for deep reasoning and architecture. | LLM layer `claude_provider` — model vendor abstraction; English: Anthropic Claude provider — preferred for deep reasoning and architecture. |
| `qacopilot.llm.gemini_provider` | `qacopilot/llm/gemini_provider.py` | Google Gemini provider — large context summarization and docs processing. | LLM layer `gemini_provider` — model vendor abstraction; English: Google Gemini provider — large context summarization and docs processing. |
| `qacopilot.llm.offline_provider` | `qacopilot/llm/offline_provider.py` | Offline provider used when no API key is configured. | LLM layer `offline_provider` — model vendor abstraction; English: Offline provider used when no API key is configured. |
| `qacopilot.llm.ollama_provider` | `qacopilot/llm/ollama_provider.py` | Ollama provider — offline/local/private analysis. | LLM layer `ollama_provider` — model vendor abstraction; English: Ollama provider — offline/local/private analysis. |
| `qacopilot.llm.openai_provider` | `qacopilot/llm/openai_provider.py` | OpenAI provider — balanced coding and reasoning. | LLM layer `openai_provider` — model vendor abstraction; English: OpenAI provider — balanced coding and reasoning. |
| `qacopilot.llm.router` | `qacopilot/llm/router.py` | Resolves the active LLM provider from config + runtime override. | LLM provider pick karta hai — claude/openai/gemini/ollama + missing key pe offline. |
| `qacopilot.orchestrator.__init__` | `qacopilot/orchestrator/__init__.py` | QACopilot Orchestrator — Phase 2: FastAPI + SQLite workflow management. | Orchestrator `__init__` — server/pipeline glue; English: QACopilot Orchestrator — Phase 2: FastAPI + SQLite workflow management. |
| `qacopilot.orchestrator.app` | `qacopilot/orchestrator/app.py` | FastAPI orchestrator — manages workflow runs via REST API. | REST API — `/workflow` POST se run queue, Kafka ya direct runner. |
| `qacopilot.orchestrator.dlq_consumer` | `qacopilot/orchestrator/dlq_consumer.py` | DLQ Consumer — reads dead-letter events, stores in SQLite, supports requeue. | DLQ topic sunta hai — SQLite mein dead events + requeue support. |
| `qacopilot.orchestrator.publisher` | `qacopilot/orchestrator/publisher.py` | Kafka publisher — sends workflow events when Kafka is enabled, no-op otherwise. | Kafka topics par events push — disabled ho to no-op. |
| `qacopilot.orchestrator.runner` | `qacopilot/orchestrator/runner.py` | Sequential pipeline runner — executes agents in order and updates SQLite state. | In-process sequential pipeline — jira → diff → qa_plan → memory (SQLite events). |
| `qacopilot.orchestrator.state` | `qacopilot/orchestrator/state.py` | SQLite state management for workflow runs and events. | SQLite schema — runs, stage events, DLQ rows. |
| `qacopilot.utils.__init__` | `qacopilot/utils/__init__.py` | File and output helpers. | Utils `__init__` — chhota helper; English: File and output helpers. |
| `qacopilot.utils.file_utils` | `qacopilot/utils/file_utils.py` | Safe file read/write helpers. | Utils `file_utils` — chhota helper; English: Safe file read/write helpers. |
| `qacopilot.utils.output_writer` | `qacopilot/utils/output_writer.py` | Formats and writes structured platform outputs. | Utils `output_writer` — chhota helper; English: Formats and writes structured platform outputs. |
| `qacopilot.workers.__init__` | `qacopilot/workers/__init__.py` | QACopilot Kafka workers — Phase 3. | Kafka worker `__init__` — async stage; English: QACopilot Kafka workers — Phase 3. |
| `qacopilot.workers.base_worker` | `qacopilot/workers/base_worker.py` | BaseWorker — Kafka consumer/producer loop with retry, DLQ, and idempotency. | Consumer loop, retry, DLQ — baaki workers isi par build. |
| `qacopilot.workers.diff_worker` | `qacopilot/workers/diff_worker.py` | DiffWorker — consumes repo.ready, generates diff + LLM summary, emits diff.done. | Git diff + LLM summary — `diff.done` emit. |
| `qacopilot.workers.jira_worker` | `qacopilot/workers/jira_worker.py` | JiraWorker — consumes workflow.requested, fetches Jira ticket, emits jira.fetched. | Pehla Kafka stage — ticket fetch karke `jira.fetched` emit. |
| `qacopilot.workers.memory_worker` | `qacopilot/workers/memory_worker.py` | MemoryWorker — consumes qa.plan.done, updates service memory, emits memory.updated. | `memory/<service>.md` LLM se refresh — pipeline ka last automated step. |
| `qacopilot.workers.qa_worker` | `qacopilot/workers/qa_worker.py` | QAWorker — consumes diff.done, generates QA plan, emits qa.plan.done. | QA plan ya context-test — `qa.plan.done` emit. |
| `qacopilot.workers.repo_worker` | `qacopilot/workers/repo_worker.py` | RepoWorker — consumes jira.fetched, checks out the feature branch, emits repo.ready. | Branch checkout — `repo.ready` tak le jata hai. |
| `qacopilot.workers.scaffold_worker` | `qacopilot/workers/scaffold_worker.py` | ScaffoldWorker — consumes qa.plan.done, sets up pgp_automation branch, writes full Java impl. | Scaffold run — Java files + branch `pgp_automation` par. |

## Convention

- **`module`:** import-style dotted path (`qacopilot.orchestrator.app`).
- **`file`:** repo-relative path under `platform/`.
- **`docstring_one_liner_en`:** module-level docstring ki pehli non-empty line (truncate).
- **`description_hinglish`:** human hint — code ka substitute nahi; detail ke liye source padho.

