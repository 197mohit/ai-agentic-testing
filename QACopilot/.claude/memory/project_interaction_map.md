---
name: Project Interaction Map
description: How all pg_automation modules interact at build-time and runtime — dependency chain, execution flow, config flow, reporting pipeline
type: project
---

## 1. Dependency Chain (Build-time)

```
autumn  ──────────────────────────────────────────────┐
  └─ provides: framework JAR                           │
       (BaseTest, BaseApi, DriverManager,              │
        BasePage, DataReaderUtil, Report,              │
        DatabaseUtil, PropertyUtil, listeners)         │
                                                       │
payment-automation-util  ──────────────────────────── ┤
  └─ depends ON autumn                                 │
  └─ provides: additional shared utils JAR             │
                                                       ▼
pgp_automation  ◄── depends on BOTH autumn + utils
  └─ consumes everything above as Maven deps
  └─ adds: PGPBaseTest, LocalConfig, test scripts,
           API clients, helpers, suite XMLs
```

payment-mocks is **completely independent** — separate parent POM, separate Spring Boot app.

---

## 2. Runtime Interaction (What calls what during a test run)

```
Jenkins / Developer
        │
        ▼
  mvn test -DsuiteXmlFile=testsuite/X.xml -Pautomation
        │
        ▼
  Maven Surefire
  ├── Filters profile resources:
  │   src/main/resources/profiles/<env>/localconfig.properties → classpath
  ├── Attaches AspectJ agent (for Allure @Step)
  └── Launches TestNG with suite XML
        │
        ▼
  TestNG Engine
  ├── UpdateXmlListener → may inject LogCheckBash suite
  ├── ExecutionListener.onExecutionStart():
  │     ├── loads merchant.yaml → MERCHANT_MAP
  │     ├── loads users.csv → ResourceManager (user pool)
  │     ├── writes environment.properties
  │     ├── DELETE from saved card DB tables (DatabaseUtil)
  │     └── sets FF4J feature flags
  │
  └── For each test method:
        ├── BaseTest.@BeforeMethod → DriverManager sets up browser thread
        ├── PGPBaseTest.@BeforeMethod → error boundary
        │
        ├── TEST METHOD
        │     ├── LocalConfig → reads all env URLs, DB URLs, JWT keys
        │     ├── BaseApi → REST calls to Theia/Instaproxy/etc. using JSON templates
        │     ├── BasePage → Selenium UI interactions via DriverManager
        │     ├── DatabaseUtil → MySQL/Oracle queries for DB validation
        │     ├── Redis (Jedis) → SESSION/STATIC/TRANSACTIONAL clusters
        │     ├── report.info/step → MultiReport → Allure + ReportPortal simultaneously
        │     └── payment-mocks → acts as mock bank server over HTTP
        │
        ├── On failure:
        │     ├── AShot screenshot → attached to Allure + ReportPortal
        │     ├── FailureHandlingListener → WalletException/AuthException → SKIP
        │     └── RetryAnalyzer → up to 2 retries
        │
        └── @AfterMethod → release user from pool, reset driver state
```

---

## 3. payment-mocks' Role

```
payment-mocks (Spring Boot server)
    └── Runs as a standalone mock bank server
    └── pgp_automation tests hit it via HTTP at:
        LocalConfig.MOCK_HOST  (configured per env in localconfig.properties)
    └── Simulates bank callback responses, OTP flows, bank page redirects
    └── Built and deployed separately — NOT a Maven dependency of pgp_automation
```

---

## 4. Configuration Flow (Runtime)

```
JVM system properties (-D flags from Jenkins/Maven)
        │  (takes precedence)
        ▼
localconfig.properties  ←  filtered from profiles/<env>/ at build time
        │
        ▼
LocalConfig (static final class) → consumed by all test classes
ExecutionConfig (autumn)         → consumed by DriverManager, BaseTest
```

---

## 5. Reporting Flow

```
Test method calls report.info() / report.step()
        │
        ▼
MultiReport (Composite)
  ├──► AllureReport → AspectJ weaves @Step → allure-results/*.json
  │                   Screenshots → allure-results/*-attachment.png
  │                   → allure generate → HTML dashboard
  │
  └──► PortalReport → REST API calls to ReportPortal server
                       → Launch / test items with logs and attachments
```

---

## 6. Test Inheritance Chain

```
BaseTest (autumn)
    ↑
PGPBaseTest (pgp_automation)
    ↑
Actual Test Classes (e.g., HealthCheck, ResponseUrlValidation)
```

**Why:** Captured from full PROJECT_CONTEXT.md read on 2026-04-01 and verified against CLAUDE.md. Reflects actual module structure, Maven profiles, and TestNG lifecycle.

**How to apply:** Use this when planning new tests, understanding execution order, debugging failures, or tracing config/reporting issues.
