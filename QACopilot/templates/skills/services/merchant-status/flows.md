# Business Flows: merchant-status

**Service:** `merchant-status` (ms-pgp Bitbucket repo: `merchant_status`)
**Purpose:** Exposes the `GetPaymentStatus` API — lets merchants query transaction/order
status, settlement info, and payment metadata after a PG transaction completes.

---

## Core Flows

### Flow 1: Successful transaction status query (Happy Path)

**Preconditions:**
- A completed PG transaction exists (TXN_SUCCESS) for the merchant's MID + orderId
- FF4J flag `merchantStatus.addCustIdInV2OrderStatusResponse` enabled (for V2 cust-id tests)

**Test steps:**
1. Build order via `OrderFactory.PGOnly` / `OrderFactory.WalletOnly` etc.
2. Complete the payment (UI: CheckoutPage → CashierPage → ResponsePage)
3. Confirm TXN_SUCCESS via `TxnStatus.executeUntilNotPending()` + `validateStatus("TXN_SUCCESS")`
4. Call `GetPaymentStatus` with `GetPaymentStatusDTO.Builder(orderId, merchant).build()`
5. Assert `body.resultInfo.resultStatus` == "TXN_SUCCESS"
6. Assert `body.txnAmount`, `body.orderId`, `body.createTime` present and non-null

**Expected response shape:**
```json
{
  "body": {
    "resultInfo": { "resultStatus": "TXN_SUCCESS", "resultCode": "01", "resultMsg": "..." },
    "orderId": "...",
    "mid": "...",
    "txnId": "...",
    "txnAmount": "1.00",
    "txnDate": "...",
    "createTime": "...",
    "custId": "..."
  }
}
```

**Test type:** E2E (UI + API)
**Priority:** P0

---

### Flow 2: Transaction status for failed/pending transaction

**Preconditions:**
- A failed or pending PG transaction exists

**Test steps:**
1. Build order, trigger failure scenario (e.g. wrong card, cancelled)
2. Call `GetPaymentStatus` after failure is confirmed
3. Assert `body.resultInfo.resultStatus` is "TXN_FAILURE" or "PENDING"

**Test type:** API
**Priority:** P1

---

### Flow 3: Non-existent order (Negative Path)

**Preconditions:** None (fabricate a random orderId)

**Test steps:**
1. Generate `String nonExistentOrderId = "NONEXISTENT_" + System.currentTimeMillis()`
2. Call `GetPaymentStatus` with this orderId
3. Assert `body.resultInfo.resultStatus` == "F"
4. Assert `body.resultInfo.resultCode` is not null

**Expected response:** HTTP 200 with failure body (NOT a 404)

**Test type:** API
**Priority:** P1

---

### Flow 4: OrderStatusV2 — custId in response

**Preconditions:**
- FF4J flag `merchantStatus.addCustIdInV2OrderStatusResponse` = 1 in PGPDB.FF4J_FEATURES
- `@BeforeClass` must query DB and throw `SkipException` if flag is off

**Test steps:**
1. Build order with `setCUST_ID("cust123")` on the `OrderFactory` builder
2. Complete payment (WalletOnly flow)
3. Call `OrderStatusV2API` with JWT token (use `LocalConfig.JWT_KEY`)
4. Assert `body.custId` == "cust123"

**API class:** `com.paytm.api.OrderStatusV2API`
**DTO classes:** `OrderStatusV2DTO`, `Head`, `Body` from `com.paytm.dto.OrderStatusV2.*`

**Test type:** API + DB check
**Priority:** P0

---

### Flow 5: Settlement status query

**Preconditions:** A settled transaction exists

**Test steps:**
1. Build and complete a transaction
2. Wait for settlement (or use a pre-settled orderId from localconfig)
3. Assert settlement-related fields in GetPaymentStatus response

**localconfig keys to check:** `merchant.status.settled.order.id` (if exists)
**Test type:** API
**Priority:** P1

---

## State Machine

```
[Order Created]
      │
      ▼
[Payment Initiated]
      │
      ├──[success]──► [TXN_SUCCESS] ──► [SETTLED]
      │
      ├──[failure]──► [TXN_FAILURE]
      │
      └──[timeout]──► [PENDING] ──► (polling resolves to SUCCESS or FAILURE)
```

`TxnStatus.executeUntilNotPending()` polls until state exits PENDING.

---

## DB Tables

| Table | Purpose | When to query |
|-------|---------|---------------|
| `PGPDB.FF4J_FEATURES` | Feature flag state | `@BeforeClass` checks for conditional tests |
| `PGPDB.ORDERS` | Order/transaction records | Advanced assertions on raw data |

---

## Config / Feature Flag Dependencies

- `LocalConfig.JWT_KEY` — required for OrderStatusV2 JWT signing
- `LocalConfig.PGP_DB_CONNECTION_URL` — DB queries in `@BeforeClass`
- FF4J: `merchantStatus.addCustIdInV2OrderStatusResponse`

## Deployment Configuration (Jenkins / QACopilot deploy)

- **Java version:** `21` — Jenkins deploy job receives `javaVersion=java21`
- **Deploy job:** `merchant-status-service-e2e`
- **QACopilot command:** `python main.py deploy PG-XXXX --service merchant-status --env qa12`

---

## Known Edge Cases

1. `getAggrMid()` returns `null` for PGOnly merchants — use 2-param `GetPaymentStatusDTO.Builder`
2. `TxnStatus` response shape differs from `GetPaymentStatus`: root fields `STATUS` vs `body.resultInfo.resultStatus` — NEVER mix in the same assertion block
3. `createTime` field: standardised in PG-1485 — always assert it is non-null for all payment modes
4. `resultCode "4004"` = transaction/order not found; `"1000"` = invalid merchant — use `isNotNull()` unless you verified the exact code in QA

---

## Regression Risk Areas

- `OrderStatusV2Tests.java` — break risk when custId or JWT handling changes
- `MerchantProfileTests.java` — break risk when MID config or merchant resolution changes
- `HPCLBinMappingMerchantStatus.java` — break risk when bin-range mapping changes
