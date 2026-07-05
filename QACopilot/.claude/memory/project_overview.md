---
name: PG Automation Project Overview
description: Payment Gateway test automation framework - Java/Maven/TestNG multi-module project for Paytm PG ecosystem
type: project
---

pg_automation is a multi-module Payment Gateway test automation framework for Paytm's PG ecosystem.

**Modules:**
- **autumn/** — Core framework library (driver mgmt, config, base test classes, page objects, API framework, reporting). Artifact: `com.paytm.autumn:autumn`
- **payment-automation-util/** — Shared utilities library. Artifact: `com.paytm.utils:utils`
- **pgp_automation/** — Main test project (API tests, UI tests, DB validation, e2e payment flows). Depends on autumn + utils
- **payment-mocks/** — Spring Boot mock server (independent)

**Tech stack:** Java 11, Maven, TestNG, Rest Assured, Selenium 4, Allure/ReportNG/ReportPortal, Jenkins CI/CD, MySQL/Oracle, Redis, Kafka, MongoDB, Elasticsearch, FF4J

**Dependency chain:** autumn → payment-automation-util → pgp_automation

**Why:** Understanding the module structure and dependency chain is essential for knowing where to make changes and how builds propagate.

**How to apply:** When modifying framework code (autumn), consider downstream impact on utils and pgp_automation. Test changes should go in pgp_automation. Utility/helper code goes in payment-automation-util.
