# Business Flows: refund-service

**Service:** `refund-service` (Bitbucket repo: `refund-service`)
**Purpose:** Handles refund initiation, status check, settlement reversal, and instant/sync refund paths for Paytm's PG transactions.
Exposes `RefundApi` (initiate), `RefundStatusApi` (status poll), `MasterRefund` (master-initiated), `SyncRefund` (instant/sync refund),
`RefundCustomSync` (Google merchant custom flow), and `InstantRefund` API suite (`RefundAccountAdd`, `RefundAccountQuery`, `RefundConsultView`).

---

## Core Flows

### Flow 1: Standard refund (PGOnly CC/DC) — Happy Path

**Test class:** `scripts.Refund` / `scripts.RefundTest.RefundValidation`
**Preconditions:**
- Merchant configured with refund-allowed flag (`MerchantType.PGOnly_PG2_Refund`)
- A completed TXN_SUCCESS transaction exists

**Test steps:**
1. Call `validateRefundAllowedWithChecksum(mid)` in prerequisite block
2. Build order: `new OrderFactory.PGOnly(MerchantType.PGOnly_PG2_Refund, theme).build()`
3. Complete UI payment: `checkoutPage.createOrder(orderDTO)` → `CashierPageFactory.getCashierPage(theme).payBy(PayMode.CC)`
4. Assert TXN_SUCCESS on `ResponsePage.waitUntilLoads()`:
   - `validateBankTxnId(ValidationType.NON_EMPTY)`
   - `validateStatus("TXN_SUCCESS")`
   - `validatePaymentMode("CC"/"DC")`
   - `validateRespCode("01")`
5. Poll: `TxnStatus(mid, orderId).executeUntilNotPending()`
6. Generate unique refId: `"refId" + RandomStringUtils.randomNumeric(13)`
7. Initiate: `initiateRefundRequest(mid, merchantKey, orderId, refId, txnAmount, txnId, "")`
8. Poll: `getRefundStatus(mid, merchantKey, refId, true).validateSuccessRefund().assertAll()`

**Expected refund initiation response:**
```json
{ "STATUS": "TXN_SUCCESS", "RESPCODE": "01", "RESPMSG": "Refund Successfull" }
```

**Test type:** E2E (UI + API) / **Priority:** P0 / **Suite:** R6 (`scripts.Refund`)

---

### Flow 2: Async refund

**Test class:** `scripts.RefundAsync`
**Test steps:**
1. Complete transaction via native/offline order factory
2. Create async refund via `RefundStatusApi` with mid, orderId, refId, txnId, refundAmount
3. Expected initial response: `resultCode = "601"` (REFUND_PENDING)
4. Poll with `RefundStatusHelper` until TXN_SUCCESS

**Async pending response:**
```json
{ "body": { "resultInfo": { "resultStatus": "PENDING", "resultCode": "601", "resultMsg": "Refund request was raised..." } } }
```

**Test type:** API / **Priority:** P0 / **Suite:** R6

---

### Flow 3: Refund status polling (V1 API)

**Test class:** `scripts.RefundStatusV1` (via `RefundStatusV1Helper`)
**Test steps:**
1. Build refund status request with mid, orderId, refId
2. Call `new RefundStatusV1Helper(mid, merchantKey, refId).validateSuccessRefund().asserAll()`
   - ⚠️ NOTE: `asserAll()` (one 't') — intentional typo in source, DO NOT fix
3. Poll: Awaitility 5s interval, 2min max

**Test type:** API / **Priority:** P1 / **Suite:** R6

---

### Flow 4: Partial refund

**Test steps:**
1. Complete full transaction
2. Initiate refund with `refundAmount < txnAmount`
3. Assert: `STATUS == "TXN_SUCCESS"`, `REFUNDAMOUNT == partialAmount`
4. Verify original order remains TXN_SUCCESS

**Test type:** API / **Priority:** P1

---

### Flow 5: Refund of failed transaction (Negative)

**Test steps:**
1. Initiate payment and fail it
2. Attempt `RefundApi` on failed orderId
3. Expected: `STATUS == "TXN_FAILURE"`, `RESPMSG` = "Invalid refund request. Kindly retry once original order is successful."

**Test type:** API (negative) / **Priority:** P1

---

### Flow 6: MasterRefund — internal refund initiation

**Test class:** `scripts.RefundTest.RefundValidation`
**Test steps:**
1. Complete TXN_SUCCESS transaction
2. Build: `new MasterRefund(MerchantType.RISK_REFUND_MID, txnId, orderId, refundAmount)`
3. Execute: `JsonPath jsonpath = masterRefund.execute().jsonPath()`
4. Assert: `STATUS == "TXN_SUCCESS"`, `RESPCODE == "01"`, `REFID != null`
5. Optional: Poll via `MasterRefundStatusApi`

**API classes:** `com.paytm.api.MasterRefund`, `com.paytm.api.MasterRefundStatusApi`
**DTO:** `com.paytm.dto.masterRefund.MasterRefundBody`
**Test type:** API / **Priority:** P1 / **Suite:** R6

---

### Flow 7: SyncRefund (Instant refund path)

**Test steps:**
1. Complete TXN_SUCCESS (settled state required)
2. `new SyncRefund()` → `syncRefund.reqSpecAsyncRiskInfo(merchant, amount, orderId, txnId)`
3. POST and assert: `body.orderId`, `body.refId != null`, `body.resultInfo.resultStatus` = PENDING or TXN_SUCCESS
4. If PENDING → poll with `RefundStatusHelper`

**API class:** `com.paytm.api.refund.SyncRefund`
**Test type:** API / **Priority:** P0

---

### Flow 8: RefundCustomSync — Google merchant custom sync

**Test class:** `scripts.GoogleRefundCustomSync`
**Test steps:**
1. Complete transaction for custom sync merchant (`MerchantType.BAJAJFN_MID_DBD`)
2. Build: `new RefundCustomSync(mid, orderId, txnId, refundAmount, jwtToken, provider)`
3. Assert: `body.acceptRefundStatus == "SUCCESS"`, `body.resultInfo.resultCode == "601"`, `body.refundId != null`
4. Poll refund status

**API class:** `com.paytm.api.RefundCustomSync`
**Test type:** API / **Priority:** P1 / **Suite:** R6

---

### Flow 9: Auto-Refund (Risk user scenario)

**Test class:** `scripts.Sprint28.AutoRefund`
**Test steps:**
1. Set user wallet balance low: `WalletHelpers.modifyBalance(user, retainAmount)`
2. Create hybrid order → pay with CC → trigger auto-refund
3. `new AutoRefundPeon(orderId).validateFundBackOrRevokeTxn(...)`
4. Assert: refund to user account, TxnStatus shows TXN_FAILURE (respCode "235")

**API classes:** `com.paytm.api.AutoRefundPeon`, `com.paytm.api.SMSPrimary`
**Test type:** E2E / **Priority:** P1 / **Suite:** R6

---

### Flow 10: InstantRefund API Suite

#### Flow 10a: RefundAccountAdd — Add refund account

**Test class:** `scripts.api.instantrefund.RefundAccountAdd`
**Test steps:**
1. POST to `Constants.savedCard.REFUND_ACCOUNT_ADD` with SSO token + account details
2. Assert: `body.resultInfo.resultStatus == "S"`, `body.assetId != null`, `body.resultCodeId == "0000"`

**Error scenarios:**
- Missing account fields → resultCodeId "1001"
- Already added → resultCodeId "2002"
- User frozen → resultCodeId "2003"

**Test type:** API / **Priority:** P1

---

#### Flow 10b: RefundAccountQuery — Query added accounts

**Test class:** `scripts.api.instantrefund.RefundAccountQuery`
**Test steps:**
1. POST to `Constants.savedCard.REFUND_ACCOUNT_QUERY` with SSO token
2. Assert: `body.resultInfo.resultStatus == "S"`, `body.refundAccounts.size() >= 1`

**Error scenarios:** No account → resultCodeId "2007"; Invalid token → "1001"
**Test type:** API / **Priority:** P1

---

#### Flow 10c: RefundConsultView — Consult refund destinations

**Test class:** `scripts.api.instantrefund.RefundConsultView`
**Preconditions:** DC/CC/NB transaction completed; refund account added; merchant `impsInstantRefund.enabled = true`
**Test steps:**
1. POST to `/refund/REFUND_VIEW_CONSULT` with orderId + refundAmount + SSO token
2. Assert `body.refundConsultViews` has 3 items: `[TO_SOURCE, TO_VPA, TO_INSTANT]`
3. DC txn: `enableStatus[2] = true` (instant enabled)
4. CC txn: `enableStatus[2] = false` (instant NOT supported)

**Error scenarios:**
- Refund > txn amount → resultCodeId "2008"
- No account added → `enableStatus[2] = false`

**Test type:** API / **Priority:** P1

---

### Flow 11: Risk-blocked refund

**Test class:** `scripts.RefundTest.RefundValidation.validateriskrefundforRiskUser()`

**Risk gating rules:**
| Condition | Result |
|-----------|--------|
| Risk user (any amount) | BLOCKED → resultCode 680 |
| Non-risk user, amount > 50k | BLOCKED → resultCode 680 |
| Non-risk user, amount ≤ 50k | PENDING → resultCode 601 |

**Assert BLOCKED:** `resultStatus == "TXN_FAILURE"`, `resultCode == "680"`, `resultMsg == "Refund rejected by Paytm due to risk checks"`

**Test type:** API / **Priority:** P1 / **Suite:** R6

---

## State Machine

```
[TXN_SUCCESS Order]
       ├──[SyncRefund]────────► [TXN_SUCCESS] (immediate)
       └──[AsyncRefund / StandardRefund]────► [PENDING (601)]
                                                     │
                                         [RefundStatusHelper: 5s poll, 2min max]
                                                     │
                                          ┌──────────┴──────────┐
                                     [TXN_SUCCESS]        [TXN_FAILURE]
[TXN_FAILURE Order]
       └──[Refund Attempted]──► [TXN_FAILURE / Invalid refund msg]
```

---

## DB Tables

| Table | Purpose | When to query |
|-------|---------|---------------|
| `PGPDB.REFUND` | Refund records | Verify refund created correctly |
| `PGPDB.ORDERS` | Order status | Confirm TXN_SUCCESS before refund |
| `PGPDB.FF4J_FEATURES` | Feature flags | Check AUTO_REFUND_PEON_ENABLED, IMPS_INSTANT_REFUND |
| `PGPDB.MERCHANT_PREFERENCES` | Merchant config | Verify refund-related preferences |

---

## Key Constants

| Constant | Usage |
|----------|-------|
| `MerchantType.PGOnly_PG2_Refund` | Standard refund merchant |
| `MerchantType.RISK_REFUND_MID` | Risk-blocked merchant |
| `Label.RISKREFUNDUSER` | Risk user label |
| `Constants.Refund.ASYNC_REFUND` | `/refund/HANDLER_INTERNAL/ASYNC_REFUND` |
| `Constants.Refund.REFUND_STATUS` | `/refund/HANDLER_INTERNAL/REFUND_STATUS` |
| `Constants.savedCard.REFUND_ACCOUNT_ADD` | Instant refund account add endpoint |

---

## Known Gotchas

1. **Checksum required:** All `RefundApi` calls need `PGPUtil.getChecksum(merchantKey, treemap)`
2. **refId uniqueness:** Reusing refId → "REFUND_ALREADY_EXIST"
3. **Async vs Sync:** Most refunds are async (PENDING) — always poll with `RefundStatusHelper`
4. **RefundStatusV1Helper typo:** Uses `.asserAll()` (one 't') — intentional; NEVER fix
5. **CC instant refund:** CC txns cannot be refunded to instant bank account; only DC and NB
6. **Risk amount gating:** >50k → blocked regardless of user type
7. **postConvFlag:** Empty string `""` = standard REFUND; non-empty = special TXNTYPE

---

## API Response Status Codes

| resultCode | resultStatus | Meaning |
|-----------|------------|---------|
| 01 | TXN_SUCCESS | Refund successful (sync) |
| 601 | PENDING | Async refund pending — poll |
| 680 | TXN_FAILURE | Risk blocked |
| 1001 | F | Request validation failed |
| 2002 | F | Account already added |
| 2007 | F | No refund account found |
| 2008 | F | Refund amount exceeds txn amount |

---

## Test Suite Coverage (R6)

| Test Class | Type | Priority |
|-----------|------|----------|
| `scripts.Refund` | E2E (UI + API) | P0 |
| `scripts.RefundAsync` | API | P0 |
| `scripts.RefundStatusV1` | API | P1 |
| `scripts.RefundHelperImplTests` | Unit | P1 |
| `scripts.Sprint28.AutoRefund` | E2E | P1 |
| `scripts.GoogleRefundCustomSync` | API | P1 |
| `scripts.api.instantrefund.RefundAccountAdd` | API | P1 |
| `scripts.api.instantrefund.RefundAccountQuery` | API | P1 |
| `scripts.api.instantrefund.RefundConsultView` | API | P1 |
| `scripts.RefundTest.RefundValidation` | API | P1 |
