# Cross-Service E2E Flows

**Purpose:** Documents end-to-end payment flows that span multiple services. Use this alongside individual service `flows.md` files when generating E2E or integration-level test cases.

**Skill key:** `e2e`
**Suite files:** R1–R10 (all suites touch at least 2 services)

---

## System Architecture Overview

```
Merchant/App
    │
    ▼
[THEIA]  ←── InitiateTransaction / FetchPayOptions / FetchNBPaymentChannels / VPAValidate
    │         CloseOrder / SendOtp / ApplyPromo / FetchBinDetail / FetchBalance
    │
    ▼
[ACQUIRING / PAYMENTS layer]
    │         ProcessTxnV1 / ProcessNBTxn / HostedPage
    │
    ├─── CC / DC ───► [HDFC / AXIS gateway]
    │
    ├─── NB  ───────► [INSTAPROXY] ───► [Bank NetBanking]
    │                     │
    │              ESN + callback (pipe-separated)
    │
    ├─── UPI ───────► [UPI-PSP-PROCESSOR] ───► [NPCI / VPA]
    │                     │
    │              CollectRequest / StaticQR / ConsultFee
    │
    ├─── WALLET ────► [Paytm Wallet]
    │
    └─── POSTPAID ──► [PostPaid Engine]
         │
         ▼
    [PGPDB.ORDERS / TRANSACTIONS]   ←── source of truth
         │
         ▼
    [MERCHANT-STATUS] ← merchant polls (TxnStatus / GetPaymentStatus / OrderStatusV2)
         │
         ▼
    [REFUND-SERVICE]  ← optional post-payment (RefundApi / SyncRefund / InstantRefund)
```

---

## Cross-Flow Data Dictionary

| Variable | Produced By | Consumed By | Notes |
|----------|------------|-------------|-------|
| `orderId` | `OrderFactory.build()` | All services | Merchant-generated, unique per test method |
| `txnToken` | Theia `InitiateTransaction` | Theia subsequent APIs, ProcessTxn | Expires 15 min — MUST generate per test method |
| `mid` | `MerchantType` constant | All services | From `orderDTO.getMID()` |
| `merchantKey` | `MerchantType` constant | Checksum, TxnStatus, RefundApi | From `LocalConfig` |
| `txnId` | PG success response | MerchantStatus, RefundApi | From `TXNID` in response / DB |
| `bankTxnId` | Bank/gateway response | MerchantStatus | From `BANKTXNID` / `bankTxnId` |
| `refId` | Test-generated | RefundApi (idempotency key) | `"refId" + RandomStringUtils.randomNumeric(13)` |
| `refundId` | Refund API response | RefundStatus polling | From `REFID` in initiation response |
| `ExtSN` (ESN) | Instaproxy `getEsn()` | Instaproxy callback | Required for NB redirect completion |
| `udf3` | Refund test setup | Log validation | Contains pipe-separated refund metadata |
| `checksum` | `PGPUtil.getChecksum(key, treemap)` | All signed API calls | Must be re-computed per request |
| `ssoToken` | `UserHelper.getSSOToken(user)` | InstantRefund, RefundAccountAdd | Per-user session token |

---

## E2E Flow 1: NB Payment — PG2 Path

**Services:** Theia → Acquiring/ProcessTxnNB → Instaproxy → Bank → MerchantStatus
**Suite:** R6 / `scripts.api.NetBanking.NBPG2` / **Priority:** P0
**Merchant:** `MerchantType.PGOnly` or `AddnPay`

### Step-by-step

```
1. Theia: InitiateTransaction
   → POST /theia/api/v1/initiateTransaction
   → Response: txnToken

2. Theia: FetchNBPaymentChannels
   → POST /theia/api/v1/fetchNBPaymentChannels (token: txnToken)
   → Response: list of NB channels (assert HDFC present, isEnabled=true)

3. Acquiring: ProcessTxnNB
   → POST with {txnToken, bankCode, isHosted=false}
   → Response: bankURL (redirect URL), ESN

4. Instaproxy: Simulate bank redirect
   → GET bankURL (in test: mock via payment-mocks)
   → Bank processes → callback to instaproxy

5. Instaproxy: Callback received
   → Pipe-separated format: MID|ESN|Amount|Timestamp|Status|TXNID|ORDERID|...
   → Status = SUCCESS

6. Instaproxy: getEsn() + confirmPayment
   → Internal confirmation

7. MerchantStatus: Poll TxnStatus
   → new TxnStatus(mid, orderId).executeUntilNotPending()
   → Assert STATUS == "TXN_SUCCESS", RESPCODE == "01", BANKTXNID non-empty

8. Optional: GetPaymentStatus
   → Assert body.resultInfo.resultStatus == "TXN_SUCCESS"
   → Assert body.paymentMode == "NB"
```

### Java Code Pattern

```java
// Step 1-2: Theia
OrderDTO orderDTO = new OrderFactory.PGOnly(Constants.MerchantType.AddnPay, theme).build();
String txnToken = new InitiateTransaction(orderDTO).execute().jsonPath().getString("body.txnToken");

Response nbChannels = new FetchNBPaymentChannels(txnToken).execute();
assertThat(nbChannels.jsonPath().getBoolean("body.paymentModeData.netBankingPaymentMode.isEnabled")).isTrue();

// Step 3: ProcessTxn
Response processResp = new ProcessNBTxn(txnToken, "HDFCBANK").execute();
String bankUrl = processResp.jsonPath().getString("body.bankUrl");
String esn = new InstaHelper().getEsn(mid, orderId);

// Step 7: MerchantStatus
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
         .validateBankTxnId(ValidationType.NON_EMPTY)
         .validatePaymentMode("NB")
         .AssertAll();
```

---

## E2E Flow 2: CC Payment — PG2 Path

**Services:** Theia → Acquiring → HDFC Gateway → MerchantStatus
**Suite:** R6 / `scripts.api.CC.CC_PG2` / **Priority:** P0
**Merchant:** `MerchantType.PGOnly`

### Step-by-step

```
1. Theia: InitiateTransaction → txnToken
2. Theia: FetchBinDetail (optional — for CC BIN validation)
   → POST /theia/api/v1/fetchBinDetail?bin=411111
   → Assert: cardScheme, bankName, isInternational
3. Acquiring: ProcessTxnCC
   → POST with {txnToken, cardNumber, cvv, expiry, cardHolderName}
   → Response: OTP/3DS redirect or TXN_SUCCESS (for test cards bypassing 3DS)
4. Gateway: 3DS OTP simulation (payment-mocks)
5. Callback: acquiring receives SUCCESS from gateway
6. MerchantStatus: TxnStatus
   → validateStatus("TXN_SUCCESS"), validateGatewayName("HDFC"), validatePaymentMode("CC")
   → validateCardScheme("VISA") or "MC"
7. GetPaymentStatus:
   → body.cardScheme non-empty, body.rrnCode non-empty, body.gatewayName == "HDFC"
```

### Assertions

```java
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
         .validateTxnId(ValidationType.NON_EMPTY)
         .validateBankTxnId(ValidationType.NON_EMPTY)
         .validateGatewayName("HDFC")
         .validatePaymentMode("CC")
         .validateRespCode("01")
         .AssertAll();

GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
    orderDTO.getORDER_ID(), orderDTO.getMID(), Constants.MerchantType.AddnPay.getKey()
).build();
Response msResp = new GetPaymentStatus(dto).execute();
assertThat(msResp.jsonPath().getString("body.resultInfo.resultStatus")).isEqualToIgnoringCase("TXN_SUCCESS");
assertThat(msResp.jsonPath().getString("body.cardScheme")).isNotEmpty();
assertThat(msResp.jsonPath().getString("body.rrnCode")).isNotEmpty();
```

---

## E2E Flow 3: DC Payment — PG2 Path

**Services:** Theia → Acquiring → Gateway → MerchantStatus
**Suite:** R6 / `scripts.api.Debitcard.PG2Debitcard` / **Priority:** P0

### Key Differences from CC

```
- paymentMode: "DC" (not "CC")
- cardScheme may be "RUPAY" for domestic DC
- Instant refund IS supported for DC (unlike CC)
- FetchBinDetail: isDebit=true in response
- OrderModifyExtendInfo log entry: contains DC-specific routing info
```

### Step-by-step (same as CC with DC card)

```java
PaymentDTO paymentDTO = PaymentDTO.DEBIT_CARD;  // DC test card
// ... same flow as CC but:
txnStatus.validatePaymentMode("DC").AssertAll();
// Post-payment: DC supports instant refund
assertThat(refundConsultView.jsonPath().getBoolean("body.refundConsultViews[2].enableStatus")).isTrue();
```

---

## E2E Flow 4: Wallet Payment — PG2 Path

**Services:** Theia → Acquiring → Paytm Wallet → MerchantStatus
**Suite:** R6 / `scripts.api.Wallet.PG2Wallet` / **Priority:** P0
**Merchant:** Wallet-enabled `MerchantType`

### Step-by-step

```
1. Theia: InitiateTransaction → txnToken
2. Theia: FetchPayOptions → assert WALLET enabled
3. Acquiring: ProcessWallet
   → POST with {txnToken, paymentMode: "WALLET"}
   → QR code or direct debit
4. ESN: getEsn(mid, orderId)
5. Callback: Wallet engine → instaproxy callback with SUCCESS
6. MerchantStatus: validateStatus("TXN_SUCCESS"), validatePaymentMode("WALLET")
```

### Retry idempotency

```java
// Same orderId, different refId — second refund call should not create duplicate
String refId1 = "refId" + RandomStringUtils.randomNumeric(13);
String refId2 = "refId" + RandomStringUtils.randomNumeric(13);
initiateRefundRequest(mid, key, orderId, refId1, amount, txnId, "");  // OK
initiateRefundRequest(mid, key, orderId, refId2, amount, txnId, "");  // Should fail with REFUND_ALREADY_EXIST or same result
```

---

## E2E Flow 5: PostPaid Payment — PG2 Path

**Services:** Theia → Acquiring → PostPaid Engine → MerchantStatus
**Suite:** R6 / `scripts.api.PostPaid.PG2PostPaid` / **Priority:** P0
**Merchant:** PostPaid-enabled

### Step-by-step

```
1. Theia: InitiateTransaction → txnToken
2. Theia: FetchPayOptions → assert POSTPAID enabled, creditLimit > 0
3. Acquiring: ProcessPostPaid
   → POST with {txnToken, paymentMode: "POSTPAID"}
4. PostPaid Engine: credit check → approval → deduction
5. Callback: SUCCESS
6. MerchantStatus: validatePaymentMode("POSTPAID"), validateStatus("TXN_SUCCESS")
```

---

## E2E Flow 6: Hybrid Payment (Wallet + Card fallback)

**Services:** Theia → Acquiring → Wallet (primary) + CC/DC (top-up if wallet insufficient)
**Suite:** R10 / `scripts.PureHybrid.PureHybrid` / **Priority:** P0

### Step-by-step

```
1. Set user wallet balance BELOW txnAmount
   → WalletHelpers.modifyBalance(user, lowAmount)
2. Theia: InitiateTransaction (hybrid merchant) → txnToken
3. Acquiring: ProcessHybrid
   → wallet deduct (partial) → card charge (remainder)
   → Two child transactions created
4. MerchantStatus: Parent TxnStatus → TXN_SUCCESS
5. Validate child transactions exist:
   → TxnStatusList query: TXN_LIST size >= 2
   → One WALLET child, one CC child
6. Refund: Must refund full amount (wallet + card shares)
```

### Key assertions

```java
// Parent
txnStatus.validateStatus("TXN_SUCCESS").validatePaymentMode("HYBRID").AssertAll();

// Children via TxnStatusList
Response listResp = PGPHelpers.executeTxnStatusList(mid, merchantKey, orderId, "ALL");
List<String> txnIds = listResp.jsonPath().getList("TXN_LIST.TXNID");
assertThat(txnIds.size()).isGreaterThanOrEqualTo(2);
```

---

## E2E Flow 7: Payment → MerchantStatus Query (Standard Pattern)

**Services:** Any payment service → MerchantStatus
**Priority:** P0 (embedded in all payment flows)

### Standard polling pattern

```java
// After UI or API payment completes:

// Step 1: TxnStatus (flat response)
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();         // polls until not PENDING (5s, 2min max)
txnStatus.validateStatus("TXN_SUCCESS")
         .validateTxnId(ValidationType.NON_EMPTY)
         .validateBankTxnId(ValidationType.NON_EMPTY)
         .validateOrderid(orderId)
         .validateTxnAmount(expectedAmount)
         .validateRespCode("01")
         .validatePaymentMode("CC")         // adjust per mode
         .AssertAll();

// Step 2: GetPaymentStatus (nested response)
GetPaymentStatusDTO gpsDto = new GetPaymentStatusDTO.Builder(
    orderId, mid, merchantKey
).build();
Response gpsResp = new GetPaymentStatus(gpsDto).execute();
assertThat(gpsResp.jsonPath().getString("body.resultInfo.resultStatus")).isEqualToIgnoringCase("TXN_SUCCESS");
assertThat(gpsResp.jsonPath().getString("body.txnId")).isNotEmpty();
assertThat(gpsResp.jsonPath().getString("body.orderId")).isEqualToIgnoringCase(orderId);

// Step 3 (optional): OrderStatusV2 (JWT-signed, CheckoutJS)
Response osv2 = new OrderStatus().getOrderStatus(mid, orderId);
assertThat(osv2.jsonPath().getString("body.txnStatus")).isEqualToIgnoringCase("TXN_SUCCESS");
assertThat(osv2.jsonPath().getString("body.mid")).isEqualToIgnoringCase(mid);
```

### Critical: Never mix response shape assertions

| API | Correct path | WRONG path |
|-----|-------------|-----------|
| `TxnStatus` | `STATUS` (root flat) | ~~`body.resultInfo.resultStatus`~~ |
| `GetPaymentStatus` | `body.resultInfo.resultStatus` | ~~`STATUS`~~ |
| `OrderStatusV2` | `body.txnStatus` | ~~`STATUS`~~ or ~~`body.resultInfo.resultStatus`~~ |

---

## E2E Flow 8: Payment → CloseOrder

**Services:** Any payment initiation → Theia (CloseOrder)
**Suite:** R2 / `scripts.api.theia.CloseOrder` / **Priority:** P1

### Two sub-scenarios

#### 8a: Close PENDING order (cancel before payment)

```java
// 1. Initiate transaction
OrderDTO orderDTO = new OrderFactory.PGOnly(theme).build();
String txnToken = new InitiateTransaction(orderDTO).execute()
    .jsonPath().getString("body.txnToken");

// 2. Do NOT complete payment — close immediately
Response closeResp = new CloseOrder(txnToken).execute();
assertThat(closeResp.jsonPath().getString("body.resultInfo.resultStatus"))
    .isEqualToIgnoringCase("S");
assertThat(closeResp.jsonPath().getString("body.resultInfo.resultCode")).isEqualTo("0000");

// 3. Verify order is closed (MerchantStatus shows FAILED or order not active)
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.execute();
assertThat(txnStatus.getStatus()).isIn("TXN_FAILURE", "PENDING");
```

#### 8b: Cannot close COMPLETED order

```java
// After TXN_SUCCESS — CloseOrder should fail gracefully
Response closeAfterPayment = new CloseOrder(txnToken).execute();
// txnToken invalidated after completion — expect error
assertThat(closeAfterPayment.jsonPath().getString("body.resultInfo.resultCode"))
    .isNotEqualTo("0000");
```

---

## E2E Flow 9: Payment → Refund (Full Lifecycle)

**Services:** Payment (CC/DC/NB/Wallet) → MerchantStatus → Refund-Service → RefundStatus polling
**Suite:** R6 / `scripts.Refund` / **Priority:** P0

### Complete lifecycle

```java
// === PHASE 1: Complete payment ===
OrderDTO orderDTO = new OrderFactory.PGOnly(
    MerchantType.PGOnly_PG2_Refund, theme
).setTXN_AMOUNT("100").build();
new CheckoutPage().createOrder(orderDTO);
CashierPageFactory.getCashierPage(theme).payBy(Constants.PayMode.CC, paymentDTO);
new ResponsePage().waitUntilLoads();

// === PHASE 2: Confirm payment via MerchantStatus ===
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll();
String txnId = txnStatus.getTxnId();

// === PHASE 3: Initiate refund ===
String refId = "refId" + RandomStringUtils.randomNumeric(13);
Response refundResp = initiateRefundRequest(
    orderDTO.getMID(),
    LocalConfig.MERCHANT_KEY,
    orderDTO.getORDER_ID(),
    refId,
    "100",      // full refund
    txnId,
    ""          // postConvFlag empty = standard refund
);
assertThat(refundResp.jsonPath().getString("STATUS")).isEqualTo("TXN_SUCCESS");
assertThat(refundResp.jsonPath().getString("RESPCODE")).isEqualTo("01");

// === PHASE 4: Poll refund status ===
getRefundStatus(orderDTO.getMID(), LocalConfig.MERCHANT_KEY, refId, true)
    .validateSuccessRefund()
    .assertAll();
```

### Async refund variant (most common)

```java
// Initial response may be PENDING (601)
assertThat(refundInitResp.jsonPath().getString("body.resultInfo.resultCode")).isIn("01", "601");

// Poll with Awaitility
await().atMost(2, MINUTES).pollInterval(5, SECONDS).until(() -> {
    String status = getRefundStatus(mid, key, refId, false)
        .jsonPath().getString("body.resultInfo.resultStatus");
    return "TXN_SUCCESS".equalsIgnoreCase(status);
});
```

### Partial refund variant

```java
// txnAmount = 100, refund only 40
Response partialRefund = initiateRefundRequest(mid, key, orderId, refId, "40", txnId, "");
assertThat(partialRefund.jsonPath().getString("REFUNDAMOUNT")).isEqualTo("40");
// Original order STILL shows TXN_SUCCESS — not reversed
TxnStatus afterPartial = new TxnStatus(mid, orderId);
afterPartial.execute();
assertThat(afterPartial.getStatus()).isEqualTo("TXN_SUCCESS");
```

---

## E2E Flow 10: Native API Full Payment

**Services:** Theia (InitiateTransaction) → Acquiring (ProcessTxnV1) → All channels
**Suite:** R10 / `scripts.Native.*` / **Priority:** P0

### Channel variants

| Channel | ProcessTxn API | Callback / Response |
|---------|---------------|-------------------|
| CC | ProcessTxnV1 (card params) | Synchronous |
| DC | ProcessTxnV1 (card params) | Synchronous |
| NB | ProcessTxnV1 (bankCode) | Async → callback |
| UPI | ProcessTxnV1 (vpa) | UPI collect → NPCI callback |
| WALLET | ProcessTxnV1 (paymentMode=WALLET) | Synchronous |

### Native CC pattern

```java
// InitiateTransaction
OrderDTO order = new OrderFactory.PGOnly(MerchantType.AddnPay, Theme.PG_NATIVE).build();
Response initResp = new InitiateTransaction(order).execute();
String txnToken = initResp.jsonPath().getString("body.txnToken");

// ProcessTxnV1 (native — no browser)
Response processResp = new ProcessTxnV1Builder()
    .setTxnToken(txnToken)
    .setPaymentMode("CC")
    .setCardNumber("4111111111111111")
    .setCvv("123")
    .setExpiry("01/25")
    .setCardHolder("Test User")
    .build()
    .execute();

// Sync success (test cards bypass OTP)
assertThat(processResp.jsonPath().getString("body.resultInfo.resultStatus"))
    .isEqualToIgnoringCase("S");
assertThat(processResp.jsonPath().getString("body.txnStatus"))
    .isEqualToIgnoringCase("TXN_SUCCESS");
String txnId = processResp.jsonPath().getString("body.txnId");

// MerchantStatus confirm
new TxnStatus(order.getMID(), order.getORDER_ID())
    .executeUntilNotPending()
    .validateStatus("TXN_SUCCESS")
    .AssertAll();
```

---

## E2E Flow 11: UPI Payment Full Path

**Services:** Theia → UPI-PSP-Processor → NPCI → MerchantStatus
**Suite:** R1 / `scripts.api.UpiPsp.*` / **Priority:** P0

### UPI Collect (VPA-based)

```java
// 1. Initiate
OrderDTO order = new OrderFactory.PGOnly(MerchantType.UPI_MERCHANT, theme).build();
String txnToken = new InitiateTransaction(order).execute()
    .jsonPath().getString("body.txnToken");

// 2. VPA Validate
Response vpaResp = new VPAValidate(txnToken, "success@paytm").execute();
assertThat(vpaResp.jsonPath().getString("body.resultInfo.resultCode")).isEqualTo("0000");
assertThat(vpaResp.jsonPath().getBoolean("body.isValidVPA")).isTrue();

// 3. ProcessUPI (Collect request to NPCI)
Response collectResp = new ProcessUpiCollect(txnToken, "success@paytm").execute();
assertThat(collectResp.jsonPath().getString("body.resultInfo.resultStatus")).isEqualToIgnoringCase("S");

// 4. NPCI callback simulation (payment-mocks)
// Callback auto-received in test environment

// 5. Poll MerchantStatus
new TxnStatus(order.getMID(), order.getORDER_ID())
    .executeUntilNotPending()
    .validateStatus("TXN_SUCCESS")
    .validatePaymentMode("UPI")
    .AssertAll();
```

### UPI ConsultFee flow (pre-payment)

```java
// Before initiating UPI payment, consult fee
Response feeResp = new ConsultFeeApi(txnToken, "UPI_SAVINGS").execute();
assertThat(feeResp.jsonPath().getString("body.resultInfo.resultCode")).isEqualTo("0000");
// Fee displayed to user before confirmation
Double feeAmount = feeResp.jsonPath().getDouble("body.feeData.feeAmount");
assertThat(feeAmount).isGreaterThanOrEqualTo(0.0);
```

---

## Service Dependency Map

```
┌─────────────────────────────────────────────────────────┐
│ Flow          │ Theia │ Insta │ UPI-PSP │ Merchant- │ Refund │
│               │       │       │         │ Status    │        │
├───────────────┼───────┼───────┼─────────┼───────────┼────────┤
│ NB Payment    │  req  │  req  │         │   opt     │        │
│ CC Payment    │  req  │       │         │   req     │        │
│ DC Payment    │  req  │       │         │   req     │        │
│ UPI Payment   │  req  │       │   req   │   req     │        │
│ Wallet Payment│  req  │  opt  │         │   req     │        │
│ Hybrid        │  req  │  opt  │         │   req     │        │
│ Refund        │       │       │         │   req     │  req   │
│ CloseOrder    │  req  │       │         │   opt     │        │
└─────────────────────────────────────────────────────────┘
```

### Approximate latencies (test environment)

| Operation | Expected Latency | Max Wait |
|-----------|-----------------|----------|
| InitiateTransaction | < 500ms | 2s |
| ProcessTxn (CC/DC sync) | < 2s | 5s |
| NB Bank redirect + callback | 5-15s | 60s |
| UPI Collect + callback | 10-30s | 120s |
| TxnStatus (not pending) | 1-3 polls | 2 min |
| Refund initiation | < 1s | 5s |
| Refund settlement (async) | 30s-5min | 10 min |

---

## Common Test Execution Patterns

### Pattern 1: UI + API verify (most common for P0)

```java
// UI completes payment
new CheckoutPage().createOrder(orderDTO);
CashierPageFactory.getCashierPage(theme).payBy(payMode, paymentDTO);
new ResponsePage().waitUntilLoads().assertSuccess();

// API verifies
new TxnStatus(mid, orderId).executeUntilNotPending()
    .validateStatus("TXN_SUCCESS").AssertAll();
```

### Pattern 2: Pure API (faster, for P1 variants)

```java
// No browser — use InitiateTransaction + ProcessTxnV1
String txnToken = new InitiateTransaction(orderDTO).execute()
    .jsonPath().getString("body.txnToken");
new ProcessTxnV1(txnToken, paymentData).execute();
// Poll TxnStatus directly
```

### Pattern 3: API negative (input validation)

```java
// Bad input → check error response (always HTTP 200, error in body)
Response resp = someApi.withBadInput().execute();
assertThat(resp.statusCode()).isEqualTo(200);
assertThat(resp.jsonPath().getString("body.resultInfo.resultCode")).isEqualTo("expected_error_code");
```

### Pattern 4: Feature-flag gated

```java
@BeforeClass
void checkFeatureFlag() {
    assumeTrue(
        DB.isFeatureEnabled("PGPDB.FF4J_FEATURES", "featureName"),
        "Feature flag disabled — skipping test"
    );
}
```

---

## API Classes Quick Reference

| Flow Step | Java API Class | Package |
|-----------|--------------|---------|
| Initiate txn | `InitiateTransaction` | `com.paytm.api.theia` |
| Fetch pay options | `FetchPayOptions` | `com.paytm.api.theia` |
| Fetch NB channels | `FetchNBPaymentChannels` | `com.paytm.api.theia` |
| Validate VPA | `VPAValidate` | `com.paytm.api.theia` |
| Close order | `CloseOrder` | `com.paytm.api.theia` |
| Apply promo | `ApplyPromo` | `com.paytm.api.theia` |
| Fetch BIN | `FetchBinDetail` | `com.paytm.api.theia` |
| Process NB | `ProcessNBTxn` | `com.paytm.api.acquiring` |
| Process CC/DC | `ProcessTxnV1` | `com.paytm.api.acquiring` |
| Insta ESN | `InstaHelper.getEsn()` | `com.paytm.helpers` |
| UPI ConsultFee | `ConsultFeeApi` | `com.paytm.api.upiPsp` |
| TxnStatus | `TxnStatus` | `com.paytm.api` |
| GetPaymentStatus | `GetPaymentStatus` | `com.paytm.api` |
| OrderStatusV2 | `OrderStatus` | `com.paytm.api` |
| TxnStatusList | `PGPHelpers.executeTxnStatusList()` | `com.paytm.helpers` |
| Refund initiate | `RefundApi` / `initiateRefundRequest()` | `com.paytm.api` |
| Refund status | `RefundStatusHelper` | `com.paytm.helpers` |
| Sync refund | `SyncRefund` | `com.paytm.api.refund` |
| Instant refund add | `RefundAccountAdd` | `com.paytm.api.refund` |
| Instant refund view | `RefundConsultView` | `com.paytm.api.refund` |

---

## Merchant Type → Flow Mapping

| `MerchantType` | Use in flows |
|---------------|-------------|
| `AddnPay` | Standard CC/DC/NB, MerchantStatus queries |
| `PGOnly` | Basic PG-only flows |
| `PGOnly_PG2_Refund` | Any refund E2E |
| `RISK_REFUND_MID` | Risk-blocked refund tests |
| `UPI_MERCHANT` | UPI collect / VPA flows |
| `NATIVE_HYBRID` | Native + CheckoutJS hybrid |
| `BIN_IN_RESPONSE_ADDNPAY` | CC BIN-in-response flows |
| `BAJAJFN_MID_DBD` | Google custom sync refund |

---

## Gotchas Across Service Boundaries

1. **txnToken expiry:** 15 min — never reuse across test methods; always `@BeforeMethod` or inline
2. **orderId uniqueness:** Each test method must generate a unique orderId — `OrderFactory.build()` does this automatically
3. **TxnStatus polling before refund:** Always poll `executeUntilNotPending()` — refund on PENDING order fails
4. **Checksum per-request:** Never cache checksum between API calls — regenerate for every signed request
5. **RefundStatusV1Helper:** `asserAll()` (one 't') — intentional typo, never fix
6. **HTTP 200 for errors:** All PG APIs return HTTP 200 even for errors — always check body codes
7. **MerchantStatus READ-ONLY:** It cannot be used to alter transaction state — always set state via payment APIs first
8. **Hybrid refund:** Must refund full amount covering both wallet and card portions
9. **Instant refund:** CC txns CANNOT use instant bank account; only DC and NB qualify
10. **UPI rate limiting:** `VPAValidate` max 5 calls per VPA — 6th returns resultCode 429
