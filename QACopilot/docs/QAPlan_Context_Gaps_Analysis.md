# QA Plan Context — Missing Gaps Analysis

**Purpose:** Identify kya context currently QA plan prompt mein NAHI hai, jisse LLM ko better aur accurate test specs generate karne mein help mile jo scaffold tak cleanly jaayein.

**Files analyzed:**
- `platform/qacopilot/core/prompt_builder.py`
- `platform/qacopilot/agents/context_test_agent.py`
- `platform/qacopilot/core/context_loader.py`

---

## Current QA Plan Prompt — Kya Hai Abhi

**Refreshed 2026-06-29** — the list below was stale (8 sections, predating the gap fixes). Actual order is taken directly from `PromptBuilder.build()` (`prompt_builder.py:312-325`) — 14 sections, in this order:

```
1.  Cookbook + Flows              (service-specific API patterns)
2.  Provider Packs                (HDFC/ICICI/AXIS behavior — agar detect ho)
3.  Provider KIL Quirks           (knowledge/providers/ mandatory assertions — Phase 6)
4.  Service Memory                (Known Good [compacted] + Known Bad patterns)
5.  Business Invariants           (P0/P1 rules — agar business_invariants.yaml ho)
6.  Payment Mode Assertions       (GAP 2 — P0 obligations from knowledge/business/*.yaml)
7.  MerchantType Guide            (GAP 3 — generic scenario→enum guide)
8.  Cookbook MerchantTypes        (GAP 3 — service-specific enums mined from cookbook)
9.  Golden Test Patterns          (GAP 1 — top 2 behavioral YAMLs matched by domain)
10. Design Doc Section            (business requirements from PRD/HLD/LLD/SA)
11. Diff Section                  (Jira ticket + Git diff + existing coverage)
12. Change Context                (PR title/description/reviewer comments — agar PR available)
13. Output Format                 (7-section required output + coverage gaps)
14. Generation Constraints        (forbidden symbols, compile rules)
```

**Token Budgets (current, from `_BUDGETS` in `prompt_builder.py`):**

| Section | Budget | Note |
|---|---|---|
| cookbook | None (no truncation) | Large cookbook = context overflow risk |
| provider | 1200 tokens | |
| provider_kil | 400 tokens | Phase 6 — provider quirks |
| memory | 1500 tokens | |
| invariants | None (no truncation) | |
| payment_mode | 600 tokens | GAP 2 |
| merchant_type_guide | 900 tokens | GAP 3 — 25-row fallback needs ~847 tok |
| cookbook_merchant_types | 300 tokens | GAP 3 — service-specific enums |
| golden_patterns | 800 tokens | GAP 1 |
| diff | 10,000 tokens | Raised from 4000 |
| constraints | None | |

---

## Gap Analysis — Kya Missing Hai

---

### GAP 1 — Golden Test Behavioral Patterns (CRITICAL)

**Problem:**
QA plan mein koi reference nahi hai ki "is domain ke liye ek achha test kaisa dikhta hai." LLM free-form sochta hai — aur yahi hallucination ka source hai.

**Example:**
- Ticket: "Fix refund routing for UPI"
- LLM generates spec: "Assert STATUS = TXN_SUCCESS after refund"
- Missing: LLM ko nahi pata ki refund test mein **dono** steps mandatory hain — `initiateRefundRequest` + `getRefundStatus` both. Sirf ek hoga toh incomplete test.

**What should be injected:**
Phase 3 ke approved Golden Tests ke behavioral YAMLs. Top 1-2 matching patterns:

```yaml
# Example injection for Refund domain:
GOLDEN PATTERN (GT-019 — Refund domain):
  Scenario: Async refund with status verification
  Mandatory steps:
    1. Complete payment (TxnStatus.executeUntilNotPending)
    2. initiateRefundRequest(mid, key, orderId, orderId, amount, txnId, "")
    3. getRefundStatus(mid, key, orderId, true).validateSuccessRefund().assertAll()
  Key insight: Never assert refund success from initiateRefundRequest alone
  Provider note: For UPI — refund destination may be VPA, assert it
```

**Current state:** Zero golden test context in QA plan.
**After Phase 3:** 23 behavioral YAMLs available (`knowledge/golden_tests/behavioral/GT-*.yaml`, verified 2026-06-29) — inject top 2 matching ones.

---

### GAP 2 — Assertion Strategy per Payment Mode (CRITICAL)

**Problem:**
LLM ko nahi pata ki CC payment test mein kaun kaun se fields assert karne chahiye. Woh typically sirf `STATUS` assert karta hai.

**What a senior QA engineer knows (not in prompt):**

| Payment Mode | Must Assert (all P0) |
|---|---|
| CC/DC | STATUS + TXNID + BANKNAME + RESPCODE + CHECKSUM |
| NB | STATUS + TXNID + BANKNAME (bank-specific) |
| UPI | STATUS + TXNID + executeUntilNotPending() mandatory |
| Refund | initiateRefund + getRefundStatus both |
| Callback S2S | CHECKSUMHASH validate + ORDERID = ESN (not orderId) |

**What's injected now:** `business_invariants.yaml` per service — but this only exists for a few services and doesn't cover the domain-wide assertion rules.

**What should be injected:**
Phase 4 ke `knowledge/business/` YAML files — per-domain assertion obligations.

```yaml
# Example: what should be in prompt for CC ticket
ASSERTION OBLIGATIONS — Card Acquiring (P0):
  - STATUS must equal TXN_SUCCESS
  - TXNID must be non-empty (ValidationType.NON_EMPTY)
  - BANKNAME must be asserted specifically (not just non-empty)
  - CHECKSUM must be validated via validateCheckSum(merchantKey)
  - Use AssertAll() — capital A (not assertAll())
```

**Current state:** Not in any prompt section.

---

### GAP 3 — MerchantType Guidance for Scenario (HIGH) — ✅ IMPLEMENTED (2026-06-15)

**Problem (original):**
QA plan spec mein `Precondition: PGOnly merchant` likha hota hai. Scaffold ko nahi pata ki exact `Constants.MerchantType.X` use karna hai.

**Result:** Scaffold guesses wrong merchant type → test generates with wrong MerchantType → `MerchantType.PGOnly_PG2` ke bajaaye `MerchantType.PGOnly` use ho jaata hai → runtime failure (different config).

**What was actually implemented** (3-layer fix — full detail in `MIDSolution_handoff.md`):

1. **Guide filtering by keyword + provider** (`_merchant_type_section()`):
   - Existing keyword filter (`match_keywords` per scenario) — already present
   - **NEW:** provider-family filter — when `detect_providers()` returns `cc`/`icici_nb`/`hdfc_nb`, scenarios with an incompatible `payment_family` (upi/wallet/etc.) are excluded
   - Result verified: CC ticket → 2 rows (down from 25); ICICI NB PCF ticket → 3 rows

2. **Cookbook-confirmed enums** (`_cookbook_merchant_types_section()` — new method, new section):
   - Regex-extracts every `Constants.MerchantType.X` from the service's full cookbook (not the keyword-filtered one — see deviation note in MIDSolution_handoff.md)
   - Surfaces enums the generic guide never had: `upi-psp-processor` → 10 enums (`AXIS_BANK_SQR`, `YES_BANK_SQR`, `UPILITE`, ...), `pcf` → 5 PCF variants
   - **Fix 3 (2026-07-01):** one of those 10 (`MDR_FEE_ON_UPI_SUBTYPE`) was *also* already being printed by `_merchant_type_section()` above (it's present in `merchant_type_guide.yaml`'s filtered scenario rows) — same enum shown twice in one prompt, pure token waste. `_merchant_type_section()` now records what it printed in `self._merchant_types_shown`, and `_cookbook_merchant_types_section()` (called right after it) excludes those before listing — verified against live `upi-psp-processor` cookbook data: output dropped from 10 to 9 enums, the 9 unique ones unaffected.

3. **Golden-test enum gap sync** (YAML data fix, not code):
   - 6 enums used in approved golden tests had zero guide entry (`QR_Subscription_Merchant`, `CONVENIENCE_AND_PLATFORM_FEE_ON_UPI_SUBTYPE`, `UPI_VOUCHER_ENABLED_MID`, `UPIPPI_WALLET_ENABLED_MID`, `SIMPLIFIED_OFFERS`, `DLF_PEON_MERCHANT`) — all added with derived `match_keywords`

**Files changed:** `platform/qacopilot/core/prompt_builder.py`, `knowledge/framework/merchant_type_guide.yaml`. `context_loader.py` not touched (Step 3 / mining `pgp_automation` test files was deprioritized — cookbook already covers ~80% of the same signal at half the cost).

**Not done:** Cross-checking real `pgp_automation` test usage as ground truth (would catch cases where the cookbook itself is stale). Revisit only if a specific service's generated tests keep using a wrong enum despite Steps 1+2.

---

### GAP 4 — Test Method Naming Convention (HIGH) — 🟡 PARTIAL (verified 2026-06-29)

**What exists now:** `_golden_patterns_section()` injects approved golden-test `Class.method` examples and instructs the LLM *"Match the method naming style shown below for new test methods in Section 5"* (`prompt_builder.py:921`). This gives soft, example-driven naming guidance.

**Still missing:** the explicit hard rules block (action-verb + paymentMode + scenario + gateway, with ✅/❌ examples) inside `_OUTPUT_FORMAT`. No `METHOD NAMING RULES` section exists in the output format yet.

**Problem:**
QA plan Section 5 mein LLM method name likhta hai `testSuccessPayment()` — lekin framework convention hai `validateSuccessPGOnlyCCTransactionWithHDFCGateway()`.

Scaffold ko parse karna padta hai method names — vague names se test description bhi vague hoti hai.

**What should be injected in output_format:**
```
METHOD NAMING RULES (mandatory):
  - Start with action verb: validate / verify / test / check
  - Include: paymentMode + scenario + gateway (if provider-specific)
  - Examples:
      ✅ validateSuccessPGOnlyCCWithHDFCGateway
      ✅ verifyRefundFailureOnFailedTransaction
      ✅ testPendingStateHandlingForUPICollect
      ❌ testPayment
      ❌ successTest
      ❌ validateFlow1
```

---

### GAP 5 — Provider Detection is Too Loose (MEDIUM) — ✅ DONE for the QA-plan path, with a caveat (corrected 2026-07-01)

**Correction (2026-07-01):** the 2026-06-29 correction below was itself incomplete. It verified that `build()` *called* `_prod_java_diff_corpus()` with the right shape of code, but did not trace the runtime value of `self._mine_changed` at that call site. The actual bug: `prompt_builder.py:288` called `detect_providers()` with `self._mine_changed` *before* that attribute was assigned (the assignment was at the old `:300`, after the call — `__init__` only sets it to `[]`). Since every `PromptBuilder` is freshly constructed per call (confirmed at all 3 call sites — no instance reuse), `self._mine_changed` was always `[]` at the call, so `_prod_java_diff_corpus()` (`prompt_builder.py:137-138`: returns the diff unchanged when `changed_files` is empty) silently passed the **full, unscoped diff** to `detect_providers()`. The prod-Java-only scoping described below was a no-op on the `build()` path — it only ever worked on `build_retrieval_grounded_prompt()`, which already had the assignment in the correct order (`:375-376` before `:383`). **Fixed:** moved the `self._mine_diff`/`self._mine_changed` assignment above the `detect_providers()` call in `build()` (now `prompt_builder.py:285-300`), mirroring the already-correct order in the retrieval-grounded path. Verified directly: a diff touching only a `*Test.java` file now correctly yields an empty `_prod_java_diff_corpus()` result, where before the fix it leaked the test file's content into provider detection. No test suite exists for this path (checked `platform/tests/*.py` — zero hits), so this had no regression-test coverage either way.

**Correction (2026-06-29, superseded by the 2026-07-01 correction above):** this gap was previously marked "🟡 PARTIAL" with the note that file-scoped detection was still missing. That was wrong — re-reading the actual call sites shows the file-scoped fix is already in place where it matters for QA plan generation.

**What's actually implemented:**
- `_prod_java_diff_corpus()` (`prompt_builder.py:130`) strips a diff down to **production `.java` file hunks only** — test files, config, and XML are excluded — before it's used for provider detection.
- Both prompt-assembly entry points pass this filtered corpus to `detect_providers()`, with an explicit `# GAP 5:` comment marking the fix:
  - `PromptBuilder.build()` — `prompt_builder.py:288`
  - `PromptBuilder.build_retrieval_grounded_prompt()` — `prompt_builder.py:383`
- Both call sites also pass `issue_description=""` — Jira description is **fully excluded**, not just de-prioritized.
- `detect_providers()` itself (`skills/provider_matcher.py:38`) additionally adds a `min_keyword_hits` threshold and same-family arbitration (strongest candidate survives) — these apply regardless of caller.

**Caveat — the fix lives in the caller, not the function:** `detect_providers()`'s own docstring still advertises a generic "summary + description + diff" corpus, and its *other* caller (`test_impl_agent.py:488` and `:693`, used during scaffold/test-impl, not QA planning) passes a test-case-derived corpus with no file-scoping at all. So the production-Java-only guarantee is specific to the QA-plan prompt path documented in this file — it is not a property of `detect_providers()` itself. Anyone calling that function from a new site should not assume file-scoping is automatic.

**Problem (original, now fixed for the QA-plan path):**
`detect_providers()` used to fire jab HDFC/ICICI word kahi bhi (Jira description, comment, diff) mile. False positive = 1200 token provider pack load ho jaata hai unnecessarily.

**Example (historical — this scenario is now prevented for QA-plan generation):**
- Ticket: "Fix merchant config for subscription payments"
- Jira description mentions: "HDFC EMI was tested and passed"
- Old result: HDFC provider pack loaded — 1200 tokens wasted
- Actual diff: Subscription service changes — HDFC not relevant
- **Current behavior:** `issue_description` is excluded entirely from the QA-plan corpus, so this exact false positive can no longer happen via that path.

**What changed (implemented, not proposed):**
```python
# Was (too broad):
detect_providers(issue_summary + issue_description + full_diff + labels + components)

# Is now, at both QA-plan call sites (prompt_builder.py:288, :383):
detect_providers(
    service=service,
    issue_summary=issue.summary,
    issue_description="",                                            # excluded
    diff_text=_prod_java_diff_corpus(full_diff, changed_files),       # prod .java hunks only
    labels=..., components=...,                                       # accepted but unused inside detect_providers()
)
```

**Savings:** the 1200-token false-positive case described above is closed for QA plan generation. Not measured/re-benchmarked against the original "~30% of tickets" estimate — that number predates this fix and hasn't been re-validated.

---

### GAP 6 — Memory Section: Known Good Waste (MEDIUM) — ✅ IMPLEMENTED, with a different fix than proposed (2026-06-15)

**Problem (original):**
Memory section (1500 token budget) has:
- `## Known Good Patterns` (code-level patterns for scaffold)
- `## Known Bad Patterns` (what to avoid — relevant for QA plan)
- `## Service Context` (domain context — relevant)

**Issue:** "Known Good Patterns" are scaffold-level detail (exact Java code). In QA planning phase, they're noise. They consume ~500-700 tokens of the 1500 budget — leaving less room for "Known Bad Patterns" which are actually useful.

**What the original gap proposed:** Strip `Known Good Patterns` entirely from QA plan, keep only in scaffold's `impl_prompt_prefix.py`.

**What was actually found and implemented instead:**
Reading the real memory files (`insta.md`, `upi-psp-processor.md`, `merchant-status.md`) showed Known Good bullets are **not raw Java code** — they're prose descriptions with inline class/method names (e.g. `StaticQrUpiPSPRequest.Builder pattern for UpiPspProcessor tests: build request with (mid, orderId, amount...)`). Stripping them entirely throws away genuinely useful service-specific signal (exact class names, assertion chains) that the QA plan benefits from. So instead of stripping:

1. **Compaction, not removal:** each Known Good bullet capped at 200 chars, whole section capped at 1200 chars (`_KNOWN_GOOD_BULLET_MAX_CHARS`, `_KNOWN_GOOD_BLOCK_MAX_CHARS` in `prompt_builder.py`)
2. **Pinning (P1 fix):** bullets containing `MerchantType` or `OrderFactory.` are moved to the front before the cap is applied (`_order_known_good_lines()`), so a critical pattern late in the file still survives truncation
3. Existing `reorder_memory_sections()` priority order (Known Good → Known Bad → Open Observations) unchanged

**Verified:** `merchant-status.md`'s `OrderFactory.PGOnly(Constants.MerchantType.PGOnly, ...)` bullet survives compaction at its real position (#3) and would also survive if moved deeper (tested synthetically at position #12 — pin kept it first). `upi-psp-processor.md` and `insta.md` have no `MerchantType`/`OrderFactory.` bullets in Known Good, so pinning is a no-op there — all 6/10 bullets that fit the 1200-char cap are simply the first ones in file order (already correctly prioritized by whoever wrote the memory file).

**Known limitation:** pin markers are hardcoded to 2 strings (`MerchantType`, `OrderFactory.`) — works for `merchant-status` only today. A `[P0]`-tag convention in memory files, or corpus-aware bullet scoring, were considered as more general alternatives but not implemented (see chat transcript 2026-06-15 for the 3-option tradeoff discussion).

**Savings:** Known Good no longer fully stripped (signal preserved) but capped at ~300 tokens instead of the previous 500-700 — net token savings achieved without losing the service-specific class/method names.

---

### GAP 7 — Existing Coverage: File Paths Only (MEDIUM) — ✅ IMPLEMENTED (verified 2026-06-29)

**What was implemented:** `_scan_existing_tests()` (`context_test_agent.py:305`) now emits, per matched file, the `@Test` method names (`→ method1, method2, …` via `_extract_test_method_names`) **and** their descriptions (`Covers: "..."` via `_extract_test_descriptions`, capped at 5/file). The `→ methods` line is also reused by `_detect_simple_duplicates()` for keyword overlap detection. Explicit `# GAP 7` comments mark the change.

**Original problem (now solved):**
`existing_coverage = _scan_existing_tests(service)` previously returned only file paths:
```
scripts/Refund.java
scripts/RefundAsync.java
scripts/RefundStatusV1.java
```

LLM sirf file names dekhta hai — kaunsa scenario already covered hai ye nahi pata. Result: LLM may suggest `successfulPGOnlyDCRefund` as a new test case — which ALREADY EXISTS in `Refund.java`.

**What should be injected:**
File paths nahi — **method names + @Test descriptions**:
```
### EXISTING COVERAGE
scripts.Refund:
  - successfulPGOnlyCCRefund   "Verify successful CC refund with whole number amount"
  - successfulPGOnlyDCRefund   "Verify DC refund with decimal amount"
  - verifyRefundFailureOfFailedPGOnlyTxn  "Refund on failed txn → INVALID_REFUND_REQUEST"
```

Isse LLM precisely jaanta hai ki kya covered hai — aur duplicate suggest nahi karta.

**Current state:** ✅ Method names + descriptions now injected (see implementation note above).

---

### GAP 8 — No API Existence Check in Output Format (MEDIUM) — ✅ IMPLEMENTED (verified 2026-06-29)

**What was implemented:** `_build_valid_api_list(service)` (`context_test_agent.py:123`) builds a per-service verified class list (from the api index, with `_FALLBACK_VALID_API_LIST` if unavailable) and fills the `{VALID_API_LIST}` placeholder **inside Section 5's `API Under Test` field** of `_OUTPUT_FORMAT` (filled at runtime, `context_test_agent.py:763-765`). The field also carries an explicit `NEVER use: executePaymentFlow, validateResponse, User.getCreditCard, ms-pgp-model DTOs…` deny-list. So the valid-symbols guidance now sits at the point of writing the spec, not only in bottom-of-prompt constraints.

**Problem (original):**
QA plan Section 5 mein `API Under Test:` field hai. LLM wahan likhta hai:
```
API Under Test: executePaymentFlow, validateResponse, TxnStatus
```

`executePaymentFlow` exist nahi karta — it's a hallucination. But QA plan mein koi validation nahi hai. Scaffold is spec ko leke try karta hai — compile fail.

**What should be injected:**
```
API UNDER TEST — VALID SYMBOLS ONLY:
Only use class names from this verified list:
  TxnStatus, OrderFactory, PGPHelpers, BankResponseServiceAPI,
  CashierPage, CashierPageFactory, ResponsePage, GetPaymentStatus,
  SyncRefund, [service-specific API classes from api_surface.yaml]

DO NOT USE: executePaymentFlow, validateResponse, User.getCreditCard,
  any ms-pgp-model DTOs, any class not in the list above.
```

**Current state:** ✅ Valid-symbols list + deny-list now embedded directly in the Section 5 `API Under Test` field (see implementation note above), not only in bottom-of-prompt `GENERATION_CONSTRAINTS`.

---

### GAP 9 — Diff Includes Test File Changes (LOW)

**Problem:**
Diff section mein test file changes bhi aate hain:
```
Changed Files:
  src/main/java/com/paytm/api/RefundService.java   ← Production (relevant)
  src/test/java/scripts/RefundTest.java             ← Test file (not relevant for QA planning)
  src/main/resources/config.yaml                   ← Config (semi-relevant)
```

Test file changes consume diff tokens without adding QA planning value. They tell LLM "someone already added tests" but not what business logic changed.

**What should change:**
Test files (`*Test.java`, `*Tests.java`) ko diff section se filter karo QA plan mein.
Sirf production Java aur config files relevant hain.

**Savings:** 5-20% diff budget recovered (depends on PR).

---

### GAP 10 — No Regression Critical Flag on Coverage Gaps (LOW) — ✅ IMPLEMENTED (verified 2026-06-29)

**What was implemented:** `_format_coverage_gaps()` (`context_test_agent.py:467`) tags each gap by `business_importance` — `critical` gaps render as `[REGRESSION_CRITICAL]` and others use their importance label, with optional `[coverage_tags]` appended (explicit `# GAP 10` comment at :473). This block is prepended to `_OUTPUT_FORMAT` on the **ES-ON path**, via `coverage_graph.get_coverage_gaps()`.

**Precision note (added 2026-06-29):** the ES-OFF fallback does *not* use `_format_coverage_gaps()` or emit the literal `[REGRESSION_CRITICAL]` string. It's a structurally different function, `_get_yaml_coverage_gaps()` (`context_test_agent.py:505`), which matches `coverage_rules` triggers from `coverage_ontology.yaml` and emits `[REQUIRED]` tags for the matched minimum-required scenarios, plus a separate P0-dimension summary. Both paths achieve the same *goal* — surface priority gaps to the LLM — but with different tags and formats. The gap is correctly marked done because the ES-ON path (the documented/primary path) implements it exactly as described; just don't expect to grep generated prompts for `REGRESSION_CRITICAL` when ES is offline.

**Problem (original):**
Coverage gaps inject hote hain — lekin bina priority flag ke:
```
COVERAGE GAPS:
- Callback duplicate handling not tested
- Partial refund on split settlement not tested
- PENDING state timeout not tested
```

LLM inhe equally important maanta hai. But "PENDING state timeout" might have caused a production incident (regression critical) while "callback duplicate" is new coverage.

**What should be injected:**
```
COVERAGE GAPS:
  [REGRESSION_CRITICAL] PENDING state timeout → P0 (production incident 2026-03)
  [NEW_COVERAGE] Partial refund on split settlement → P1
  [NEW_COVERAGE] Callback duplicate handling → P2
```

---

## Context Drop — Root Causes

**Context drop = koi important section silently truncate ho jaata hai**

| Cause | Section | Impact |
|---|---|---|
| `cookbook: None` budget | Cookbook+Flows | Large cookbook (3000+ lines) dominate → other sections squeeze |
| `invariants: None` budget | Business Invariants | Large invariants YAML → no cap → overflow |
| False positive provider | Provider Pack | 1200 wasted tokens → memory + invariants get less budget |
| Memory: Known Good waste | Memory | 500-700 tokens on scaffold-only content |
| Diff 10K flat budget | Diff | Small PR (1 file) → 7K wasted; Large PR (20 files) → 10K not enough |

### Recommended Budget Changes

| Section | Current | Recommended | Reason |
|---|---|---|---|
| cookbook | None | 3000 tokens | Large cookbooks overflow; 3000 is enough for relevant patterns |
| invariants | None | 1000 tokens | compact YAML; 1000 sufficient |
| memory | 1500 | 1500 (but split) | Separate Known Bad (1200) from Known Good (scaffold only) |
| provider | 1200 | 1200 (conditional) | Only load if provider in changed files |
| diff | 10000 flat | Dynamic (1 file=3K, 5 files=6K, 10+ files=10K) | Right-size per PR |

---

## Token Budget Estimate — Current vs Optimized

| Section | Current (avg) | Optimized (avg) | Saved |
|---|---|---|---|
| Cookbook | 4000 tok | 2500 tok | 1500 |
| Provider | 800 tok | 400 tok (false positives removed) | 400 |
| Memory | 1500 tok | 900 tok (Known Bad only) | 600 |
| Invariants | 600 tok | 600 tok | 0 |
| Diff | 7000 tok | 5000 tok (dynamic sizing) | 2000 |
| **NEW: Golden Patterns** | 0 | 800 tok | -800 (investment) |
| **NEW: Assertion Strategy** | 0 | 600 tok | -600 (investment) |
| **NEW: MerchantType Guide** | 0 | 200 tok | -200 (investment) |
| Output format | 1000 tok | 1200 tok (naming convention added) | -200 |
| **Total** | ~15000 tok | ~11200 tok | **~3800 saved** |

**Net result:** 25% token reduction + 3 new high-value context sections added.

---

## What Each Gap Fixes in Scaffold Output

| Gap Fixed | What Scaffold Gets Better |
|---|---|
| GAP 1 (Golden Patterns) | Assertion completeness — all required fields present |
| GAP 2 (Assertion Strategy) | No partial assertions — BANKNAME, TXNID, CHECKSUM all present |
| GAP 3 (MerchantType Guide) | Correct merchant type → correct test data → no runtime failure |
| GAP 4 (Naming Convention) | Descriptive method names → better Allure reports |
| GAP 5 (Provider Detection) | Less noise in prompt → more room for relevant context |
| GAP 6 (Memory Split) | Known Bad patterns fully present → fewer forbidden symbol uses |
| GAP 7 (Coverage Method Names) | No duplicate scenarios → novel test coverage |
| GAP 8 (API Existence Check) | Only valid APIs in spec → compile success rate ↑ |
| GAP 9 (Test File Filter) | Diff tokens used for production code only → better analysis |
| GAP 10 (Regression Critical) | P0 scenarios proposed first → regression risk addressed |

---

## Implementation Priority

| Priority | Gap | Effort | Impact | Status |
|---|---|---|---|---|
| P0 | GAP 2 — Assertion Strategy | Medium (Phase 4 ke baad) | CRITICAL | ✅ Done (pre-existing `_payment_mode_section()`, KIL phase) |
| P0 | GAP 1 — Golden Patterns | Low (Phase 3 ke baad) | CRITICAL | ✅ Done (pre-existing `_golden_patterns_section()`; domain-keyword-map widened 2026-06-15) |
| P1 | GAP 7 — Coverage Method Names | Low (1 function change) | HIGH | ✅ Done — method names + descriptions injected (verified 2026-06-29) |
| P1 | GAP 6 — Memory Split | Low (regex strip) | HIGH | ✅ Done differently — compaction+pinning, not full strip (2026-06-15) |
| P1 | GAP 8 — API Existence Check | Low (output_format update) | HIGH | ✅ Done — `_build_valid_api_list()` fills Section 5 `API Under Test` (verified 2026-06-29) |
| P2 | GAP 3 — MerchantType Guide | Medium | MEDIUM | ✅ Done — 3-layer fix, see `MIDSolution_handoff.md` (2026-06-15); cookbook/guide enum duplication fixed 2026-07-01 (Fix 3) |
| P2 | GAP 5 — Provider Detection | Medium | MEDIUM | ✅ Done for QA-plan path — file-scoped (prod `.java` only) + description excluded + min-hits; `detect_providers()` itself not file-scoping-safe for other callers. **Actually working as of 2026-07-01** — `build()` had a call-before-assignment ordering bug that made the scoping a no-op until fixed (see GAP 5 section above) |
| P2 | GAP 4 — Naming Convention | Low | MEDIUM | 🟡 Partial — soft guidance via golden examples; explicit rules block still pending (2026-06-29) |
| P3 | GAP 9 — Test File Filter | Low | LOW | ✅ Done (pre-existing `_strip_test_java_hunks()`) |
| P3 | GAP 10 — Regression Critical | Medium (Phase 6 ke baad) | LOW | ✅ Done — `_format_coverage_gaps()` flags `[REGRESSION_CRITICAL]` (verified 2026-06-29) |

---

## Dependencies

```
GAP 1 (Golden Patterns)      → Phase 3 complete (Saturday) + Phase 4 (Behavioral Extraction)               [✅ done]
GAP 2 (Assertion Strategy)   → Phase 4 complete (Business Knowledge YAML)                                  [✅ done]
GAP 3 (MerchantType Guide)   → Phase 1 already done (constants_map.yaml) — just inject                     [✅ done — see MIDSolution_handoff.md]
GAP 4 (Naming Convention)    → No dependency — just output_format update                                   [🟡 partial — golden-example guidance only]
GAP 5 (Provider Detection)   → Code change in prompt_builder.py call sites (_prod_java_diff_corpus)         [✅ actually done 2026-07-01 — ordering bug fixed, see correction below]
GAP 6 (Memory Split)         → Code change in _memory_section()                                             [✅ done — compaction+pinning instead of strip]
GAP 7 (Coverage Method Names)→ Code change in _scan_existing_tests()                                        [✅ done — method names + descriptions]
GAP 8 (API Existence Check)  → Phase 1 already done (api_surface.yaml) — inject valid list                  [✅ done — _build_valid_api_list() in Section 5]
GAP 9 (Test File Filter)     → Code change in diff_section                                                  [✅ done]
GAP 10 (Regression Critical) → Phase 6 complete (Coverage Ontology)                                         [✅ done — [REGRESSION_CRITICAL] flag]
```

---

*First correction pass (2026-06-29, superseded by the second pass below): re-verified all 10 gaps against live code. DONE: GAP 1/2/3/6/7/8/9/10 (8 of 10). PARTIAL: GAP 4 and GAP 5. GAP 7/8/10 were previously mislabelled "not done" — corrected. See `MIDSolution_handoff.md` for full GAP 3 implementation detail.*
*Files to modify (still open): `prompt_builder.py` (GAP 4 only — `_OUTPUT_FORMAT` naming rules block).*

---

**Correction pass — 2026-06-29 (second review, independent re-verification against source, not against this doc's own prior claims):**
- **GAP 5 status corrected from PARTIAL → DONE for the QA-plan path.** The previous pass's "verified 2026-06-29" label on GAP 5 was wrong — `_prod_java_diff_corpus()` (`prompt_builder.py:130`) already restricts the provider-detection diff to production `.java` hunks only, and `issue_description` is excluded entirely at both QA-plan call sites (`prompt_builder.py:288`, `:383`). Caveat preserved in the GAP 5 section: this guarantee lives in the caller, not in `detect_providers()` itself, so other callers (`test_impl_agent.py`) aren't covered by it.
- **GAP 10 precision note added.** The ES-ON path (`_format_coverage_gaps()`) emits the literal `[REGRESSION_CRITICAL]` tag as documented; the ES-OFF fallback (`_get_yaml_coverage_gaps()`) is a different function using `[REQUIRED]` + P0-dimension tags and never emits that literal string. Status stays ✅ Done (ES-ON is the primary path) but the doc no longer implies both paths produce identical output.
- **Top-of-doc prompt overview refreshed.** The "Current QA Plan Prompt" section listed 8 sections and was inconsistent with this file's own gap statuses (5 of the sections it omitted — payment_mode, merchant_type, cookbook_merchant_types, golden_patterns, design_doc — are confirmed wired into `build()` and discussed as "done" further down). Now lists the real 14-section order with their actual token budgets from `_BUDGETS`.
- **Net result: 9 of 10 gaps done** (GAP 4 remains the only genuine PARTIAL — no `METHOD NAMING RULES` block exists in `_OUTPUT_FORMAT`, confirmed by direct search).
- GAP 1's behavioral YAML count corrected from "~20" to the actual current count, 23 (`knowledge/golden_tests/behavioral/GT-*.yaml`).

---

**Correction pass — 2026-07-01 (third review — found by tracing runtime values, not just call-site shape):**
- **GAP 5: the 2026-06-29 "DONE" verdict was wrong.** That pass confirmed `build()` *called* `_prod_java_diff_corpus()` correctly-shaped, but never traced what `self._mine_changed` actually held at the moment of the call. It held `[]` — the assignment happened 12 lines later in the same function. Net effect: production-Java scoping was a no-op in `build()` (the default, ES-OFF path) since the feature was introduced, silently passing the full diff (test files, config, XML included) to `detect_providers()`. `build_retrieval_grounded_prompt()` (ES-ON path) was never affected — it already assigned before calling. Fixed 2026-07-01 by reordering 3 lines in `build()`; see the GAP 5 section above for full before/after evidence and the verification performed (real diff scoping check, no test suite exists for this path).
- **GAP 3: fixed a genuine same-prompt duplication (Fix 3).** `_cookbook_merchant_types_section()` could re-print a `MerchantType` enum already shown by `_merchant_type_section()` just above it — confirmed via live `upi-psp-processor` data (`MDR_FEE_ON_UPI_SUBTYPE` was duplicated). Fixed by having the guide section record what it printed (`self._merchant_types_shown`) and the cookbook section exclude those. No information lost — only the duplicate copy is removed, the other 9 unique `upi-psp-processor` enums are unaffected. This was Fix 3 from `QACopilot/PendingItems/2026-06-30_14-23.md`; Fix 1 from the same doc is the GAP 5 fix above.
- **Lesson applied this pass:** "the code calls the right function with the right-shaped arguments" is not the same as "the variable passed in has the value you think it has." Both corrections above came from tracing actual runtime values at the call site, not from re-reading the surrounding code structure.
