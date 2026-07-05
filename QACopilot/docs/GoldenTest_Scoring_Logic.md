# Golden Test Scoring Logic — How Top 50 Were Selected

**Purpose:** Ye document explain karta hai ki 689 test files mein se top 50 candidates kaise select hue, kaunsi logic use hui, aur score kaise calculate hua.

---

## Step 1 — Starting Pool: 689 → 4295 Stable Methods

### Problem
`pgp_automation/src/test/java/` mein **689 test files** hain. Inme se:
- Kuch tests pass hote hain, kuch fail
- Kuch deprecated hain
- Kuch experimental hain
- Kuch production-ready hain

Hum seedha 689 files scan nahi kar sakte — quality ka koi signal nahi hoga.

### Solution — Passed_Suites as Primary Filter

`testsuite/Passed_Suites/` mein **40 XML files** hain. Ye QA team ne manually curate kiye hain — inme wohi tests hain jo **consistently pass hote hain** aur **regression ke liye trusted** hain.

```
testsuite/Passed_Suites/
├── refund.xml          → Refund domain
├── instaproxy.xml      → UPI/Instaproxy domain
├── upi.xml             → UPI domain
├── emi.xml             → EMI domain
├── merchantstatus.xml  → MerchantStatus domain
└── ... (40 files total)
```

**Har XML mein:**
```xml
<include name="successfulPGOnlyDCRefund"/>   ← STABLE: score karo
<exclude name="successfulAddNPayRefund"/>     ← UNSTABLE: automatically disqualify
```

**Result after filtering:**
- Total included methods: **4295** (stable, human-validated)
- Excluded methods: **478** (automatically removed — known broken)

Ye 4295 hi hamara scoring pool bana.

---

## Step 2 — Domain Classification

Har test ko uske **suite XML** ke naam se domain assign hua:

| Suite File | Domain |
|---|---|
| `refund.xml` | Refund |
| `instaproxy.xml` | UPI/Instaproxy |
| `upi.xml` | UPI |
| `emi.xml` | EMI |
| `merchantstatus.xml` | MerchantStatus |
| `savedcard.xml` | SavedCard |
| `subscription.xml` | Subscription |
| `checkoutjs_revamp.xml` | CheckoutJS/UI |

Ye domain information scoring mein aur diversity constraint mein use hoti hai.

---

## Step 3 — 7-Dimension Scoring

Har stable method ko **Java source code padhke** score kiya gaya. 7 dimensions hain:

---

### Dimension 1 — Business Depth (0 to 5)

**Kya measure karta hai:** Kya test sirf ek API call karta hai ya poora business flow cover karta hai?

**Kaise calculate hua:**

| Signal | Score |
|---|---|
| 3+ lifecycle steps detected (OrderFactory + payBy + TxnStatus etc.) | +2 |
| 2 lifecycle steps | +1 |
| Failure scenario test karta hai | +1 |
| PENDING state handling (polling) | +1 |
| Pure API test (no UI — more stable) | +1 |

**Java patterns searched:**
```
OrderFactory, createOrder, checkoutPage, payBy,
getTxnStatus, executeUntilNotPending,
initiateRefundRequest, getRefundStatus,
BankResponseService, postBankResponse, UPICreateOrder
```

**Example:**
```java
// Refund.java:successfulPGOnlyDCRefund
OrderDTO orderDTO = new OrderFactory.PGOnly(...).build();  // +1
checkoutPage.createOrder(orderDTO);                         // +1
cashierPage.payBy(PayMode.DC);                             // +1
TxnStatus txnStatus = PGPHelpers.getTxnStatus(...);        // +1
initiateRefundRequest(...);                                // +1
→ lifecycle_hits = 5 → Score: 2
→ No failure scenario in this method → 0
→ Total D1: 3/5
```

---

### Dimension 2 — Assertion Quality (0 to 5)

**Kya measure karta hai:** Kya test sirf `200 OK` check karta hai ya specific business fields assert karta hai?

**Kaise calculate hua:**

| Signal | Score |
|---|---|
| 5+ specific field assertions | +3 |
| 3-4 specific assertions | +2 |
| 1-2 specific assertions | +1 |
| SoftAssertions used | +1 |
| `.assertAll()` or `.AssertAll()` present | +1 |
| Shallow assertions only (`assertTrue(true)`, `isEqualTo(200)`) | -1 |

**Java patterns searched (specific assertions):**
```
validateSuccessResponse, validateFailureResponse,
validateStatus, validateTxnId, validateBankName,
validateGatewayName, validateRespCode,
assertThat(...).isEqualTo(...), assertThat(...).isIn(...),
assertThat(...).isNotEmpty(), softly.assertThat
```

**Example:**
```java
responsePage.validateStatus("TXN_SUCCESS")      // +1
            .validateTxnId(NON_EMPTY)            // +1
            .validateBankName("HDFC Bank")       // +1
            .validateRespCode("01")              // +1
            .assertAll();                        // +1 (assertAll present)
SoftAssertions softly = new SoftAssertions();   // +1

→ specific_hits = 4 → Score: +2
→ softly = +1
→ assertAll = +1
→ Total D2: 4/5
```

---

### Dimension 3 — Provider Coverage (0 to 3)

**Kya measure karta hai:** Kya test kisi specific bank/provider ke behavior ko test karta hai?

**Kaise calculate hua:**

| Signal | Score |
|---|---|
| 2+ named providers found | +2 |
| 1 named provider found | +1 |
| Provider-specific field assertion (BANKNAME, GATEWAYNAME) | +1 |

**Providers searched:**
```
HDFC, ICICI, AXIS, SBI, KOTAK, BOB, AMEX, YBL, PAYTM_UPI, NPCI
```

**Example:**
```java
// InstaproxyValidation.java
validateOrderIdNotPresentinBankRequestICICINBAcquirerFlagOn
→ ICICI detected → +1
→ HDFC in method name → +1
→ Total providers: 2 → Score: +2
→ validateBankName present → +1
→ Total D3: 3/3
```

---

### Dimension 4 — Callback Validation (0 to 3)

**Kya measure karta hai:** Kya test S2S callback (bank → Paytm) ko validate karta hai?

**Kaise calculate hua:**

| Signal | Score |
|---|---|
| BankResponseService / merchantCallback / postBankResponse detected | +1 |
| ESN mapping detected (ORDERID = ESN, UDF_1 = orderId) | +1 |
| Callback + 2+ specific assertions both present | +1 |

**Java patterns searched:**
```
BankResponseService, postBankResponse, callback,
merchantCallback, peon, esn, ESN, UDF_1
```

**Example:**
```java
params.put("ORDERID", esn);    // ESN mapping → +1
BankResponseServiceAPI.postBankResponsePPSLDirect(params);  // callback → +1
// + assertThat present → combined +1
→ Total D4: 3/3
```

---

### Dimension 5 — Refund Coverage (0 to 2)

**Kya measure karta hai:** Kya test refund flow cover karta hai — sirf initiate nahi, status poll bhi?

**Kaise calculate hua:**

| Signal | Score |
|---|---|
| `initiateRefundRequest` ya `SyncRefund` present | +1 |
| `getRefundStatus` ya `validateSuccessRefund` present | +1 |

**Note:** Dono hone chahiye — sirf initiate karna incomplete test hai.

**Example:**
```java
initiateRefundRequest(mid, key, orderId, ...);    // +1
getRefundStatus(mid, key, orderId, true)
    .validateSuccessRefund()
    .assertAll();                                  // +1
→ Total D5: 2/2
```

---

### Dimension 6 — Maintainability (0 to 3)

**Kya measure karta hai:** Kya test future mein maintain karna easy hai?

**Kaise calculate hua:**

| Signal | Score |
|---|---|
| `Constants.MerchantType` enum use kiya (hardcoded MID nahi) | +1 |
| `Thread.sleep()` nahi hai | +1 |
| Hardcoded long numeric strings (MIDs) nahi hain | +1 |

**Example:**
```java
// Good
new OrderFactory.PGOnly(MerchantType.PGOnly_PG2_Refund, theme)
→ +1 (enum used)

// Bad  
new OrderFactory.PGOnly("0123456789012345", theme)
→ 0 (hardcoded MID detected)
```

---

### Dimension 7 — Location Bonus (0 to 3)

**Kya measure karta hai:** Kya ye test human-validated stable suite mein hai?

**Kaise calculate hua:**

| Location | Score |
|---|---|
| `Passed_Suites/` mein hai | +2 (baseline — sabko milta hai) |
| `smoke_suite/` mein bhi hai | +3 (P0 override) |
| `<exclude>` mein tha | **Automatic disqualify** — pool mein aata hi nahi |

**Note:** Ye bonus sirf Passed_Suites ke tests ko milta hai. Baaki tests (Failed_Suites, temp/) score hi nahi hote.

---

## Step 4 — Total Score Calculation

```
Total = D1 + D2 + D3 + D4 + D5 + D6 + D7
Max   = 5  + 5  + 3  + 3  + 2  + 3  + 3  = 24
```

**Distribution in 3697 scored methods:**
```
High   (≥16): 149 tests   ← Strong candidates
Medium (10-15): 946 tests  ← Decent quality
Low    (<10): 2602 tests  ← Not candidates
```

---

## Step 5 — Top 50 with Diversity Constraint

Problem: Agar sirf score se top 50 select karo toh EMI ke tests 23/50 aa jaate hain — baaki domains miss ho jaate hain.

**Solution — Max 6 per domain:**

```python
for test in sorted_by_score:
    if domain_count[test.domain] < 6:
        add_to_top50(test)
        domain_count[test.domain] += 1
```

**Final top 50 distribution:**
```
EMI:          6  (highest quality EMI tests)
UPI:          6  (AXIS, PSP, additionalInfo tests)
Promo/Deals:  6  (FetchPromoCodeDetails - smoke suite)
General/PG2:  6  (full async refund flows - smoke)
Refund:       6  (risk refund, async patterns)
Smoke:        4  (P0 critical path)
Subscription: 3  (native subscription flows)
+ others:    13  (MerchantStatus, SavedCard, CheckoutJS...)
```

---

## Step 6 — What Scoring Does NOT Capture

Scoring automated hai isliye kuch cheezein miss ho sakti hain:

| What's Missed | Why | Fix |
|---|---|---|
| `BankResponseServiceCoverageTest` low score | Assertions shallow (status code only) but ESN pattern critical | Manually add — Scenario 2 in update guide |
| Tests with complex DB assertions | `DatabaseUtil` calls detected but assertion quality scorer doesn't understand SQL | Future: add DB assertion scoring |
| UI tests that are architecturally important | Selenium + Allure patterns score lower | Future: separate UI scoring dimension |
| New tests added after Phase 2 | Scorer ran on specific date | Quarterly re-run karao |

**Isliye human review mandatory hai** — scorer shortlist karta hai, human final decision leta hai.

---

## Summary Flow

```
689 Java test files
      ↓
Passed_Suites/*.xml filter (40 XMLs)
      ↓
4295 stable methods (excluded 478)
      ↓
7-dimension scoring per method
      ↓
3697 scored (Java file found)
  - High ≥16: 149
  - Medium 10-15: 946
  - Low <10: 2602
      ↓
Sort by score (descending)
      ↓
Diversity constraint (max 6 per domain)
      ↓
Top 50 candidates
      ↓
Human review → 20 Golden Tests
```

---

## CLI Command

```bash
# Re-run scoring anytime
python main.py skill score-tests

# Output
knowledge/golden_tests/candidates_top50.yaml
knowledge/golden_tests/score_report.yaml
```

---

*Last updated: 2026-06-06*
*File: `platform/tools/knowledge/score_tests.py`*
