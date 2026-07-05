# Business Flows: {SERVICE_NAME}

**Purpose:** Defines the core business flows for this service in test terms.
The context-test-agent uses this to understand WHAT to test before generating test specs.

---

## Service Overview

TODO: 2-3 sentence description of what this service does in the PG ecosystem.

---

## Core Flows

### Flow 1: {FLOW_NAME} (Happy Path)

**Preconditions:**
- (What must exist in DB/env before this test)

**Steps:**
1. Step one
2. Step two
3. Step three

**Expected outcome:**
- API returns X
- DB state changes to Y

**Test type:** API / E2E / DB
**Priority:** P0 / P1 / P2

---

### Flow 2: {FLOW_NAME} (Failure Path)

**Preconditions:**
- (Setup for negative case)

**Steps:**
1. Send invalid / missing input

**Expected outcome:**
- HTTP 200 with failure body (or 4xx — verify for this service)
- Error code present and non-null

---

## State Machine (for stateful services)

```
STATE_A  ──[trigger]──►  STATE_B  ──[trigger]──►  STATE_C
                                  └──[failure]──►  STATE_ERROR
```

TODO: Fill in service-specific states and transitions.

---

## DB Tables Relevant to This Service

| Table | Purpose | When to query |
|-------|---------|---------------|
| TODO  | TODO    | TODO          |

---

## Config / Feature Flag Dependencies

- `localconfig.properties` keys needed: TODO
- FF4J flags to check: TODO

---

## Known Edge Cases

1. TODO: Edge case description and expected behavior
2. TODO

---

## Regression Risk Areas

- TODO: Which existing tests are most likely to break if this service changes
