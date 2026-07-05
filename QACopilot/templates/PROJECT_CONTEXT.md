# QACopilot — Project context

## Purpose

**QACopilot** is a standalone QA engineering assistant that lives under the Paytm `pg_automation` tree (or can be copied elsewhere). It automates Jira triage, Bitbucket repo sync, diffs, QA plans, coverage notes, Allure analysis hooks, and service memory — without modifying production Java under `pgp_automation` unless you explicitly run scaffold/write flows.

## Layout

- `main.py` — CLI entry (`python main.py --help`)
- `configs/` — `services.yaml`, `integrations.yaml` (includes `pr_first:` thresholds), `llm.yaml`
- `platform/qacopilot/` — Python package (agents, commands, core, llm, utils)
- `memory/` — per-service markdown memory (written by agents / you)
- `outputs/` — generated QA plans, diffs, context-test reports, **`metrics.csv`** (two kinds: scaffold `--write` dogfood via `core/metrics.py`; PR-First diff decision tracking via `utils/metrics_writer.py` — columns: `ts, run_id, jira_id, service, source, confidence, changed_files, pr_url, fallback_reason`)
- `.cursor/subagents/`, `.claude/commands/`, `.claude/skills/` — IDE workflows

## Repo checkout policy

- **All service repos** clone to paths under `git.checkout_root` in `configs/integrations.yaml` (e.g. `~/pgRepos`). **Never** clone Bitbucket app repos inside `QACopilot/`.

## Automation codebase (`pgp_automation`)

Java/TestNG tests live in the **`pgp_automation`** Maven module, not inside QACopilot.

Resolution order for that path:

1. Environment variable **`PGP_AUTOMATION_ROOT`** (absolute path to the `pgp_automation` folder)
2. `configs/integrations.yaml` → `pgp_automation.root`
3. Auto: if `QACopilot` sits next to `pgp_automation` in the same parent directory, that sibling is used

On other machines or CI, set **`PGP_AUTOMATION_ROOT`** (and optionally **`PG_AUTOMATION_MONOREPO_ROOT`**) explicitly.

## Read before generating `pgp_automation` Java tests

When a ticket or **context_test** output asks for new/edited TestNG tests—especially **merchant-status** (`GetPaymentStatus`), **PG-only checkout**, or **TxnStatus** after UI payment—agents and humans must read first:

- **[`docs/PG_MerchantStatus_TestCookbook.md`](docs/PG_MerchantStatus_TestCookbook.md)** — `PGPBaseTest` limits, real checkout flow, JSON shapes, TestNG merchant parameters, and the **`mvn test-compile`** gate.

Add the same line to ticket prompts and context-test “agent instructions” so the cookbook is in the same context bundle as `PROJECT_CONTEXT.md`.

## Scaffold compile gate & metrics

When you run **`python main.py scaffold <ticket> --write`** from `QACopilot/` (with `PGP_AUTOMATION_ROOT` or auto-detected `pgp_automation`):

- **Compile gate (default ON):** After Java + TestNG XML are written, QACopilot runs **`mvn -q test-compile`** in the `pgp_automation` module. If it fails and you used **`--implement`**, a **repair** pass may regenerate new classes using compiler output (see **`--max-repair-attempts`**). A **Bitbucket PR is not raised** when the gate still fails—fix locally or re-run scaffold.
- **Flags:** **`--no-compile-gate`** skips the Maven step (experiments only). **`--max-repair-attempts`** is `0`–`2` (default `1`).
- **Dogfood metrics:** Each `--write` appends one row to **`outputs/metrics.csv`**. Inspect with **`python main.py metrics show`** (or **`metrics path`** for the file location). See **`docs/USAGE.md`** and **`docs/OverallFlow.md`** for examples.

**Orchestrated pipeline:** **`python main.py run <ticket> --full`** with **`serve`** + **`workers start`** queues **ScaffoldWorker** (Kafka). **`--max-repair-attempts`** / **`--no-compile-gate`** go through **`POST /workflow`** → **`event.metadata`**. If the orchestrator is **unreachable** or Kafka is **off** (`PipelineRunner` thread), or you use **`python main.py run … --direct --full`**, scaffold still runs **in-process** via the same **`run_scaffold_stage_from_qa_payload`** helper as the worker. The browser **New Run** form exposes the same two settings.

## Deployment phase (Phase 5 — JenkinMCP integration)

After scaffold pushes a PR, **`JenkinsWorker`** auto-triggers service deployment + TestNG suite execution via **JenkinMCP**. Key points:

- Reads Jenkins credentials from **JenkinMCP's own `.env`** — never duplicated in QACopilot
- CLI: **`python main.py deploy PG-2157`** (or NLP string); **`python main.py deploy status PG-2157`**
- Configuration: **`configs/jenkins.yaml`** — job name, environments, timeouts; JenkinMCP root path
- Full integration docs: **[`docs/pilotJenkins.md`](docs/pilotJenkins.md)**

Set **`JENKINSMCP_ROOT`** env var (or leave empty for auto-detect as `../JenkinMCP` sibling).

**Orchestrator UI (`GET /ui`):** Served from **`platform/qacopilot/static/index.html`** (Alpine + Tailwind CDN). Light theme — gradient background, white/frosted panels. **Runs** list shows **truncated** failure text for **`failed`** rows (`workflow_runs.error`); full text on row hover or in the expanded detail view. Runs list shows **PR badge** (`↗ PR`) when scaffold raised a Bitbucket PR (`workflow_runs.pr_url`).

**Orchestrator security notes:**
- `DELETE /workflow/{run_id}` and `POST /workflow/delete` require `Authorization: Bearer <key>` or `X-API-Key: <key>` matching `QACOPILOT_ORCHESTRATOR_API_KEY` env var. Missing key → 403 (not 503).
- Deleting a **running** run returns **409** — stop or let it finish first.
- `POST /workflow/{run_id}/retry` resets `pr_url` to null and re-runs from jira stage. Old artifacts on disk are overwritten as stages complete.
- `configs/services.yaml` is TTL-cached (60 s) — edits take effect within a minute without worker restart. Long-stale config forces a reload on first miss via `force_reload_services_config()`.
- SQLite runs in WAL mode (`PRAGMA journal_mode=WAL`) — safe for concurrent PipelineRunner threads.
- **Parallel terminal completion:** `MemoryWorker` and `JenkinsWorker` both consume `scaffold.done`. `state.try_complete_run()` atomically sets `status="completed"` only if the run is not already `"failed"` or `"completed"` — prevents either worker from clobbering the other's failure state. `JenkinsWorker._emit()` calls it on deployment success so a memory crash never leaves a run stuck as `"running"`.
- **`max_repair_attempts` cap:** `ScaffoldWorker` caps the value at `min(max(0, n), 2)` regardless of what the API sends — prevents runaway LLM repair loops. `ScaffoldAgent` internally supports up to 4 levels (L1-2: LLM targeted repair; L3: import injection via ES, no LLM; L4: stub fallback, always compiles) — update `scaffold_worker.py` cap to `min(..., 4)` to unlock L3/L4 end-to-end (Phase 15 / RAG Phase 5).
- **Java version resolution:** `JavaVersionResolver` reads `java_version` from `JenkinMCP/jenkins-agent/services.json`. `JenkinsAgent` resolves it before dispatch; `PipelineManager._deploy_one()` injects it as the `javaVersion` Jenkins **Active Choices build parameter** (`java8` / `java17` / `java21`) — same deploy job, JDK selected at trigger time via the dropdown. `DeploymentValidator` rejects unsupported versions before any Jenkins API call. Config-only upgrades: changing a service's JDK requires only a `services.json` edit, zero code changes. Supported versions list and fallback default in `configs/jenkins.yaml` (`supported_java_versions`, `default_java_version`, `java_param_name`). **Safety invariants (bugs fixed 2026-05-13):** `_find()` in `JavaVersionResolver` guards against empty service names (previously returned theia/java8 via empty-string fuzzy match); resolver exceptions in `JenkinsAgent` now fall back to `default_java_version` (17) instead of leaving `java_version=None` which would cause Jenkins to use its job-level default silently.

Implementation pointers: `platform/qacopilot/core/compile_gate.py`, `platform/qacopilot/core/metrics.py`, `platform/qacopilot/agents/scaffold_agent.py`, `platform/qacopilot/commands/metrics_cmd.py`.

## Full PG framework context

For deep framework documentation (Autumn, PGPBaseTest, suites, CI), read the monorepo **`PROJECT_CONTEXT.md`** at the automation root when present. QACopilot’s `context_loader` merges QACopilot markdown first, then optional monorepo paths.

## RAG Platform (Phases 2–5, 2026-05-18)

**Retrieval-Augmented Generation** is live. Key components:

- **`retrieval/context_assembler.py`** — `RetrievalContextAssembler.assemble()` fetches cookbook chunks, java_api sources, and test examples from Elasticsearch in parallel (5 threads). Budget-capped per section; falls back to file-based loading when ES is empty.
- **`retrieval/coverage_graph.py`** — ES-backed knowledge graph tracking which test scenarios are covered. `CoverageGraphManager.get_coverage_gaps()` injects uncovered scenarios into the generation prompt. `mark_scenario_covered_async()` updates graph on compile success.
- **`retrieval/learned_indexer.py`** — Self-improving: successful generations feed forbidden candidates, cookbook patches, and overlay additions back into ES async. Model tier auto-downgraded when retrieval weight is high (`get_provider_with_retrieval_signal()`).
- **`retrieval/prefetch_cache.py`** + **`workers/retrieval_enrichment_worker.py`** — Pre-fetches retrieval context on `diff.done` (TTL 600s, max 100 entries). `ScaffoldWorker`/`QAWorker` automatically hit the cache.

Enable retrieval: set `QACOPILOT_ES_HOST` env var. RAG is disabled when ES is unreachable — pipeline falls back to file-based context with no interruption.

Index skills: `python main.py skill index <service>` (adds `--coverage` to populate the coverage graph from `flows.md`).

**Indexed skills (as of 2026-05-24):**

| skill_key | Suite XML | Chunks |
|-----------|-----------|--------|
| `pgp-automation` | — (framework) | ~1000 java_api |
| `insta` | Passed_Suites/instaproxy.xml | 1200+ java_api |
| `merchant-status` | Passed_Suites/merchant_status.xml | varies |
| `refund-service` | Passed_Suites/refund.xml | varies |
| `theia` | Passed_Suites/theia.xml | varies |
| `UI` | Passed_Suites/checkoutjs_revamp.xml | 458 java_api, 710 examples |
| `upi-psp-processor` | Passed_Suites/upi.xml + upi_offline.xml | 1165 java_api, 116 examples |

Full architecture: **[`docs/Architecture_phasewise.md`](docs/Architecture_phasewise.md)** — Phases 7–15 + RAG Phases 2–5.

## Services Supported (configs/services.yaml)

| Service key | Jira component | skill_key | Repo |
|------------|---------------|-----------|------|
| `merchant-status` | Merchant Status | merchant-status | merchant_status |
| `refund-service` | Refund Service | refund-service | refund_service |
| `insta` | Insta | insta | instaproxy |
| `theia` | Theia | theia | theia |
| `ui` | UI | UI | checkoutjs (revamp_UI branch) |
| `upi-psp-processor` | UPI PSP Processor | upi-psp-processor | instaproxy |

## Governance

- Do not commit `.env` or API tokens.
- Generated suggestions default under `outputs/`; human review before merging tests.
- Prefer small, focused changes to this tree; keep parity with product coding standards described in monorepo `CLAUDE.md` when generating tests.

# PG Automation - Complete Project Context

## Table of Contents

- [1. Project Overview](#1-project-overview)
- [2. Module Architecture](#2-module-architecture)
- [3. Framework Core - Autumn](#3-framework-core---autumn)
  - [3.1 Driver Management](#31-driver-management)
  - [3.2 Configuration Management](#32-configuration-management)
  - [3.3 Base Test Classes](#33-base-test-classes)
  - [3.4 Base Page (Page Object Model)](#34-base-page-page-object-model)
  - [3.5 API Framework (BaseApi)](#35-api-framework-baseapi)
  - [3.6 Data Providers](#36-data-providers)
  - [3.7 Reporting Architecture](#37-reporting-architecture)
  - [3.8 Listener System](#38-listener-system)
  - [3.9 Utility Classes](#39-utility-classes)
- [4. Test Project - pgp_automation](#4-test-project---pgp_automation)
  - [4.1 PGPBaseTest - The Central Base Class](#41-pgpbasetest---the-central-base-class)
  - [4.2 LocalConfig - Environment Configuration](#42-localconfig---environment-configuration)
  - [4.3 Test Suites (TestNG XML)](#43-test-suites-testng-xml)
  - [4.4 Test Categories and Domains](#44-test-categories-and-domains)
  - [4.5 Helper Classes](#45-helper-classes)
  - [4.6 Custom Listeners](#46-custom-listeners)
  - [4.7 API Client Classes](#47-api-client-classes)
- [5. Execution Flow - Entry Point to Report](#5-execution-flow---entry-point-to-report)
  - [5.1 Build and CI/CD](#51-build-and-cicd)
  - [5.2 Maven Execution Chain](#52-maven-execution-chain)
  - [5.3 TestNG Lifecycle](#53-testng-lifecycle)
  - [5.4 Test Execution Sequence Diagram](#54-test-execution-sequence-diagram)
- [6. Reporting Pipeline](#6-reporting-pipeline)
- [7. Environment Profiles](#7-environment-profiles)
- [8. Resource Management](#8-resource-management)
- [9. Key Design Patterns](#9-key-design-patterns)
- [10. Test Case Implementation Examples](#10-test-case-implementation-examples)
- [11. Infrastructure Dependencies](#11-infrastructure-dependencies)
- [12. Directory Structure Reference](#12-directory-structure-reference)

---

## 1. Project Overview

**pg_automation** is a large-scale, multi-module **Payment Gateway (PG) test automation framework** built for Paytm's payment gateway ecosystem. It automates API testing, UI testing, database validation, and end-to-end payment flow verification across multiple microservices (Theia, Instaproxy, Mapping Service, Refund, Merchant Status, etc.).

**Tech Stack:**

| Component         | Technology                                              |
|--------------------|---------------------------------------------------------|
| Language           | Java 11, Groovy (support)                               |
| Build Tool         | Maven 3.x (multi-module)                                |
| Test Framework     | TestNG                                                   |
| API Testing        | Rest Assured                                             |
| UI Testing         | Selenium 4 (WebDriver)                                   |
| Reporting          | Allure, ReportNG, ReportPortal, ExtentReports            |
| CI/CD              | Jenkins (Declarative Pipeline, Docker agent)             |
| Database           | MySQL, Oracle (via JDBC)                                 |
| Caching            | Redis Cluster (Jedis), Aerospike                         |
| Messaging          | Apache Kafka                                             |
| Document Store     | MongoDB                                                  |
| Search             | Elasticsearch                                            |
| Feature Flags      | FF4J                                                     |
| Assertions         | AssertJ, TestNG Assert, Soft Assertions                  |
| Browser Management | WebDriverManager (bonigarcia)                            |
| Screenshot         | AShot (full-page viewport pasting)                       |
| Code Quality       | SonarQube                                                |

---

## 2. Module Architecture

The workspace (`pg_automation/`) contains **four independent modules** with Maven dependency relationships:

```
pg_automation/
├── autumn/                      # Framework parent POM + core library
│   ├── pom.xml                  # Parent: parent-automation (3.2.11-SNAPSHOT)
│   └── autumn/                  # Framework JAR module
│       └── pom.xml              # Artifact: com.paytm.autumn:autumn
├── payment-automation-util/     # Shared utilities library
│   └── pom.xml                  # Artifact: com.paytm.utils:utils
├── pgp_automation/              # Main test automation project
│   └── pom.xml                  # Depends on autumn + utils
└── payment-mocks/               # Mock server (Spring Boot, independent)
    └── pom.xml                  # Artifact: automation_service
```

**Dependency Chain:**

```
autumn (framework JAR)
   ↑
   ├── payment-automation-util (utils JAR) ← depends on autumn
   │       ↑
   └───────┤
           │
      pgp_automation (test project) ← depends on both autumn + utils
```

**Maven Profile-Based Reactor (in `autumn/pom.xml`):**

| Profile      | Modules Built                                      | Default |
|--------------|----------------------------------------------------|---------|
| `BUILDING`   | `autumn` only                                      | Yes     |
| `DEPLOYMENT` | `autumn` + `payment-automation-util`               | No      |
| `ALL`        | `autumn` + `payment-automation-util` + `pgp_automation` | No |

---

## 3. Framework Core - Autumn

The `autumn` module is the reusable framework library providing all core infrastructure for test automation.

**Package Structure:**

```
com.paytm.framework/
├── api/                    # REST API testing (BaseApi, BaseApiV2, CustomRequestSpecBuilder)
├── core/                   # Driver management (DriverManager, WebDriverThread, ExecutionConfig)
├── conditions/             # Custom waits and assertions (HardAssertion, Wait)
├── datareader/             # Data-driven testing (DataReaderUtil, DataProviderParams)
├── reporting/
│   ├── reports/            # Report implementations (AllureReport, ReportNGReport, PortalReport, MultiReport)
│   ├── listeners/          # TestNG listeners (CloseListener, DefaultListener, RPTestListener, etc.)
│   └── listenerDecorators/ # Decorator pattern for listeners (ListenerDecorator, DefaultListener)
├── reportportal/           # ReportPortal integration
├── ui/
│   ├── base/
│   │   ├── page/           # Page Object base (BasePage, BaseWebPage, WebPage)
│   │   └── test/           # Base test (BaseTest)
│   └── element/            # UI element wrappers (UIElement)
└── utils/                  # Utilities (DatabaseUtil, PropertyUtil, ServerUtil, EmailUtil, etc.)
```

### 3.1 Driver Management

The driver system uses a **thread-local pattern** for parallel test execution safety.

**`DriverManager`** - Central static access point managing thread-local WebDriver instances:

- `ThreadLocal<WebDriverThread> driverThread` — each thread gets its own `WebDriverThread`
- `ThreadLocal<WebDriverWait> webDriverPageWait` — page-level waits (default 60s)
- `ThreadLocal<WebDriverWait> webDriverElementWait` — element-level waits (default 30s)
- `ThreadLocal<Boolean> captureScreenShot` — screenshot toggle per thread
- `ThreadLocal<String> browserName/platformName/mobileEmulation/userAgent` — per-thread browser config
- `List<WebDriverThread> webDriverThreadPool` — synchronized pool for cleanup

**`WebDriverThread`** - Browser instantiation logic supporting:

| Browser          | Local                    | Remote (Selenium Grid) |
|------------------|--------------------------|------------------------|
| Chrome           | ChromeDriver + WebDriverManager | RemoteWebDriver via HUB_NODE_URL |
| Headless Chrome  | ChromeDriver (headless flags) | RemoteWebDriver |
| Firefox          | FirefoxDriver + WebDriverManager | RemoteWebDriver |
| Safari           | SafariDriver             | RemoteWebDriver |
| IE               | InternetExplorerDriver + WebDriverManager | RemoteWebDriver |

**Key behaviors:**
- If browser/platform changes between test methods, the existing driver is quit and a new one is created
- Mobile emulation is supported via Chrome's experimental options
- Custom user-agent injection is supported
- Page load timeout, script timeout, and implicit wait are all configured from `ExecutionConfig`

### 3.2 Configuration Management

Configuration flows through two layers:

**Layer 1: `ExecutionConfig` (Framework-level)** — Reads from JVM system properties with defaults:

| Property                    | Default     | Purpose                              |
|-----------------------------|-------------|--------------------------------------|
| `PLATFORM`                  | `mac`       | OS platform for browser selection    |
| `BROWSER`                   | `chrome`    | Browser type                         |
| `MAX_PAGE_LOAD_WAIT_TIME`   | `PT60S`     | Page load wait (Duration)            |
| `MAX_ELEMENT_LOAD_WAIT_TIME`| `PT30S`     | Element wait (Duration)              |
| `TEST_CASE_RETRY_COUNT`     | `0`         | Auto-retry on failure                |
| `EXECUTION_ENVIRONMENT`     | `local`     | `local` or `remote` (Grid)           |
| `HUB_NODE_URL`              | (empty)     | Selenium Grid hub URL                |
| `SEND_EXEC_REPORT_EMAIL`    | (empty)     | Email report toggle                  |
| `suiteXmlFile`              | (empty)     | Current suite name for Allure        |
| `currentProfile`            | (empty)     | Active Maven profile name            |

**Layer 2: `LocalConfig` (Project-level)** — Reads from `localconfig.properties` via `PropertyUtil`:

- Loads `localconfig.properties` from classpath (profile-specific via Maven resource filtering)
- System properties override file properties (enables Jenkins parameterization)
- Contains 90+ configuration constants: service URLs, DB connections, Redis URIs, JWT keys, Kafka servers, feature flags, etc.

**`PropertyUtil`** — Singleton properties loader:

```
PropertyUtil.getInstance().load("localconfig.properties")
PropertyUtil.getInstance().getValue("KEY")
PropertyUtil.getInstance().getValue("KEY", "defaultValue")
```

### 3.3 Base Test Classes

**Inheritance Chain:**

```
BaseTest (autumn)
    ↑
PGPBaseTest (pgp_automation)
    ↑
Actual Test Classes (e.g., HealthCheck, ResponseUrlValidation)
```

**`BaseTest`** (abstract, in autumn):
- Annotated with `@Listeners({CloseListener.class})`
- Sets browser/platform/mobileEmulation/userAgent at every TestNG lifecycle level (`@BeforeSuite`, `@BeforeTest`, `@BeforeClass`, `@BeforeMethod`)
- Resets screenshot flag and wait timeouts in `@AfterMethod`
- Parameter injection via TestNG `@Parameters` with `@Optional` defaults

**`PGPBaseTest`** (in pgp_automation):
- Extends `BaseTest`
- Annotated with `@Listeners({DefaultListener.class, FailureHandlingListener.class, ExecutionListener.class})`
- Overrides the default `ReportNGReport` with `MultiReport(AllureReport, PortalReport)` in a static block
- Initializes Redis cluster connections (Session, Static, Transactional) in static blocks
- Provides helper methods: `merchantCallback()`, `getTxnStatus()`, `convenienceFeeCalculator()`
- Manages user resource pool via `ResourceManager<User, Label>`
- Defines a comprehensive `Label` enum (60+ labels) for user categorization
- `@BeforeSuite` runs `PreRequisite.execute()` for the automation profile
- `@AfterMethod` releases user resources back to the pool

### 3.4 Base Page (Page Object Model)

**`BasePage`** provides the foundation for all page objects:

- **Navigation:** `launch()`, `refresh()`, `navigateBack()`, `navigateForward()`
- **Waits:** `waitUntilLoads()`, `waitUntilContainsTitle()`, `waitUntilContainsText()`, `waitUntilAllAJAXCallsFinish()`, `waitUntilAngularProcessingFinish()`, `waitUntilFrameAppearsAndSwitchToIt()`
- **Assertions:** `assertContainsText()`, `assertDoesNotContainText()`, `assertContainsTitle()`, `assertPageURL()`, `assertPageContainsURL()`
- **JavaScript:** `executeJavaScript()` — synchronized JS execution
- **Screenshots:** `takeScreenshot()` — AShot full-page + default viewport screenshots, saved to TestNG output dir, attached to reports

**`WebPage`** adds:
- URL-based construction
- `isLoading` / `hasLoaded` `BooleanSupplier` abstractions
- `@TestStep` annotation for reporting integration

### 3.5 API Framework (BaseApi)

The API testing framework is built on **Rest Assured** with a JSON template system:

**Core Pattern:**

```java
BaseApi api = new BaseApiV2();
api.setMethod(BaseApi.MethodType.POST);
api.getRequestSpecBuilder().setBaseUri("https://...");
api.getRequestSpecBuilder().setBasePath("/api/endpoint");
api.setContext("body.key1", "value1");        // Modify JSON template
api.deleteContext("body.unwantedKey");         // Remove from template
Response response = api.execute();
```

**Key Features:**

- **JSON Template System:** API classes override `requestTemplatePath()` to specify a JSON template file under `src/main/resources/api/request/`. The template is loaded via `JsonPath.parse()` and modified using `setContext()`/`deleteContext()` before execution.
- **Method Support:** GET, POST, PUT, DELETE, PATCH
- **cURL Logging:** Requests are logged as cURL commands via `CurlLoggingRestAssuredConfigBuilder`
- **Response Handling:** HTML responses are saved as files and attached to reports; JSON responses are pretty-printed in logs
- **DTO Serialization:** `setBodyOmitNullValueAttributes()` / `setBodyKeepNullValueAttributes()` for Jackson-based body serialization
- **Polling:** `executeUntilExpectedConditionMet()` for eventual consistency checks

### 3.6 Data Providers

**`DataReaderUtil`** provides TestNG `@DataProvider` methods for data-driven testing:

| Provider Name                | Source   | Parameters (via `@DataProviderParams`)         |
|------------------------------|----------|------------------------------------------------|
| `ExcelDataProvider`          | `.xls`   | `fileName`, `sheetName`, `tableName`           |
| `ExcelDataProviderTranspose` | `.xls`   | Same (transposed)                              |
| `CsvDataProvider`            | `.csv`   | `fileName`, `tableName`                        |
| `CsvDataProviderTranspose`   | `.csv`   | Same (transposed)                              |
| `JsonDataProvider`           | `.json`  | `fileName`, `tableName`                        |
| `YamlDataProvider`           | `.yaml`  | `fileName`, `tableName`                        |

**Usage Pattern:**

```java
@Test(dataProviderClass = DataReaderUtil.class, dataProvider = "CsvDataProvider")
@DataProviderParams({"fileName=users.csv", "tableName=users"})
public void testWithCsvData(String col1, String col2) { ... }
```

Data files use marker-based table boundaries — a `tableName` marker at the start and end of data blocks.

### 3.7 Reporting Architecture

The reporting system uses a **Strategy + Composite pattern**:

**`Report` Interface:**

```java
public interface Report {
    void step(String s, Object... args);
    void info(String s, Object... args);
    void warn(String s, Object... args);
    void error(String s, Object... args);
    void debug(String s, Object... args);
    void attachHtml(File file);
    void attachImage(File file, String imageName);
}
```

**Implementations:**

| Class           | Backend       | Mechanism                                           |
|-----------------|---------------|-----------------------------------------------------|
| `ReportNGReport`| TestNG/ReportNG | `org.testng.Reporter.log()` with HTML formatting   |
| `AllureReport`  | Allure        | `@Step` and `@Attachment` annotations (AspectJ weaving) |
| `PortalReport`  | ReportPortal  | REST API calls to ReportPortal server                |
| `MultiReport`   | Composite     | Delegates to multiple `Report` instances             |

**In pgp_automation**, the reporting is configured as:

```java
report = new MultiReport(new AllureReport(), new PortalReport());
```

This means every `report.info(...)` call simultaneously logs to both Allure and ReportPortal.

**Allure Integration Details:**
- AspectJ weaver is attached as a Java agent via `maven-surefire-plugin`
- Results go to `allure-results/` directory
- `environment.properties` and `categories.json` are copied to Allure results on execution finish
- Screenshots are attached as `image/png`, HTML responses as `text/html`

### 3.8 Listener System

The listener architecture uses a **Decorator pattern** to compose multiple listener behaviors.

**`Listener` Interface** (in autumn) — Combines all TestNG listener interfaces:

```java
public interface Listener extends ITestListener, ISuiteListener, IInvokedMethodListener,
    IRetryAnalyzer, IAnnotationTransformer, IConfigurationListener, IExecutionListener { }
```

**`ListenerDecorator`** — Abstract base that delegates all calls to a wrapped `Listener` instance.

**Listener Chain (pgp_automation):**

```
PGPBaseTest @Listeners:
├── DefaultListener (from autumn)
│   ├── Screenshot on failure (AShot full-page + viewport)
│   ├── Test retry logic (configurable MAX_RETRY_COUNT)
│   ├── Skipped test cleanup on success/failure
│   ├── Email report on execution finish
│   └── Delegates to NullListener
├── FailureHandlingListener (from pgp_automation)
│   ├── WalletException → mark as SKIP
│   ├── AuthException → mark as SKIP
│   ├── Resource allocation failure → mark as SKIP
│   ├── Tests in "bug" group → mark as SKIP on failure
│   ├── Tests in "to_be_fixed" group → skip before invocation
│   └── Delegates to NullListener
└── ExecutionListener (from pgp_automation)
    ├── onExecutionStart():
    │   ├── PGPBaseTest.executeLogCheckPrerequisites()
    │   ├── PGPBaseTest.getMerchants()       → loads merchant.yaml
    │   ├── PGPBaseTest.setupUsers()         → loads users.csv into ResourceManager
    │   ├── PGPBaseTest.setEnvironmentDetails() → writes environment.properties
    │   ├── PGPBaseTest.savedCardsDataReset()  → cleans saved card DB tables
    │   └── PGPBaseTest.FF4JFlags()          → enables/disables FF4J feature flags
    └── onExecutionFinish():
        └── PGPBaseTest.copyProperties()     → copies env props to allure-results
```

**Additional Listeners:**

| Listener                 | Purpose                                             |
|--------------------------|-----------------------------------------------------|
| `CloseListener`          | JVM shutdown hook + `onExecutionFinish` → close all browsers & DB connections |
| `UpdateXmlListener`      | `IAlterSuiteListener` — dynamically adds `LogCheckBash` suite if `PERFORM_LOGCHECK` is true |
| `CustomListener`         | Tracks Total/Passed/Failed/Skipped counts with retry awareness, console progress output |
| `RetryAnalyzer`          | Simple retry: up to 2 retries on failure             |
| `RPTestListener`         | Wires TestNG lifecycle to ReportPortal API           |
| `AnnotationTransformer`  | Sets `RetryAnalyzer` on test methods at runtime      |

### 3.9 Utility Classes

| Utility           | Purpose                                                    |
|-------------------|------------------------------------------------------------|
| `DatabaseUtil`    | Singleton JDBC connection pool (MySQL/Oracle/MSSQL), select/update queries |
| `PropertyUtil`    | Singleton `.properties` file loader from classpath or file  |
| `ServerUtil`      | SSH/JSch-based remote server command execution              |
| `EmailUtil`       | SMTP email sending for execution reports                    |
| `CommonUtils`     | Path normalization, directory creation, zip utilities        |
| `ResourcePool`    | Thread-safe user/entity resource pool for parallel tests    |

---

## 4. Test Project - pgp_automation

### 4.1 PGPBaseTest - The Central Base Class

Every test class in `pgp_automation` extends `PGPBaseTest`, which provides:

**Static Initialization (runs once per JVM):**

1. Overrides `Reporter.report` with `MultiReport(AllureReport, PortalReport)`
2. Parses Redis cluster URIs from `LocalConfig` into `HostAndPort` sets
3. Installs a SecurityManager to prevent `System.exit()` calls (commented out but present)

**Instance Facilities Available to All Tests:**

- `HardAssertion assertion` — hard assertion wrapper
- `Wait pageWait`, `peonWait`, `txnStatusWait`, `refundStatusWait` — configurable polling waits
- `Peons peons` — peon (background worker) utilities
- `Cards cards` — card data utilities
- `Results results` — result verification utilities
- `userManager` — thread-safe user resource pool (acquire/release users by label)
- `MERCHANT_MAP` — merchant details from `merchant.yaml`
- Redis cluster accessors: `SESSION_REDIS_CLUSTER()`, `STATIC_REDIS_CLUSTER()`, `TRANSACTIONAL_REDIS_CLUSTER()`
- `merchantCallback(orderId)` — Awaitility-based polling for merchant callback
- `getTxnStatus(mId, orderId)` — Awaitility-based polling for transaction status
- `convenienceFeeCalculator(...)` — business logic for convenience fee computation

### 4.2 LocalConfig - Environment Configuration

`LocalConfig` is a static final class that loads 90+ configuration properties from `localconfig.properties`:

**Service URLs:** `PGP_HOST`, `PG2_HOST`, `THEIA_URL`, `WALLET_HOST`, `QR_HOST`, `AUTH_HOST`, `STS_HOST`, `MOCK_HOST`, `BOSS_PANEL`, `CHECKOUTJS_URL`, etc.

**Database Connections:** `PGP_DB_CONNECTION_URL`, `PG_DB_CONNECTION_URL`, `AUTH_DB_CONNECTION_URL`, `WALLET_DB_CONNECTION_URL`, `PANEL_DB_CONNECTION_URL`, `STS_DB`

**Redis:** `PG_REDIS_CLUSTER_URI`, `SESSION_REDIS_CLUSTER_URI`, `STATIC_REDIS_CLUSTER_URI`, `TRANSACTIONAL_REDIS_CLUSTER_URI`, `PG_REDIS_CLUSTER_PASS`

**JWT Keys:** `JWT_KEY`, `JWT_EMI_KEY`, `PG_JWT_KEY`, `SAVED_CARD_PG_JWT_KEY`, `FETCH_CARD_INDEX_JWT_KEY`, `SUPERGW_JWT_KEY`, etc.

**Feature Toggles:** `INITIATE_LOGCHECK`, `PERFORM_LOGCHECK`, `PERFORM_SAVEDCARD_RESET`, `PERFORM_FF4j_FLAGSETUP`

**Property Resolution Order:**
1. JVM System Property (`-Dkey=value`)
2. `localconfig.properties` file on classpath (profile-specific)

### 4.3 Test Suites (TestNG XML)

The project contains **~1,763 TestNG XML suite files** organized under `testsuite/`:

| Directory                      | Suite Count | Purpose                          |
|--------------------------------|-------------|----------------------------------|
| `testsuite/` (root)           | 570         | Primary test suites              |
| `testsuite/temp/`             | 716         | Temporary/experimental suites    |
| `regression_Inprogress/`      | 238         | Regression suites in development |
| `regression_service_suite/`   | 73          | Per-service regression suites    |
| `smoke_suite/`                | 27          | Smoke test suites                |
| `Failed_Suites/`              | 27          | Suites for re-running failures   |
| `Passed_Suites/`              | 36          | Verified passing suites          |
| `regression_suite/`           | 5           | Core regression suites           |
| `Pg2_Suite/`                  | 14          | PG2-specific suites              |
| `PPSL_Regression/`            | 6           | PPSL regression suites           |
| `prechecks/`                  | 1           | Pre-execution health checks      |
| Others                        | ~50         | Various categorized suites       |

**Suite Structure Example (`Healthcheck.xml`):**

```xml
<suite name="healthchecks">
    <test name="Solidity checks for automation">
        <classes>
            <class name="scripts.SolidityCheck.HealthCheck"/>
            <class name="scripts.SolidityCheck.ValidateModules"/>
        </classes>
    </test>
</suite>
```

**Suite Selection:** Controlled by Maven property `suiteXmlFile` (default: `testsuite/dummy.xml`), overridable via `-DsuiteXmlFile=testsuite/some_suite.xml`.

### 4.4 Test Categories and Domains

Tests are organized under `src/test/java/scripts/` with **163+ subdirectories** covering:

| Domain                    | Description                                          |
|---------------------------|------------------------------------------------------|
| `SolidityCheck/`          | Health checks, response URL validation               |
| `api/`                    | API integration tests                                |
| `UPI/`                    | UPI payment flow tests                               |
| `Native/`                 | Native SDK payment tests                             |
| `coft/`                   | Card On File Tokenization tests                      |
| `notification/`           | Notification service tests                           |
| `subscription/`           | Subscription payment tests                           |
| `wallet/`                 | Wallet payment flow tests                            |
| `savedcard/`              | Saved card functionality tests                       |
| `refund/`                 | Refund processing tests                              |
| `merchant/`               | Merchant configuration tests                         |
| `checkoutjs/`             | Checkout.js integration tests                        |
| `emi/`                    | EMI payment tests                                    |
| Various bank-specific     | Bank-specific payment flow tests                     |

### 4.5 Helper Classes

Located in `src/main/java/com/paytm/apphelpers/`:

| Helper                          | Lines | Purpose                                       |
|---------------------------------|-------|-----------------------------------------------|
| `PGPHelpers`                    | 1906  | Core payment gateway helper methods            |
| `SavedCardHelpers`              | 1464  | Saved card operations                          |
| `PG2LogsValidationHelper`       | 854   | PG2 log validation                             |
| `QRHelper`                      | 744   | QR code payment helpers                        |
| `RefundStatusV1Helper`          | 491   | Refund status verification                     |
| `WalletHelpers`                 | 394   | Wallet operations                              |
| `CommonHelpers`                 | 356   | Shared utility methods                         |
| `PWPHelpers`                    | 325   | Pay With Paytm helpers                         |
| `CorporateHelpers`              | 316   | Corporate payment helpers                      |
| `EncryptedCardData`             | 255   | Card data encryption                           |
| `LogsValidationHelper`          | 231   | Log parsing and validation                     |
| `HealthCheckHelper`             | 107   | Health check utilities                         |
| `MongoDBHelper`                 | 65    | MongoDB operations                             |
| `RedisHelper`                   | 49    | Redis cache operations                         |

### 4.6 Custom Listeners

Located in `src/main/java/com/paytm/listeners/`:

| Listener                       | Interface                    | Purpose                                                |
|--------------------------------|------------------------------|--------------------------------------------------------|
| `ExecutionListener`            | `IExecutionListener`         | Orchestrates pre-suite setup (merchants, users, FF4J, DB cleanup) |
| `FailureHandlingListener`      | `ListenerDecorator`          | Converts infrastructure failures to SKIP, handles known bugs |
| `CustomListener`               | `ListenerDecorator`          | Real-time console progress tracking with retry awareness |
| `RetryAnalyzer`                | `IRetryAnalyzer`             | 2-retry logic on test failure                          |
| `AnnotationTransformer`        | `IAnnotationTransformer`     | Dynamically attaches RetryAnalyzer to all tests        |
| `ScreenListener`               | —                            | Screenshot capture listener                            |
| `StatusCounterListener`        | —                            | Execution statistics                                   |
| `CustomExtentITestListenerAdapter` | —                        | ExtentReports integration                              |
| `MasterReport`                 | —                            | Master report generation                               |
| `PassedReport`                 | —                            | Passed test report                                     |
| `APIListener`                  | —                            | API-specific test monitoring                           |

### 4.7 API Client Classes

Located in `src/main/java/com/paytm/api/`:

API clients extend `BaseApi` and represent specific Paytm service endpoints:

- **Theia APIs** — Checkout, payment initiation, transaction processing
- **Mapping Service APIs** — Merchant-bank mapping
- **Merchant APIs** — Merchant configuration, status
- **Native APIs** — Native SDK payment APIs
- **Notification APIs** — Payment notification services
- **COFT APIs** — Card on File Tokenization
- **Wallet APIs** — Wallet balance, add money, payment
- **TxnStatus** — Transaction status polling
- **MerchantCallbackAPI** — Merchant callback verification

Each API class typically:
1. Defines `requestTemplatePath()` pointing to a JSON template
2. Provides setter methods for dynamic parameters
3. Configures base URI from `LocalConfig`

---

## 5. Execution Flow - Entry Point to Report

### 5.1 Build and CI/CD

**Jenkinsfile (Declarative Pipeline):**

```
Docker Agent: qa-nexus-repo1.paytm.local:8083/paytm/pg_qa/jenkins/build_env:v1
Volumes: /paytm/dockerFiles, ~/.m2/repository

Stage 1: Build
  → mvn clean install -DskipTests=true -s settings.xml -Pautomation

Stage 2: SonarQube Analysis
  → mvn sonar:sonar -Dsonar.projectKey=pgp_automation

Stage 3: Quality Gate
  → waitForQualityGate abortPipeline: true
```

### 5.2 Maven Execution Chain

Test execution is triggered via Maven Surefire:

```bash
mvn test -DsuiteXmlFile=testsuite/MyTests.xml \
         -Pautomation \
         -DBROWSER=HEADLESS_CHROME \
         -DPLATFORM=LINUX \
         -DEXECUTION_ENVIRONMENT=remote \
         -DHUB_NODE_URL=http://selenium-hub:4444/wd/hub
```

**Maven Surefire Configuration (from `pom.xml`):**

1. **Initialize Phase:** Installs `checksum.jar` and `EncryptDecrypt.jar` into local Maven repo
2. **Resource Filtering:** Profile-specific resources from `src/main/resources/profiles/<profile>/` are copied to classpath
3. **Test Execution:** Surefire runs TestNG with:
   - Suite XML file from `suiteXmlFile` property
   - AspectJ weaver as Java agent (for Allure `@Step`/`@Attachment`)
   - All system properties propagated to test JVM
   - TestNG listeners configured via `listener` property

### 5.3 TestNG Lifecycle

```
1. JVM Starts
   └─ Static blocks execute:
      ├─ LocalConfig loads localconfig.properties
      ├─ PGPBaseTest sets report = MultiReport(Allure, Portal)
      └─ PGPBaseTest initializes Redis cluster node sets

2. TestNG Initializes
   └─ IAlterSuiteListener (UpdateXmlListener):
      └─ If PERFORM_LOGCHECK=true, adds LogCheckBash suite

3. IExecutionListener.onExecutionStart() (ExecutionListener):
   ├─ executeLogCheckPrerequisites() → SSH to server, run pre.sh
   ├─ getMerchants() → load merchant.yaml into MERCHANT_MAP
   ├─ setupUsers() → load users.csv into userManager
   ├─ setEnvironmentDetails() → write environment.properties
   ├─ savedCardsDataReset() → DELETE from saved card DB tables
   └─ FF4JFlags() → enable/disable feature flags via FF4J

4. ISuiteListener.onStart() (CloseListener):
   └─ Registers JVM shutdown hook to close all browsers & DB connections

5. @BeforeSuite (BaseTest):
   └─ Sets browser/platform from TestNG parameters or ExecutionConfig defaults

6. @BeforeSuite (PGPBaseTest):
   └─ If profile=automation & suite=Functional_Regression → PreRequisite.execute()

7. For Each <test> in Suite XML:
   ├─ @BeforeTest (BaseTest) → re-sets browser config
   ├─ For Each <class>:
   │   ├─ @BeforeClass (BaseTest) → re-sets browser config
   │   └─ For Each @Test method:
   │       ├─ @BeforeMethod (BaseTest) → re-sets browser config
   │       ├─ @BeforeMethod (PGPBaseTest) → error handling wrapper
   │       ├─ IInvokedMethodListener.beforeInvocation (FailureHandlingListener):
   │       │   └─ Checks for "to_be_fixed" group → SkipException
   │       ├─ ─── TEST METHOD EXECUTES ───
   │       ├─ ITestListener callbacks:
   │       │   ├─ onTestSuccess → cleanup skipped tests, update counters
   │       │   ├─ onTestFailure → screenshot, retry logic, exception handling
   │       │   └─ onTestSkipped → update counters
   │       ├─ IInvokedMethodListener.afterInvocation (FailureHandlingListener):
   │       │   └─ Checks "bug" group failures → convert to SKIP
   │       ├─ @AfterMethod (PGPBaseTest) → userManager.release()
   │       ├─ @AfterMethod (BaseTest) → reset screenshot flag
   │       └─ @AfterMethod (BaseTest) → reset element/page waits
   │
   └─ @AfterTest → context cleanup

8. IExecutionListener.onExecutionFinish():
   ├─ ExecutionListener → copyProperties (env props to allure-results)
   ├─ DefaultListener → email report if configured
   └─ CloseListener → close all browsers & DB connections
```

### 5.4 Test Execution Sequence Diagram

```
User/Jenkins → Maven Surefire → TestNG Engine
                                      │
                          ┌───────────┴───────────┐
                          │   Suite XML Loaded     │
                          │  (e.g., Healthcheck.xml│)
                          └───────────┬───────────┘
                                      │
                    ┌─────────────────┼─────────────────┐
                    ▼                 ▼                  ▼
            ExecutionListener   CloseListener    UpdateXmlListener
            (setup phase)    (shutdown hook)   (dynamic suite mod)
                    │
          ┌─────────┴─────────────┐
          ▼                       ▼
    Load merchants         Setup users
    Load env details       Reset DB
    Setup FF4J flags       Log check init
          │
          ▼
    ┌─────────────────────────────────────────────┐
    │  For each test class & method:               │
    │  ┌────────────────────────────────────────┐  │
    │  │ BaseTest.@BeforeMethod                 │  │
    │  │ → DriverManager.setBrowserName(...)    │  │
    │  │                                        │  │
    │  │ Test Method Runs:                      │  │
    │  │ → Uses BaseApi for API calls           │  │
    │  │ → Uses BasePage for UI interactions    │  │
    │  │ → Uses DatabaseUtil for DB queries     │  │
    │  │ → Logs via report.info(...)            │  │
    │  │   → AllureReport (AspectJ @Step)       │  │
    │  │   → PortalReport (REST API to RP)      │  │
    │  │                                        │  │
    │  │ On Failure:                            │  │
    │  │ → DefaultListener.onTestFailure()      │  │
    │  │   → AShot screenshot → attach to report│  │
    │  │ → FailureHandlingListener              │  │
    │  │   → May convert to SKIP                │  │
    │  │ → RetryAnalyzer → may retry (up to 2x) │  │
    │  │                                        │  │
    │  │ BaseTest.@AfterMethod                  │  │
    │  │ → Reset waits & screenshot flag        │  │
    │  │ PGPBaseTest.@AfterMethod               │  │
    │  │ → Release user from resource pool      │  │
    │  └────────────────────────────────────────┘  │
    └─────────────────────────────────────────────┘
                          │
                          ▼
              ┌────────────────────────┐
              │  Execution Finish:     │
              │  → Copy env to Allure  │
              │  → Email report        │
              │  → Close all drivers   │
              │  → Close all DB conns  │
              └────────────────────────┘
                          │
                          ▼
              ┌────────────────────────┐
              │  Reports Generated:    │
              │  → allure-results/     │
              │  → ReportPortal        │
              │  → TestNG HTML report  │
              └────────────────────────┘
```

---

## 6. Reporting Pipeline

```
Test Execution
      │
      ├──► AllureReport (@Step, @Attachment via AspectJ)
      │         │
      │         ▼
      │    allure-results/
      │    ├── *-result.json        (test results)
      │    ├── *-attachment.*       (screenshots, HTML)
      │    ├── environment.properties (env details)
      │    └── categories.json      (failure categories)
      │         │
      │         ▼
      │    allure generate → allure-report/ (HTML dashboard)
      │
      ├──► PortalReport (REST API)
      │         │
      │         ▼
      │    ReportPortal Server
      │    ├── Launch created/updated
      │    ├── Test items created with logs
      │    ├── Screenshots attached via multipart
      │    └── Dashboard available at RP_ENDPOINT
      │
      ├──► ReportNGReport (via MultiReport delegation, if configured)
      │         │
      │         ▼
      │    TestNG output directory
      │    └── html/ (ReportNG HTML reports)
      │
      └──► Email Report (if SEND_EXEC_REPORT_EMAIL=true)
                │
                ▼
           Zipped report sent via SMTP
```

---

## 7. Environment Profiles

Each Maven profile loads environment-specific configuration from `src/main/resources/profiles/<profile>/`:

| Profile            | Active By Default | Purpose                         |
|--------------------|-------------------|---------------------------------|
| `ite`              | **Yes**           | Integration Test Environment     |
| `automation`       | No                | Primary automation environment   |
| `sandbox`          | No                | Sandbox environment              |
| `dev2`             | No                | Dev2 environment                 |
| `qa5`              | No                | QA5 environment                  |
| `qa7`              | No                | QA7 environment                  |
| `qa8`              | No                | QA8 environment                  |
| `qa11`             | No                | QA11 environment                 |
| `qa12`             | No                | QA12 environment                 |
| `qa14`             | No                | QA14 environment                 |
| `hotfix`           | No                | Hotfix verification              |
| `mix-hotfix`       | No                | Mixed hotfix environment         |
| `staging`          | No                | Staging environment              |
| `merchantStaging`  | No                | Merchant staging environment     |
| `local`            | No                | Local development                |

Each profile directory may contain:

- `localconfig.properties` — service URLs, DB connections, Redis, Kafka, JWT keys
- `merchant.yaml` — merchant configuration data
- `merchant.properties` — merchant properties
- `users.json` / `users.csv` — test user data
- `merchants.json` / `merchants.csv` — merchant data
- `payment_portal.properties` — payment portal configs
- `extent.properties` — ExtentReports config
- `envServerCred.yaml` — server credentials for log checks

---

## 8. Resource Management

The framework implements a **thread-safe resource pool** for managing test users in parallel execution:

```
ResourceManager<User, Label>
      │
      ├── ResourcePool (CustomResourcePool) — 6-minute timeout
      │     └── Manages User entities with labels
      │
      ├── PrioritySetter (CountBasedPrioritySetter)
      │     └── Determines resource allocation priority
      │
      └── Label enum (60+ labels)
            ├── BASIC, CLOSEORDER, POSTPAID, IVR, PPBL...
            ├── UPIPUSH, SAVEDVPA, COFT, LINK, AUTOLINK...
            └── WALLETBALANCE, OFFERS, UNREGISTEREDUSER...
```

**User Lifecycle:**
1. `setupUsers()` reads `users.csv` → each row: `[mobileNumber, password, labels]`
2. Labels parsed and user added to `userManager` with `CachedUser` wrapper
3. During test: `userManager.acquire(Label.BASIC)` — acquires a user matching the label
4. After test: `@AfterMethod → userManager.release()` — returns user to pool
5. If no user available within timeout → exception → converted to SKIP by `FailureHandlingListener`

---

## 9. Key Design Patterns

| Pattern                | Usage                                                              |
|------------------------|--------------------------------------------------------------------|
| **Thread-Local**       | `DriverManager` — isolated WebDriver per thread for parallel tests |
| **Singleton**          | `PropertyUtil`, `DatabaseUtil` — shared instances with lazy init   |
| **Strategy**           | `Report` interface with multiple implementations                   |
| **Composite**          | `MultiReport` — delegates to multiple report backends              |
| **Decorator**          | `ListenerDecorator` — composable TestNG listener behavior          |
| **Template Method**    | `BaseApi.requestTemplatePath()` — subclasses define JSON template  |
| **Page Object Model**  | `BasePage` → `BaseWebPage` → concrete page classes                 |
| **Object Pool**        | `ResourcePool` — thread-safe user resource management              |
| **Factory**            | `WebDriverThread` — browser-specific driver creation               |
| **Builder**            | `CustomRequestSpecBuilder` — fluent API request building           |

---

## 10. Test Case Implementation Examples

### Example 1: API Health Check Test

```java
// scripts.SolidityCheck.HealthCheck
@Owner("Gagandeep")
public class HealthCheck extends PGPBaseTest implements Runnable {

    private static String[] modulesArray = {
        "theia", "instaproxy", "mapping-service", "refund",
        "merchant-status", "pgproxy-notification/alipayplus",
        "promo-service", "savedcardservice", "subscription", "pg-plus-bo"
    };

    @DataProvider(name = "module", parallel = true)
    public Object[][] getModule() { /* returns modulesArray as DataProvider */ }

    @Test(dataProvider = "module", threadPoolSize = 3, enabled = true)
    public void healthCheck(String moduleName) {
        BaseApi api = new BaseApiV2();
        api.setMethod(BaseApi.MethodType.GET);
        api.getRequestSpecBuilder().setBaseUri(LocalConfig.PGP_HOST);
        api.getRequestSpecBuilder().setBasePath("/" + moduleName + "/healthcheck");
        report.info("Healthcheck of: " + moduleName);
        int code = api.execute().getStatusCode();
        assertThat(code).isEqualTo(200);
    }
}
```

**Flow:** DataProvider feeds module names → 3 threads run parallel health checks → BaseApiV2 makes GET requests → asserts HTTP 200.

### Example 2: Database Validation Test

```java
// scripts.SolidityCheck.ResponseUrlValidation
@Owner("Gagandeep")
public class ResponseUrlValidation extends BankDetailsQueries {

    @Test(description = "Validate bank ResponseUrl in DB for HDFC")
    public void Validate_HDFC_ResponseUrl() {
        SoftAssertions softAssert = new SoftAssertions();
        // Iterates over channels (WAP, WEB) and pay methods (CC, DC)
        // Queries database for WEB_RESPONSE_URL
        // Asserts URL matches expected pattern
        Map<String, Object> urlMap = DatabaseUtil.getInstance()
            .executeSelectQuery(LocalConfig.PGP_DB_CONNECTION_URL, sql_query_web)
            .get(0);
        softAssert.assertThat(webResponseUrl_DB).isEqualTo(expectedUrl);
        softAssert.assertAll();
    }
}
```

**Flow:** Constructs SQL query → executes against PGP database → validates response URLs match expected pattern → soft assertions for multiple validations.

---

## 11. Infrastructure Dependencies

```
                    ┌──────────────────────────────────┐
                    │         Jenkins CI/CD             │
                    │  (Docker agent, Maven build)      │
                    └──────────┬───────────────────────┘
                               │
              ┌────────────────┼────────────────┐
              ▼                ▼                 ▼
    ┌────────────────┐ ┌──────────────┐ ┌──────────────────┐
    │ Selenium Grid  │ │  SonarQube   │ │  Paytm Nexus/    │
    │ (Remote)       │ │  Server      │ │  Artifactory     │
    └────────────────┘ └──────────────┘ └──────────────────┘

    ┌─────────────────────────────────────────────────────┐
    │              Payment Gateway Services                │
    │  ┌──────┐ ┌───────────┐ ┌─────────┐ ┌───────────┐  │
    │  │Theia │ │Instaproxy │ │Mapping  │ │Merchant   │  │
    │  │      │ │           │ │Service  │ │Status     │  │
    │  └──────┘ └───────────┘ └─────────┘ └───────────┘  │
    │  ┌──────┐ ┌───────────┐ ┌─────────┐ ┌───────────┐  │
    │  │Refund│ │SavedCard  │ │Subscr.  │ │PG-Plus-BO │  │
    │  │      │ │Service    │ │         │ │           │  │
    │  └──────┘ └───────────┘ └─────────┘ └───────────┘  │
    └─────────────────────────────────────────────────────┘

    ┌─────────────────────────────────────────────────────┐
    │              Data Stores                             │
    │  ┌──────┐ ┌───────────┐ ┌─────────┐ ┌───────────┐  │
    │  │MySQL │ │Redis      │ │MongoDB  │ │Aerospike  │  │
    │  │(JDBC)│ │Cluster    │ │         │ │           │  │
    │  └──────┘ └───────────┘ └─────────┘ └───────────┘  │
    │  ┌──────┐ ┌───────────┐                             │
    │  │Kafka │ │Elastic    │                             │
    │  │      │ │Search     │                             │
    │  └──────┘ └───────────┘                             │
    └─────────────────────────────────────────────────────┘

    ┌─────────────────────────────────────────────────────┐
    │              Reporting                               │
    │  ┌──────────┐ ┌────────────┐ ┌──────────┐          │
    │  │Allure    │ │ReportPortal│ │Email/SMTP│          │
    │  │Dashboard │ │Server      │ │          │          │
    │  └──────────┘ └────────────┘ └──────────┘          │
    └─────────────────────────────────────────────────────┘
```

---

## 12. Directory Structure Reference

```
pg_automation/
├── autumn/                                  # Framework parent
│   ├── pom.xml                              # Parent POM (parent-automation)
│   ├── settings.xml                         # Maven settings (Artifactory)
│   ├── JenkinsConfig                        # Jenkins pipeline for framework
│   └── autumn/                              # Framework JAR module
│       ├── pom.xml
│       └── src/main/java/com/paytm/framework/
│           ├── api/                         # BaseApi, BaseApiV2, CustomRequestSpecBuilder
│           ├── core/                        # DriverManager, WebDriverThread, ExecutionConfig
│           ├── conditions/                  # HardAssertion, Wait
│           ├── datareader/                  # DataReaderUtil, DataProviderParams
│           ├── reporting/
│           │   ├── Reporter.java            # Static report accessor
│           │   ├── reports/                 # Report, AllureReport, ReportNGReport, PortalReport, MultiReport
│           │   ├── listeners/               # CloseListener, RPTestListener, ExtentListener, etc.
│           │   └── listenerDecorators/      # ListenerDecorator, DefaultListener
│           ├── reportportal/                # RP integration (annotation, service, API)
│           ├── ui/
│           │   ├── base/page/               # BasePage, BaseWebPage, WebPage
│           │   ├── base/test/               # BaseTest
│           │   ├── element/                 # UIElement wrappers
│           │   └── MoreExpectedConditions   # Custom Selenium conditions
│           └── utils/                       # DatabaseUtil, PropertyUtil, ServerUtil, EmailUtil
│
├── payment-automation-util/                 # Shared utilities (utils JAR)
│   └── pom.xml
│
├── pgp_automation/                          # Main test automation project
│   ├── pom.xml                              # 734 lines, 16 profiles, many dependencies
│   ├── settings.xml                         # Maven settings
│   ├── Jenkinsfile                          # CI/CD pipeline
│   ├── src/
│   │   ├── main/
│   │   │   ├── java/com/paytm/
│   │   │   │   ├── LocalConfig.java         # 90+ env config constants
│   │   │   │   ├── api/                     # API client classes (~50+)
│   │   │   │   ├── apphelpers/              # Helper classes (~25)
│   │   │   │   ├── appconstants/            # Constants, FF4J feature names
│   │   │   │   ├── base/test/               # PGPBaseTest
│   │   │   │   ├── conditions/              # Custom conditions
│   │   │   │   ├── configmanager/           # Config management
│   │   │   │   ├── core/                    # Core wrappers (PGJedisCluster)
│   │   │   │   ├── dto/                     # Data Transfer Objects
│   │   │   │   ├── exceptions/              # Custom exceptions
│   │   │   │   ├── listeners/               # 11 custom listeners
│   │   │   │   ├── pages/                   # Page objects
│   │   │   │   └── utils/                   # Utilities (FF4J, etc.)
│   │   │   └── resources/
│   │   │       ├── profiles/                # 16 environment profiles
│   │   │       │   └── {env}/
│   │   │       │       ├── localconfig.properties
│   │   │       │       ├── merchant.yaml
│   │   │       │       ├── users.csv
│   │   │       │       └── ...
│   │   │       ├── config/                  # Shared config
│   │   │       ├── api/request/             # JSON request templates
│   │   │       └── jars/                    # checksum.jar, EncryptDecrypt.jar
│   │   └── test/
│   │       ├── java/
│   │       │   ├── scripts/                 # 163+ test subdirectories, 660+ test classes
│   │       │   └── testListener/            # UpdateXmlListener
│   │       └── resources/
│   │           └── json-schemas/            # JSON schema validation files
│   └── testsuite/                           # ~1,763 TestNG XML suite files
│       ├── Healthcheck.xml
│       ├── dummy.xml
│       ├── smoke_suite/
│       ├── regression_suite/
│       ├── prechecks/
│       └── ...
│
└── payment-mocks/                           # Mock server (Spring Boot, independent)
    ├── pom.xml
    └── Dockerfile
```

---

*Generated on: March 26, 2026*
*Framework Version: parent-automation 3.2.11-SNAPSHOT*