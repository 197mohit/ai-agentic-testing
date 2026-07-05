# Skill: testcase-generation

Generate pgp_automation TestNG test cases from diff context.

## Inputs
- Changed files list
- API changes (from detect-api-change skill)
- Risk analysis output
- Existing test class list
- SERVICE memory

## MANDATORY before generating
1. Read QACopilot/configs/pgp-automation.mdc
2. Read PROJECT_CONTEXT.md sections 4 (Test Project) and 10 (Test Case Examples)
3. Read existing test classes for the service

## Test case template (strict format)
```
**Class:** com.paytm.pgpautomation.<module>.<ServiceName>Tests
**Method:** test<WhatIsBeingTested><Scenario>()
**Type:** API | UI | DB | E2E
**Priority:** P0 | P1 | P2
**Extends:** PGPBaseTest
**Precondition:** [user type, test data, config properties needed]
**Steps:**
  1. ...
  2. ...
**Request:** [API endpoint + method + key payload fields]
**Assertion:** assertThat(response.getStatusCode()).isEqualTo(200) | exact assertion
**Data Dependency:** [localconfig properties, CSV file, test user label]
```

## Module mapping
- checkout flows → com.paytm.pgpautomation.checkout
- UPI flows → com.paytm.pgpautomation.upi
- card flows → com.paytm.pgpautomation.card
- merchant APIs → com.paytm.pgpautomation.merchant
- refund flows → com.paytm.pgpautomation.refund
- EMI flows → com.paytm.pgpautomation.emi

## Rules
- Never use generic names like `testMethod1()`
- Each test must have exactly one assertion as primary verification
- Use RestAssured patterns from BaseApi/BaseApiV2
- Use @DataProvider for data-driven tests
- Mark smoke tests with @Test(groups = {"smoke"})
