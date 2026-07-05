# Test Case Generation Guide — ICICI Quick Checkout NB

How a senior PG QA engineer thinks when generating test cases for ICICI QC NB Jiras.

This is NOT an implementation guide. It is a **reasoning model** — how to derive scenarios before writing a single line of code.

---

## 1. Understand the Asymmetry First — Everything Else Follows

The single most important thing to internalize about QC NB:

**OTP on Bank Page and OTP on Merchant Page behave DIFFERENTLY when QC is invalid/disabled.**

```
Condition: QC disabled / merchant not enabled / invalid params

OTP on Bank Page   → SILENT fallback to normal NB (no error, user sees normal auth)
OTP on Merchant Page → EXPLICIT ERROR returned (payment blocked, no fallback)
```

Before writing any test plan, ask: *"Which OTP mode does this Jira touch?"*

If it touches both: generate test pairs — one scenario per mode per condition.  
If it touches one: still think about whether the other mode is affected.

**Why this matters:** A developer who only tests one mode may implement the wrong logic for the other. The most common production incident from QC NB is a merchant receiving errors when QC is disabled on Bank Page — because someone coded "QC disabled = error" globally.

---

## 2. The Registration State Machine

QC has two states: `NOT_REGISTERED` and `REGISTERED`. Derive scenarios from state transitions.

```
NOT_REGISTERED + QC=Y + REG=N + valid params → payment runs + attempt registration
  → Success: REGISTERED (QCSTATUS=Y, FEDID+TOKEN in response)
  → Failure: NOT_REGISTERED (QCSTATUS=N, FEDID+TOKEN ABSENT)

REGISTERED + QC=Y + REG=Y + FEDID + TOKEN
  → Valid: QC payment page shown directly (bank page) OR OTP generated (merchant page)
  → Invalid FEDID/TOKEN: bank page = silent fallback; merchant page = error
```

**What to derive:**
- 1 test per terminal state (success, failure)
- 1 test per transition condition (invalid FEDID, invalid TOKEN, QC=N, REG=wrong)
- 1 test verifying what's ABSENT in failure (FEDID, TOKEN must not be in failed registration response)

The "FEDID absent on failed registration" test is the most commonly missing one.

---

## 3. Deriving Fallback Scenarios — The Systematic Way

For each disable condition, generate a test pair:

| Condition | Bank Page Expected | Merchant Page Expected |
|---|---|---|
| QC disabled by bank | Normal NB proceeds | Explicit error |
| QC disabled by customer | Normal NB proceeds | Explicit error |
| Merchant not enabled | Normal NB proceeds | Explicit error |
| SPID missing | Normal NB proceeds | Explicit error |
| FEDID invalid (subsequent) | Normal auth screen | Explicit error |
| Required field missing | Normal NB proceeds | Explicit error |

**6 conditions × 2 modes = 12 scenarios minimum for fallback coverage.**

Most test plans have 2-3. A complete plan has all 12.

**How to assert "silent fallback":**
- Normal NB response received (PAID=Y or normal txn fields)
- NO QCSTATUS error field indicating QC failure
- NO error code specific to QC
- User would see normal bank login page (if UI test)

**How to assert "explicit error":**
- STATUS=FAILED OR error message present
- Payment NOT processed
- Merchant receives error response

---

## 4. The Two-Step OTP Merchant Page — State Dependency

QCO → QCP has a hard state dependency: TRANID from step 1 is required in step 2.

**Derive these scenarios:**

```
QCO happy path → TRANID captured → QCP with captured TRANID → BID received
QCO happy path → QCP with WRONG TRANID → FAILED
QCO happy path → QCP with NO TRANID → FAILED
QCO timeout/error → QCP attempted anyway → FAILED (no valid TRANID)
QCO → TRANID captured → QCP with expired/reused TRANID → FAILED
```

**The most missed test:** QCP with hardcoded/random TRANID — this tests whether the system validates TRANID properly. If it doesn't, any TRANID would work — which is a security hole.

---

## 5. Deriving Security Test Cases

Three security invariants must be tested in every QC flow:

**FEDID not in logs:**
- After registration → grep logs for FEDID value → must NOT be found
- After subsequent payment → grep logs → FEDID absent

**FEDID/TOKEN from Verify URL, not callback:**
- Registration completes → Verify URL called → FEDID captured from verify response
- FEDID from callback NOT used directly in subsequent transaction

**Service after verify only:**
- Payment callback received → verify URL called before service provided
- If verify returns QCSTATUS=N → service NOT provided

These aren't optional. The document explicitly mandates the last two.

---

## 6. Deriving Parameter-Level Negative Cases

For each mandatory parameter, ask: *"What happens when this is missing, invalid, or out of range?"*

Per-mode behavior matters:
- Missing SPID: bank page = silent fallback; merchant page = error
- Missing FEDID in subsequent: bank page = silent fallback; merchant page = error
- Invalid TRANID: always failure (only in QCP)
- Wrong OTP: always failure

**Length boundary tests:**
- FEDID > 20 chars → validation error
- TOKEN > 20 chars → validation error
- OTP > 6 chars → validation error
- PRN > 40 chars → validation error

**Format tests:**
- CRN = USD (not INR) → error
- AMT without decimal → validation
- Pmt_Date wrong format in verify URL

**The CG flag test (often missed):**
- CG=Y → assert BID present in response
- CG=N → assert BID absent in response

---

## 7. Deriving QCSTATUS Test Cases

QCSTATUS appears in multiple places and has different implications:

**In registration response:**
- QCSTATUS=Y → assert FEDID present + TOKEN present
- QCSTATUS=N → assert FEDID absent + TOKEN absent

**In subsequent OTP bank page response:**
- QCSTATUS=Y → QC flow was used
- QCSTATUS=N → payment happened but QC failed/wasn't used

**In Verify URL response:**
- QCSTATUS=Y + FEDID + TOKEN present → registration confirmed
- QCSTATUS=N → FEDID + TOKEN must be absent from verify response too

**The key test:** Not just "was QCSTATUS=Y?" but also "when QCSTATUS=N, are FEDID and TOKEN absent?" — this is the security-critical assertion.

---

## 8. How to Think About Regression for QC NB

When a Jira changes QC NB behavior, ask:

1. **Which OTP mode is affected?** Both need to be regression-tested.
2. **Does it affect registration?** Re-run QCSTATUS=Y + N scenarios.
3. **Does it touch SPID logic?** Re-run SPID missing scenarios per mode.
4. **Does it touch FEDID/TOKEN handling?** Security tests must run.
5. **Is verification URL logic changed?** Verify URL mandatory tests must run.

**The tier-0 regression always includes:**
- Fallback asymmetry pair (one trigger, both modes)
- FEDID absent on failed registration
- FEDID not in logs
- Verify URL called after registration

These 4 can never be skipped regardless of what changed.

---

## 9. Coverage Gap Check — Before Finalizing Test Plan

After generating scenarios, cross-reference `coverage_ontology.yaml`:

1. Find applicable `coverage_rules` entry
2. Check `minimum_required` list
3. For each item not in your plan → add it

**Common gaps:**
- `fedid_token_absent_on_failure` — most engineers test success, not failure with absent fields
- `fallback_asymmetry` pair — often only one mode tested
- `verify_called_after_registration` — assumed, not actually tested
- `missing_spid_explicit_error` on merchant page — SPID testing often done only for registration

---

## 10. The Senior QA Mental Model — Summary

```
Step 1: Which OTP mode does this Jira touch? (bank page / merchant page / both)
Step 2: Load fallback_rules.yaml → for each condition → test pair (bank + merchant)
Step 3: Load payment_invariants.yaml → FEDID absent on failure, SPID mandatory, QCSTATUS checks
Step 4: For 2-step flow → derive state dependency tests (TRANID source, wrong TRANID)
Step 5: Security → FEDID not in logs + FEDID from verify not callback
Step 6: Parameter boundaries → missing mandatory, wrong format, out of range
Step 7: Anti-patterns check → none of these in generated tests or code
Step 8: Coverage gap check → coverage_ontology.yaml minimum_required
```

**The mindset shift:** QC NB testing is not just "does QC payment work?" It's "does the system correctly handle every mode × condition combination, protect sensitive fields, and maintain state correctly across a two-step flow?"

A test plan is complete when:
- Every disable condition tested per mode (not just one mode)
- FEDID/TOKEN presence tested for both Y and N QCSTATUS
- TRANID state dependency tested
- Security assertions included
- Verify URL flow tested
