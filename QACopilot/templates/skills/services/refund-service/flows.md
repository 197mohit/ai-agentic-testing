# Business Flows: refund-service

**Service:** `refund-service` (Bitbucket repo: `refund-service`)
**Purpose:** Handles refund initiation, status check, and settlement reversal for PG transactions.
Exposes `RefundApi` (initiate), `RefundStatusApi` (status poll), `MasterRefund` (master-initiated),
and `SyncRefund` (instant/sync refund path).

---

## Core Flows

### Flow 1: Successful refund of PGOnly CC transaction (Happy Path)

**Preconditions:**
- Merchant configured with refund-allowed flag (`MerchantType.PGOnly_PG2_Refund`)
- A completed TXN_SUCCESS transaction exists (E2E payment done in same test or pre-existing orderId)

**Test steps:**
1. Call `validateRefundAllowedWithChecksum(mid)` in `prerequisite:` block
2. Build order via `OrderFactory.PGOnly(MerchantType.PGOnly_PG2_Refund, theme).build()`
3. Complete payment (UI: CheckoutPage → CashierPageFactory → ResponsePage)
4. Assert TXN_SUCCESS on ResponsePage
5. Generate unique `refId = "refId" + RandomStringUtils.randomNumeric(13)`
6. Call `new RefundApi(mid, merchantKey, orderId, refId, refundAmount, txnId, "")`
7. Execute the API and assert `STATUS == "TXN_SUCCESS"` (use `validateInitiateRefundResult()`)
8. Construct `RefundStatusHelper(mid, merchantKey, refId, false)` — polls up to 2 min
9. Call `.validateSuccessRefund().assertAll()`

**Expected refund initiation response:**
```json
{ "STATUS": "TXN_SUCCESS", "RESPCODE": "01", "RESPMSG": "Refund Successfull" }
```

**Test type:** E2E (UI + API)
**Priority:** P0

---

### Flow 2: Refund status poll — partial refund

**Preconditions:**
- Successful TXN_SUCCESS exists; merchant supports partial refund

**Test steps:**
1. Initiate refund with `refundAmount` less than `txnAmount`
2. Construct `RefundStatusHelper(mid, merchantKey, refId, false)`
3. Assert status TXN_SUCCESS; assert REFUNDAMOUNT matches partial amount
4. Assert refund does NOT change original order status

**Test type:** API
**Priority:** P1

---

### Flow 3: Refund of a failed transaction (Negative Path)

**Preconditions:** TXN_FAILURE transaction exists

**Test steps:**
1. Initiate payment and let it fail (wrong card, bank reject)
2. Attempt `RefundApi` on the failed orderId
3. Assert initiation response STATUS is "TXN_FAILURE" or error
4. Expected `RESPMSG`: `"Invalid refund request. Kindly retry once original order is successful."`

**Test type:** API
**Priority:** P1

---

### Flow 4: MasterRefund — internal refund initiation

**Preconditions:**
- Merchant is on PG2; `MasterRefund` path enabled
- `MasterRefundBody` DTO populated with required fields

**Test steps:**
1. Build `MasterRefundBody` with MID, txnId, orderId, refundAmount
2. Construct `new MasterRefund(body)` and execute
3. Assert response STATUS is "TXN_SUCCESS"
4. Verify via `MasterRefundStatusApi` that refund record appears

**API classes:** `com.paytm.api.MasterRefund`, `com.paytm.api.MasterRefundStatusApi`
**DTO:** `com.paytm.dto.masterRefund.MasterRefundBody`

**Test type:** API
**Priority:** P1

---

### Flow 5: SyncRefund — instant refund path

**Preconditions:**
- Merchant has sync-refund feature flag enabled
- Transaction must be in settled state (check DB or use pre-settled orderId)

**Test steps:**
1. Use `com.paytm.api.refund.SyncRefund` to initiate refund
2. Assert immediate STATUS response (no async polling needed)
3. Assert refund amount debited from merchant wallet/settlement

**Test type:** API
**Priority:** P1

---

### Flow 6: RefundCustomSync — custom sync flow

**Preconditions:** `RefundCustomSync` feature flag enabled for merchant

**Test steps:**
1. Initiate via `RefundCustomSync` API
2. Verify response shape matches sync-refund contract
3. Confirm via `RefundStatusApi` that refund is in REFUND_SUCCESS state

**Test type:** API
**Priority:** P2

---

## State Machine

```
[TXN_SUCCESS Order]
       │
       ▼
[Refund Initiated]
       │
       ├──[success]──► [REFUND_SUCCESS / TXN_SUCCESS in RefundStatus]
       │
       ├──[pending]──► [REFUND_PENDING] ──► (Awaitility polls until resolved)
       │
       └──[failure]──► [TXN_FAILURE in RefundStatus]

[TXN_FAILURE Order]
       │
       └──[invalid refund attempt]──► [TXN_FAILURE / error RESPMSG]
```

`RefundStatusHelper` uses Awaitility (poll 5s, max 2min) to resolve PENDING state.

---

## DB Tables

| Table | Purpose | When to query |
|-------|---------|---------------|
| `PGPDB.REFUND` | Refund records | Verify refund entry created |
| `PGPDB.FF4J_FEATURES` | Feature flag state | Check sync/master refund flags in `@BeforeClass` |
| `PGPDB.ORDERS` | Order status | Confirm source txn before initiating refund |

---

## Config / Feature Flag Dependencies

- `LocalConfig.PGP_HOST` — base URL for all refund API calls
- `Constants.PGPAPIResourcePath.REFUND` — `/refund/HANDLER_INTERNAL/REFUND`
- `Constants.PGPAPIResourcePath.REFUND_STATUS` — `/refund/HANDLER_INTERNAL/REFUND_STATUS`
- `Constants.PGPAPIResourcePath.MASTERREFUND` — `/refund/HANDLER_INTERNAL/getMasterRefundStatus`
- `MerchantType.PGOnly_PG2_Refund` — the standard refund-enabled merchant constant

## Deployment Configuration (Jenkins / QACopilot deploy)

- **Java version:** `21` — Jenkins deploy job receives `javaVersion=java21`
- **QACopilot command:** `python main.py deploy PG-XXXX --service refund-service --env qa12`

---

## Known Edge Cases

1. **Partial refund**: `refundAmount` < `txnAmount` is valid; full amount must equal original txn
2. **Double refund**: Second refund on same `refId` must return RESPMSG "REFUND_ALREADY_EXIST"
3. **Checksum required**: All `RefundApi` calls need `PGPUtil.getChecksum(merchantKey, treemap)` — never skip
4. **RefundStatusHelper poll timeout**: 2-minute max. If test env is slow, add retry or increase atMost
5. **postConvFlag**: Empty string `""` = standard REFUND; non-empty = special TXNTYPE (e.g. "REVERSAL")
6. **Async vs Sync**: Most refunds are async — do NOT assert refund success without `RefundStatusHelper` poll

---

## Regression Risk Areas

- `Refund.java` — break risk when checksum logic, MerchantType, or postConvFlag handling changes
- `RefundStatus.java` — break risk when refund status API contract changes
- `RefundAsync.java` — break risk when async pipeline changes
- `RefundHelperImplTests.java` — unit tests for helper; break risk on RefundStatusHelper changes
