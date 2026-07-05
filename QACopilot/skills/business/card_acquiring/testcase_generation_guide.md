# Test Case Generation Guide — Card Acquiring Domain

This guide teaches QACopilot how a **senior PG QA engineer thinks** when generating test cases for card acquiring / bank integration Jiras.

This is NOT an implementation guide. It is a **reasoning model** — how to derive scenarios, identify gaps, and think about risk.

---

## 1. Start with the State Machine, Not the Happy Path

A junior QA engineer starts with: *"What does the happy path look like?"*

A senior PG QA engineer starts with: *"What are all the states this transaction can reach, and under what conditions?"*

**States:** INITIATED → PENDING → SUCCESS / FAILURE

Before writing a single test, map every state transition:

- What creates SUCCESS? (S2S ESN match + amount match + bank success code)
- What creates FAILURE? (Explicit bank decline + S2S confirms)
- What creates PENDING? (S2S mismatch, timeout, exception, unknown code)
- What creates FAILED (not PENDING)? (Only: Bank Form timeout)

**The trick:** Every input that breaks a transition → one test scenario. Map the transitions first, tests follow automatically.

---

## 2. Derive Scenarios from Invariants

Each invariant in `payment_invariants.yaml` and `refund_invariants.yaml` is a **test family**, not a single test.

**How to read an invariant:**

```
Invariant: "S2S ESN must match"
→ Test 1: S2S returns correct ESN → SUCCESS (positive)
→ Test 2: S2S returns wrong ESN → PENDING (negative)
→ Test 3: S2S returns no ESN → PENDING (edge)
→ Test 4: S2S call times out → PENDING (timeout variant)
```

Every invariant has at least: 1 positive + 1 negative + 1 edge case (timeout/exception).

**Rule:** If your test plan has invariants but only positive tests, it is incomplete.

---

## 3. Deriving Negative Cases

**The inversion principle:** For every business rule, ask "what happens when this rule is violated?"

| Business Rule | Negative Case |
|---|---|
| ESN must match | Send transaction where S2S ESN ≠ PG ESN |
| Amount must match | Mock S2S returning ₹1 for ₹1000 order |
| Refund ≤ order value | Attempt ₹110 refund on ₹100 order |
| Pre-Auth only on supported banks | Route Pre-Auth to SBI |
| Non-Amex card → not AMEX gateway | Route Visa card to AMEX gateway |
| AXWD only for Native OTP | Route regular CC to AXWD |
| RuPay only to RuPay-live gateways | Route RuPay to HDFCADV |

**The output of each inversion is exactly one test scenario.**

For complex rules (like "cumulative refunds ≤ order"), generate boundary cases:
- Sum = order value → pass
- Sum = order value + ₹1 → fail
- First partial OK, second partial pushes over → second fails

---

## 4. Deriving Timeout Cases

**The call-type matrix approach:**

For each network call type, ask: "What state should the transaction be in if this call never responds?"

```
Bank Form call   → FAILED   (user never reached bank)
Auth call        → PENDING  (bank may have debited)
Capture call     → PENDING  (bank may have settled)
Status Query     → PENDING  (status still unknown)
Refund call      → PENDING  (bank may have refunded)
```

For each entry above, generate 3 test scenarios:
1. Connect timeout
2. Read timeout
3. Uncaught exception

That's 5 × 3 = **15 timeout scenarios minimum** for a complete timeout test plan.

**The critical test that most engineers miss:** Auth timeout → FAILED (wrong) vs Auth timeout → PENDING (correct). The wrong direction causes customer disputes. This must be in every regression suite.

---

## 5. Deriving S2S Mismatch Cases

S2S is the primary fraud defense. A test plan without S2S mismatch scenarios leaves the most important coverage gap.

**The mismatch matrix:**

For each field S2S verifies, generate:
1. Match → expected SUCCESS
2. Mismatch → expected PENDING

| S2S Field | Match Test | Mismatch Test |
|---|---|---|
| ESN (forward) | Correct ESN echoed → SUCCESS | Wrong ESN returned → PENDING |
| Amount (forward success) | Correct amount → SUCCESS | ₹1 returned for ₹1000 → PENDING |
| ESN (refund) | Correct refund ID → SUCCESS | Wrong ID → PENDING |
| Amount (partial refund) | ₹50 verified for ₹50 refund → SUCCESS | ₹100 returned for ₹50 refund → PENDING |

**The attack scenario test:** A single test case that simulates a realistic payment fraud attempt — attacker changes amount in redirect from ₹1000 to ₹1. S2S must catch this. This is one of the highest-value tests you can write.

---

## 6. Deriving Refund Edge Cases

Refunds have **3 axes** to explore:

**Axis 1 — Amount:**
- Full amount (= order)
- Partial (< order)
- Excess (> order) → must FAIL
- Cumulative excess (first OK, second pushes over) → second must FAIL

**Axis 2 — S2S State:**
- ESN match + amount match → SUCCESS
- ESN mismatch → PENDING
- Amount mismatch → PENDING (for partial: validate partial, not full)
- S2S timeout → PENDING

**Axis 3 — Call Outcome:**
- Explicit success → SUCCESS
- Non-success response (any) → PENDING
- Timeout → PENDING
- Exception → PENDING

**The often-missed test:** Partial refund where S2S validates the **full order amount** instead of the partial amount → this should be caught as a PENDING (S2S amount mismatch). Most engineers only test the happy path partial refund.

**Double refund test:** Call refund status API → verify it does NOT trigger a new refund at the bank. Bank-side should show exactly 1 refund record. This is lower-env only.

---

## 7. Deriving Reconciliation Cases

Reconciliation tests answer: *"Is the settlement record exactly right?"*

The key insight: recon tests are about **row counts and bidirectional matching**, not just "did it work."

**Row count tests:**
- Success txn → exactly 1 recon row (not 0, not 2)
- Failed txn → exactly 0 recon rows
- Pending txn → 0 rows until resolved
- Success refund → exactly 1 recon row

**Direction tests:**
- PG has success record but Bank MIS doesn't → recon break
- Bank MIS has record but PG doesn't → recon break

**The most common QA gap:** Testing only "recon happened" (count ≥ 1) instead of "recon happened exactly once" (count = 1). Double settlement is a serious financial error — count=2 is as bad as count=0.

**Rapid recon test:** After a success txn, rapid recon should catch any mismatch within minutes — not the next day. Test this in the controlled rollout phase.

---

## 8. Deriving Production Rollout Regression Cases

For each phase transition, the question is: *"What can go wrong in production that didn't go wrong in lower env?"*

**Phase 0 → Phase 1 (Controlled Rollout):**
- Recon works on production (different infra than lower env)
- Error code mapping is correct in production config
- Timeout values are correct in production
- Bank communication sent with go-live confirmation

**Phase 1 → Phase 2 (10% scale):**
- Recon runs on actual production traffic (not mocked)
- Multiple days of recon → consistent results
- Finance can verify settlement is correct

**Phase 2 → Phase 3 (Full scale):**
- Finance has explicitly signed off on Phase 2 recon
- Bank MIS has no orphan records across the 7-day window

**The regression test that matters here:** Don't just test that payment works. Test that the recon pipeline correctly handles the transactions. A "green payment funnel with broken recon" is worse than a delayed go-live.

---

## 9. Bank-Specific Scenario Derivation

When a Jira mentions a specific bank, **always load `bank_integration_risks.yaml`** for that bank before generating scenarios.

**The process:**
1. Identify bank from Jira (ICICI, HDFC, AXIS, SBI, BOB, Kotak, AMEX, RBL)
2. Load bank section from `bank_integration_risks.yaml`
3. For each `risk` in that section → one test scenario
4. For each `special_routing` → one routing guard test
5. Add universal invariants on top

**Example — Jira mentions ICICI MPGS extension:**
1. Bank = ICICI → load ICICI risks
2. Risk ICICI-R02: RuPay not live → test: RuPay card to ICIA must not succeed
3. Risk ICICI-R03: Pre-Auth only on ICCY/ICIA → test: Pre-Auth to ICICIDIRECT must be blocked
4. Risk ICICI-R01: ICIS incomplete → test: No txn should route to ICIS
5. Risk ICICI-R04: ISBI EMI-only → test: Regular txn to ISBI must be blocked
6. Add universal: S2S mismatch, timeout, refund edge cases

**Special case — AXWD:** Every AXIS Jira must include a routing guard test: *regular card txn must NOT reach AXWD.* This is easy to miss and is a CRITICAL defect if violated.

---

## 10. The Coverage Gap Check

After generating a test plan, cross-reference with `coverage_ontology.yaml`:

1. Find the applicable `coverage_rules` entry for your trigger (card acquirer Jira, refund Jira, ICICI Jira, etc.)
2. Check `minimum_required` list
3. Identify which items are missing from your plan
4. Add them

This is a mechanical check — do it before finalizing any test plan.

**Common gaps found by this check:**
- S2S mismatch scenarios (present in minimum_required but often missing in plans)
- Bank Form timeout → FAILED test (easy to forget, high value)
- Cumulative refund boundary (₹50 + ₹60 on ₹100 order)
- Status Query idempotency
- Recon row count (count=1, not just count≥1)

---

## 11. What Makes a Test Plan High-Quality

A **shallow test plan** looks like:
- Happy path success ✓
- Happy path refund ✓
- Invalid card negative case ✓

A **high-quality test plan** looks like:
- Happy path: S2S ESN + amount match → SUCCESS
- S2S ESN mismatch → PENDING
- S2S amount mismatch → PENDING
- Auth timeout → PENDING
- Bank Form timeout → FAILED
- Status Query resolves PENDING → SUCCESS
- Status Query resolves PENDING → FAILURE
- Bank decline code → FAILURE
- Unknown bank code → PENDING
- Refund happy path (full)
- Partial refund: correct S2S amount (partial, not full)
- Refund > order → FAIL
- Refund 1 (₹50) + Refund 2 (₹60) on ₹100 order → second FAIL
- Double refund via status check → no duplicate
- Callback tamper → S2S catches
- Recon: 1 row per success txn
- [Bank-specific scenarios from bank_integration_risks.yaml]

The difference is not the number of tests — it's the **coverage of the state machine and invariants**.

---

## 12. The Senior QA Mental Model — Summary

```
Step 1: Load state machine (transaction_lifecycle.yaml)
Step 2: Load applicable invariants (payment_invariants.yaml, refund_invariants.yaml)
Step 3: Load bank-specific risks (bank_integration_risks.yaml)
Step 4: For each invariant → derive (positive + negative + edge)
Step 5: For each network call → derive (connect timeout + read timeout + exception)
Step 6: For each refund axis (amount × S2S × call outcome) → derive scenarios
Step 7: Anti-patterns check (anti_patterns.yaml) — these become negative test cases
Step 8: Coverage gap check (coverage_ontology.yaml) — fill missing minimum_required
Step 9: Assign regression tier (regression_priority.yaml)
```

**The key mindset shift:** Every business rule is a potential test scenario. Every timeout is three test scenarios (connect, read, exception). Every S2S field is two test scenarios (match, mismatch). Every refund amount boundary is one test scenario (exact, +₹1 over).

A test plan is not done when you've covered the happy path. It's done when you've covered every state transition and every invariant.
