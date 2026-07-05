# Refund Service — Test Cookbook

**Service:** `refund-service`
**Scope:** Refund initiation, refund status polling, master refund, sync refund, partial/full refund edge cases.

---

## COMPILE-SAFE API PATTERNS

### Refund Initiation — RefundApi (standard path)

```java
// CORRECT: 7-param constructor with checksum signing
TreeMap<String, String> treemap = new TreeMap<>();
treemap.put("MID", mid);
treemap.put("ORDERID", orderId);
treemap.put("REFID", refId);
treemap.put("COMMENTS", "COMMENTS");
treemap.put("REFUNDAMOUNT", refundAmount);
treemap.put("TXNID", txnId);
treemap.put("TXNTYPE", "REFUND");
String checksum = PGPUtil.getChecksum(merchantKey, treemap);
treemap.put("CHECKSUM", checksum);

RefundApi refundApi = new RefundApi(mid, merchantKey, orderId, refId, refundAmount, txnId, "");
Response response = refundApi.execute();   // NOTE: execute() — NOT executeAndReturn() (does not exist)

// Assert initiation response
Assertions.assertThat(response.jsonPath().get("STATUS").toString())
    .as("Refund initiation STATUS mismatch")
    .isEqualTo("TXN_SUCCESS");
```

**WRONG (deprecated — no signing):**
```java
// DO NOT USE — skips checksum
new RefundApi(mid, orderId, refId, refundAmount, txnId, postConvFlag);
```

---

### Refund Status Polling — RefundStatusHelper

```java
// CORRECT: Awaitility-backed polling (poll 5s, max 2 min)
RefundStatusHelper refundStatusHelper = new RefundStatusHelper(
    mid, merchantKey, refId, false   // false = REFUND_STATUS path; true = MasterRefundStatus
);
refundStatusHelper.validateSuccessRefund().assertAll();

// For failure assertions:
refundStatusHelper.validateFailureRefund(expectedRespCode, expectedRespMsg).assertAll();
```

**WRONG — never sleep manually:**
```java
Thread.sleep(30000);  // DO NOT DO THIS
```

---

### Refund Status V1 — RefundStatusV1Helper (V1 API, agent/VPA assertions)

Use this when the ticket specifically targets the **Refund Status V1** endpoint or requires agent-info / masked-VPA validation. For standard refund status polling, use `RefundStatusHelper` above.

```java
// Constructor — 5-param with explicit mid + merchantKey (CORRECT)
RefundStatusV1Helper v1Helper = new RefundStatusV1Helper(
    mid,          // String mid
    orderId,
    refId,
    merchantKey,  // String merchantKey
    true          // untilPending=true polls until non-pending state
);

// Alternative — MerchantType-based constructor (resolves mid+key automatically)
RefundStatusV1Helper v1Helper = new RefundStatusV1Helper(
    Constants.MerchantType.PGOnly_PG2_Refund,
    orderId,
    refId,
    true
);

// Standard success assertion
v1Helper.validateSuccessRefund().asserAll();   // NOTE: asserAll() — single 't' (source typo, do not "fix")

// Agent info assertion (for agent-initiated refund tests)
v1Helper.validateAgentInfo().asserAll();

// Masked VPA assertion (for UPI refund tests)
v1Helper.validateMaskedVPA().asserAll();

// Custom result status
v1Helper.validateResultStatus("TXN_SUCCESS").asserAll();
```

**Key differences from RefundStatusHelper:**

| | `RefundStatusHelper` | `RefundStatusV1Helper` |
|--|---------------------|----------------------|
| API | Standard refund status | V1 refund status endpoint |
| Flush method | `.assertAll()` | `.asserAll()` (typo in source — single 't') |
| Extra validations | None | `validateAgentInfo()`, `validateMaskedVPA()` |
| Constructor | `(mid, merchantKey, refId, isSecured)` | `(mid, orderId, refId, merchantKey, untilPending)` or `(MerchantType, orderId, refId, untilPending)` |

---

### Prerequisite check (MANDATORY before every refund initiation)

```java
prerequisite:
{
    validateRefundAllowedWithChecksum(MerchantType.PGOnly_PG2_Refund.getId());
}
```

Missing this block means the test will attempt a refund on a non-refund-eligible merchant and fail with a non-obvious error.

---

### Async Refund — PGPHelpers.initiateAsyncRefund()

Use when testing async refund flow (non-blocking initiation):

```java
// 9-param signature (most common)
PGPHelpers.initiateAsyncRefund(
    mid,
    merchantKey,
    orderId,
    refId,            // unique RandomStringUtils.randomNumeric(13)
    txnId,
    refundAmount,     // String e.g. "10.00"
    "REFUND",         // txnType — @Optional, default "REFUND"
    "",               // comments — @Optional, default ""
    null              // SubWalletAmount — null for standard refunds
);
// Returns Response — assert STATUS on response if needed, or poll via RefundStatusHelper
```

**Then poll for terminal state:**
```java
new RefundStatusHelper(mid, merchantKey, refId, false)
    .validateSuccessRefund().assertAll();
```

---

### Txn-Infra Routing — Log Validation (REFUND_FACADE_LOGS)

For tickets testing PAP/PAO routing, use `REFUND_FACADE_LOGS`:

```java
import com.paytm.ServerConfigProvider;
import com.paytm.apphelpers.LogsValidationHelper;

// Fetch logs for orderId from refund_facade
String logs = LogsValidationHelper.getLogsOnServer(
        ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);

// Assert PAP/PAO routing
softly.assertThat(logs).as("PAP inquireWithAcqId").contains("ACQUIRING_INQUIRE_WITH_ACQ_ID");

// Assert no cross-infra fallback
softly.assertThat(logs).as("No cross-infra fallback").doesNotContain("fallback_cross_infra");
```

**Key log strings for txn-infra routing assertions:**

| Scenario | Log string to assert |
|---|---|
| PAP/PAO routing occurred | `ACQUIRING_INQUIRE_WITH_ACQ_ID` |
| No reactive cross-infra fallback | `doesNotContain("fallback_cross_infra")` |
| Invalid preference metric | `refund.txn_infra.invalid_preference` |
| Dark read (routing OFF) | `refund.txn_infra.dark_read.would_route` |

---

### MasterRefund — internal/admin refund

```java
MasterRefundBody body = new MasterRefundBody();
// body is populated via setRequest() — use the convenience constructor:
MasterRefund masterRefund = new MasterRefund(
    MerchantType.PGOnly_PG2_Refund,
    txnId,
    orderId,
    txnAmount
);
masterRefund.execute();
```

---

### SyncRefund — instant refund path

```java
// com.paytm.api.refund.SyncRefund
SyncRefund syncRefund = new SyncRefund(/* params per constructor */);
Response response = syncRefund.execute();   // execute() — not executeAndReturn()
Assertions.assertThat(response.jsonPath().get("STATUS").toString())
    .isEqualTo("TXN_SUCCESS");
```

---

## RESPONSE SHAPES

### RefundApi initiation response (success)
```json
{
  "STATUS": "TXN_SUCCESS",
  "RESPCODE": "01",
  "RESPMSG": "Refund Successfull"
}
```

### RefundStatusApi poll response (success)
```json
{
  "REFUND_LIST": [
    {
      "STATUS": "TXN_SUCCESS",
      "RESPCODE": "10",
      "RESPMSG": "Refund Successfull",
      "REFUNDAMOUNT": "1.00",
      "GATEWAY": "HDFC"
    }
  ]
}
```

### RefundApi initiation failure — failed source txn
```json
{
  "STATUS": "TXN_FAILURE",
  "RESPMSG": "Invalid refund request. Kindly retry once original order is successful."
}
```

### RefundApi initiation failure — bank restricted
```json
{
  "STATUS": "TXN_FAILURE",
  "RESPMSG": "Invalid refund request or restricted by bank"
}
```

---

## FORBIDDEN SYMBOLS

| Symbol | Reason | Use instead |
|--------|--------|-------------|
| `new RefundApi(mid, orderId, ...)` (6-param) | Deprecated — no checksum signing | 7-param constructor with merchantKey |
| `.getStatus()` on RefundStatusHelper | Method doesn't exist | `.validateSuccessRefund()` or `response.jsonPath().getList("REFUND_LIST.STATUS")` |
| `"REFUND_STATUS"` string literal | Hardcoded path | `Constants.PGPAPIResourcePath.REFUND_STATUS` |
| `Thread.sleep(...)` | Brittle timing | `RefundStatusHelper` with Awaitility |

---

## UNIQUE refId GENERATION

Always generate a unique `refId` per test run:

```java
String refId = "refId" + RandomStringUtils.randomNumeric(13);
```

Reusing a `refId` across test runs triggers "REFUND_ALREADY_EXIST" errors.

---

## PARTIAL REFUND PATTERN

```java
// Partial refund: refundAmount < original txnAmount
String partialAmount = "0.50";  // original was "1.00"
RefundApi partialRefund = new RefundApi(mid, merchantKey, orderId, refId, partialAmount, txnId, "");
partialRefund.execute();

RefundStatusHelper statusHelper = new RefundStatusHelper(mid, merchantKey, refId, false);
statusHelper.validateSuccessRefund();
// Assert refundAmount in response matches partialAmount
Assertions.assertThat(
    statusHelper.getResponse().jsonPath().getList("REFUND_LIST.REFUNDAMOUNT").get(0).toString()
).isEqualTo(partialAmount);
```

---

## Auto-commit, push, and PR behaviour

When `run --full` (or `scaffold --write`) succeeds the compile gate, the scaffold agent **automatically**:

1. `git add` → `git commit` → `git push origin <ticket>-branch`
2. Creates a Bitbucket PR via the REST API (requires `BITBUCKET_USERNAME` + `BITBUCKET_APP_PASSWORD` in `.env`)

**No manual step is needed** when compile passes.  
If compile fails after all repair attempts, the push and PR are skipped and `pr_error` is set in the scaffold artifact — fix the compile errors and rerun.

---

## Definition of done (before calling generation "complete")

From `pgp_automation` module:

```bash
mvn -q test-compile
```

Must succeed for new/changed test classes. Fix compile errors in the same pass; do not hand off broken Java to humans.

---

## VALIDATION CHECKLIST

- [ ] `validateRefundAllowedWithChecksum(mid)` called in `prerequisite:` block
- [ ] `refId` is unique per test run (use `RandomStringUtils.randomNumeric(13)`)
- [ ] 7-param `RefundApi` constructor used (not deprecated 6-param)
- [ ] `RefundStatusHelper` used for polling (not `Thread.sleep`)
- [ ] `validateSuccessRefund().assertAll()` called on RefundStatusHelper
- [ ] If `SoftAssertions softly` used directly: `softly.assertAll()` MUST be the final statement — omitting it means no assertion ever throws and the test is a fake green (MISSING_ASSERT_ALL validator will block generation)
- [ ] For failure tests: assert both STATUS and RESPMSG
- [ ] `postConvFlag` is `""` for standard refunds (not null — null uses different branch)
- [ ] `isSecured = false` for standard REFUND_STATUS; `true` only for MasterRefundStatus path
- [ ] No raw response field access without null-check — use fluent helper methods

---

## Demo scaffold (PG-7324 reference)

Pre-built E2E lives under `skills/services/refund-service/demo/` (same layout as `insta/demo`):

- `demo/src/test/java/scripts/RefundTest/TxnInfraRoutingTests.java`
- `demo/testsuite/temp/PG-7324.xml`

Enable in `QACopilot/.env`: `QACOPILOT_DEMO_SCAFFOLD=1` and either unset `QACOPILOT_DEMO_SCAFFOLD_SERVICE` (workflow uses `refund-service`) or set `QACOPILOT_DEMO_SCAFFOLD_SERVICE=refund-service`. Scaffold copies Java + suite XML into `pgp_automation` with no LLM (pgs ticket id substituted in suite name).
