# Business Flows: theia

**Service:** `theia` (Bitbucket repo: theia)
**Purpose:** Payment UI layer and checkout orchestrator — exposes APIs for merchant checkout
page rendering, payment option fetching, promo/EMI application, OrderPay (seamless), and
QR-based payment flows.

---

## Core Flows

### Flow 1: Seamless OrderPay — CC payment (Happy Path)

**Preconditions:**
- Valid merchant with seamless integration (MID, KEY configured)
- Order created and txnToken available

**Test steps:**
1. Create order via `OrderFactory` to get `orderId`, `txnAmount`
2. Construct `OrderPay(MerchantType.PGOnly_PG2_Refund, orderId, txnAmount, "CC", bankCode)`
   — constructor computes and sets checksum/signature internally
3. Execute `orderPay.execute()`
4. Assert HTTP 200
5. Assert response body contains `body.resultInfo.resultStatus` == "TXN_SUCCESS" OR redirects to payment page

**Path:** `Constants.NativeAPIResourcePath.THEIA_ORDER_PAY` = `/theia/api/v1/order/pay`
**API class:** `com.paytm.api.theia.OrderPay`

**Test type:** API / E2E
**Priority:** P0

---

### Flow 2: FetchMerchantInfo — merchant config validation

**Preconditions:** MID exists and is active

**Test steps:**
1. Call `FetchMerchantInfo` with MID
2. Assert HTTP 200
3. Assert merchant name, website, and payment modes are non-null

**Path:** `Constants.NativeAPIResourcePath.VALIDATE_AND_FETCH_MERCHANT_INFO`
**API class:** `com.paytm.api.theia.FetchMerchantInfo`

**Test type:** API
**Priority:** P1

---

### Flow 3: ApplyPromo — promo/offer application

**Preconditions:**
- Valid promo code exists for merchant and transaction
- `txnToken` available (from initiateTransaction response)

**Test steps:**
1. Call `ApiV1ApplyPromo` or `ApplyPromoV2Api` with promo code and txnToken
2. Assert HTTP 200
3. Assert discount amount is applied correctly in response
4. Verify `promoStatus` == "APPLIED"

**API classes:** `com.paytm.api.theia.ApiV1ApplyPromo`, `com.paytm.api.theia.ApplyPromoV2Api`
**Paths:** `Constants.NativeAPIResourcePath.APPLY_PROMO_V1` / `APPLY_PROMO_V2`

**Test type:** API
**Priority:** P1

---

### Flow 4: FetchCardDetails — saved card fetching

**Preconditions:**
- User has saved cards for the MID
- Valid txnToken from initiateTransaction

**Test steps:**
1. Call `FetchCardDetails` with txnToken and custId
2. Assert HTTP 200
3. Assert saved card list is non-empty
4. Assert card masking is correct (only last 4 digits visible)

**API class:** `com.paytm.api.theia.FetchCardDetails`
**Path:** `Constants.NativeAPIResourcePath.FETCH_CARD_DETAILS`

**Test type:** API
**Priority:** P1

---

### Flow 5: QR Create and payment

**Preconditions:**
- Merchant has QR payment enabled
- UPI PSP configured

**Test steps:**
1. Call `TheiaApiQrCreate` to generate QR for the order
2. Assert HTTP 200 and QR data in response
3. Simulate UPI payment callback via instaproxy
4. Poll `Txnstatushandlerinternal` until not PENDING
5. Assert TXN_SUCCESS

**API classes:** `com.paytm.api.theia.TheiaApiQrCreate`, `com.paytm.api.theia.Txnstatushandlerinternal`
**Path:** `Constants.NativeAPIResourcePath.THEIA_API_V1_QR_CREATE`

**Test type:** API + integration
**Priority:** P0

---

### Flow 6: FetchUserPaymentModeStatus — payment mode eligibility

**Preconditions:** Valid custId and MID

**Test steps:**
1. Call `FetchUserPaymentModeStatus` with MID, custId, txnAmount
2. Assert HTTP 200
3. Assert enabled payment modes include at least CC, DC, NB, UPI, WALLET

**API class:** `com.paytm.api.theia.FetchUserPaymentModeStatus`
**Path:** `Constants.NativeAPIResourcePath.FETCH_USER_PAYMENT_MODES`

**Test type:** API
**Priority:** P2

---

## State Machine

```
[Order Created]
       │
       ▼
[InitiateTransaction → txnToken]
       │
       ▼
[FetchPaymentOptions / FetchMerchantInfo]
       │
       ├──[CC/DC]──► [OrderPay (seamless)] ──► [Bank 3DS] ──► [BankResponse] ──► [TXN_SUCCESS]
       │
       ├──[UPI]────► [QR Create / UPI intent] ──► [Instaproxy callback] ──► [TXN_SUCCESS]
       │
       ├──[Promo]──► [ApplyPromo] ──► [discountAmount applied] ──► [proceed to pay]
       │
       └──[Cancel]──► [CloseOrder] ──► [TXN_FAILURE]
```

---

## DB Tables

| Table | Purpose | When to query |
|-------|---------|---------------|
| `PGPDB.FF4J_FEATURES` | Feature flags for payment modes, promo | `@BeforeClass` for conditional tests |
| `PGPDB.ORDERS` | Order state + txnToken validity | Verify txnToken not expired |

---

## Config Dependencies

- `LocalConfig.PGP_HOST` — base URI for theia API calls
- `Constants.NativeAPIResourcePath.*` — all theia path constants
- `Constants.MerchantType.*` — MID and KEY for checksum generation in OrderPay
- `LocalConfig.JWT_KEY` — for JWT-signed theia v2 endpoints

## Deployment Configuration (Jenkins / QACopilot deploy)

- **Java version:** `8` — Jenkins deploy job receives `javaVersion=java8`
- **Deploy job:** `Deploy-theia-service-e2e`
- **QACopilot command:** `python main.py deploy PG-XXXX --service theia --env qa12`

---

## Known Edge Cases

1. **Signature computation**: `OrderPay` constructor computes checksum internally — never set body manually after construction
2. **txnToken expiry**: txnToken expires in 15 minutes — generate fresh tokens per test method, not in `@BeforeClass`
3. **requestTimestamp**: Must use current millis — stale timestamps cause signature validation failure
4. **Class name**: `Txnstatushandlerinternal` has unusual casing — compile-check before using
5. **CloseOrder v1 vs v2**: `/theia/api/v1/closeOrder` vs `/theia/api/v2/closeOrder` have different request shapes — check which version the merchant is on

---

## Regression Risk Areas

- `OrderPay.java` tests — break risk when checksum algo or signature header changes
- `FetchCardDetails` tests — break risk when saved card schema or encryption changes
- QR flow tests — break risk when UPI PSP callback contract changes
- EMI/Promo tests — break risk when promo engine logic changes
