---
name: Test Generation Protocol — pgp-automation.mdc
description: Before writing any test case, read pgp-automation.mdc as single source of truth. No improvisation, no generic patterns.
type: feedback
---

Before writing ANY test case, helper, API class, or page object in pgp_automation:

## Step 1 — Re-read the .mdc file
Path: `/Users/mohitkhare/pg_automation/pgp_automation/.cursor/rules/pgp-automation.mdc`
Treat it as the SINGLE SOURCE OF TRUTH for all code generation.

## Step 2 — Follow these patterns EXACTLY

### Test class
- Extends `PGPBaseTest`
- Uses `ThreadLocal<SoftAssertion>` for assertions
- Uses `userManager.getForWrite(Label.X)` for user acquisition
- Uses `OrderFactory.getOrderDTO(merchant, user, amount)` for order creation
- Annotations: `@Test(description=...)`, `@Owner(...)`, `@Feature("JIRA_TICKET")`
- Method names follow existing style: e.g. `PGP_successfulPtmX2pressCC(MerchantType merchant)`

### Assertions
- Prefer `SoftAssertion` over hard assertions for multiple validations
- Call `softly.assertAll()` at end
- Use `softly.assertThat(actual).as("field description").isEqualTo(expected)`

### API classes
- ALWAYS search for existing API class before creating a new one
- Extend existing if suitable; only create new if no existing class covers the endpoint
- Extends `BaseApi`, uses `LocalConfig.*` for URIs, `PGPHelpers.TraceIdGenerator()` for trace header

### Page objects
- Extends `BasePage`, constructor calls `super("Page Display Name")`
- Element methods return typed element wrappers: `Button`, `TextBox`, etc.
- Validate with `softly` not hard assertions

### Suite XML
- Local testing: `testsuite/temp/<JIRA_ID>.xml`
- Regression: add to `testsuite/Passed_Suites/` XMLs
- Structure: `<suite parallel="methods" thread-count="10">`

### Logging
- Use `Reporter.report.info/error/pass()` — NEVER `System.out.println()`

### Waits
- Use existing `Wait` strategies — NEVER `Thread.sleep()`

### Class creation
- Check if existing test class exists first → ask user: add to existing or create new?
- If new, ask user for class name

## What NOT to do
- Do NOT hardcode values — use Constants/LocalConfig
- Do NOT create duplicate API classes
- Do NOT modify existing test cases unless explicitly asked
- Do NOT use generic Selenium/TestNG patterns not in .mdc
- Do NOT invent structure — if .mdc doesn't define it, ask the user

## Validation before returning code
- Cross-check every generated class/method against .mdc
- If ANY deviation exists → fix it
- If something is unclear → ASK, do not assume

**Why:** User explicitly defined this as a non-negotiable protocol. Consistency over any perceived improvement.

**How to apply:** Every test case, API class, page object, helper, or suite XML generation — no exceptions.
