# refund-service — Runtime cheat sheet (impl prompts)

Use full `cookbook.md` on disk for edge cases; this file is the token-efficient subset.

## RefundApi — 7-param constructor (always)

```java
// PREREQUISITE — must be first
validateRefundAllowedWithChecksum(mid);

String refId = "refId" + RandomStringUtils.randomNumeric(13);  // unique per run
RefundApi refundApi = new RefundApi(mid, merchantKey, orderId, refId, refundAmount, txnId, postConvFlag);
Response refundResp = refundApi.execute();
```
- `postConvFlag = ""` (empty string, not null)
- Never use 6-param constructor (deprecated, skips checksum)

## RefundStatusHelper — Awaitility-backed polling

```java
RefundStatusHelper helper = new RefundStatusHelper(mid, orderId, refId);
helper.waitForRefundToComplete();
helper.validateSuccessRefund().assertAll();
```
- Never call `.getStatus()` — method does not exist
- Never `Thread.sleep()` — use `waitForRefundToComplete()`

## Constants

- Merchant: `Constants.MerchantType.PGOnly_PG2_Refund`
- Status endpoint: `Constants.PGPAPIResourcePath.REFUND_STATUS`
- `isSecured = false` for REFUND_STATUS; `true` for MasterRefundStatus

## Response fields

| Field | Success | Failure |
|-------|---------|---------|
| `STATUS` | `"TXN_SUCCESS"` | `"TXN_FAILURE"` |
| `RESPCODE` | `"10"` | other |
| `RESPMSG` | non-blank | `"REFUND_ALREADY_EXIST"` if refId reused |
| `REFUNDAMOUNT` | matches requested | — |

## Forbidden (quick)

- No 6-param `RefundApi` constructor
- No `Thread.sleep()`
- No `.getStatus()` on RefundStatusHelper
- No reused `refId` across test runs
- No missing `validateRefundAllowedWithChecksum(mid)` prerequisite
- Never omit `softly.assertAll()`
