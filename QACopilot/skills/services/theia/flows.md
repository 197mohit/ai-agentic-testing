# Business Flows: theia

**Service:** `theia` (Bitbucket repo: theia)
**Purpose:** Payment UI layer and checkout orchestrator — exposes APIs for merchant checkout page rendering, payment option fetching, promo/EMI application, OrderPay (seamless), and QR-based payment flows.

---

## Architecture Position

```
Merchant/App
     │
     ▼
[THEIA]  ← Entry point: InitiateTransaction, FetchPayOptions, ProcessTxnV1, TxnStatus
     │
     ▼
[Theia-Adapter] → [Acquiring] → [Payments] → [Router] → [Insta] → Bank
     ▲                                                       │
     │                  Bank Callback ──────────────────────┘
     │
     └── PAYRESULT_QUERY polling loop → Notification-Service RMI
     └── Merchant callback (async, after TXN_SUCCESS confirmed)
```

**Theia is the entry point AND orchestrator** of the entire PG payment flow.
- Issues the `txnToken` — session key for the entire payment lifecycle
- Exposes `ProcessTransactionV1` — routes payment to acquiring bank via Router → Insta
- Handles `PAYRESULT_QUERY` polling for final result display

---

## E2E Transaction Journey

```
STEP 1  Create Order (test setup)
        API: OrderFactory.<variant>(MerchantType.*, theme).setTXN_AMOUNT("1.00").build()
        Output: OrderDTO (orderId, mid, txnAmount)

STEP 2  InitiateTransaction (txnToken issuance)
        API: com.paytm.api.Theia.InitTxn (API path)
             OR CheckoutPage.createOrder(orderDTO) (UI path)
        Method: new InitTxn().buildRequest(mid, orderId, txnAmount, custId, callbackUrl)
                             .executeAndGetTxnToken()
        Output: txnToken  ← SESSION KEY — carry to all subsequent steps
        Assert: txnToken non-null, non-empty
        ⚠️ txnToken expires in 15 min — generate fresh per test method, NOT @BeforeClass

STEP 3  FetchPaymentOptions / FetchPayInstrument (payment instrument availability)
        API: com.paytm.api.nativeAPI.FetchPaymentOption
        Input: txnToken, mid, orderId
        Assert: expected payment mode available (CC, NB, UPI, WALLET)

STEP 4  Payment Execution — choose ONE path:

        PATH A: Seamless (OrderPay — CC/DC direct charge)
          API: com.paytm.api.theia.OrderPay
          Result: Inline TXN_SUCCESS (no separate TxnStatus poll needed)

        PATH B: Redirect-based NB/UPI (ProcessTxnV1 → Router → Insta → Bank)
          API: ProcessTxnV1Request → NativeHelpers.submitJsonFormInBrowser()

        PATH C: UI (CheckoutJS / CashierPage)
          CashierPageFactory.getCashierPage(theme).payBy(PayMode.NB, paymentDTO)
          ResponsePage validates before TxnStatus poll

STEP 5  TxnStatus Polling (PAYRESULT_QUERY)
        API: com.paytm.api.TxnStatus
        Method: TxnStatus.executeUntilNotPending(orderId, txnToken)
        Assert: STATUS == "TXN_SUCCESS", PAYMENTMODE matches submitted
        Skip: For PATH A (OrderPay seamless) — result is inline
```

### Data Flow
```
orderId → InitTxn → txnToken → FetchPayOptions → ProcessTxnV1 → [Bank] → TxnStatus → STATUS
```

---

## Test Scenario Templates

### Template A: Seamless OrderPay (CC — inline result)
```java
OrderPay orderPay = new OrderPay(Constants.MerchantType.PGOnly_PG2_Refund, orderId, "1.00", "CC", "HDFC");
Response response = orderPay.executeAndReturn();
assertThat(response.getStatusCode()).isEqualTo(200);
assertThat(response.jsonPath().getString("body.resultInfo.resultStatus")).isEqualTo("TXN_SUCCESS");
// No TxnStatus poll needed — seamless is synchronous
```

### Template B: NB Redirect (ProcessTxnV1 → TxnStatus poll)
```java
String txnToken = new InitTxn().buildRequest(mid, orderId, "1.00", custId, callbackUrl).executeAndGetTxnToken();
assertNotNull(txnToken);

new ProcessTransactionV1()
    .setTxnToken(txnToken)
    .setPaymentMode("NET_BANKING")
    .setChannelCode(Constants.Bank.ICICI.toString())
    .execute();
NativeHelpers.submitJsonFormInBrowser();

TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").validatePaymentMode("NB").AssertAll();
```

### Template C: UI (CheckoutJS / CashierPage)
```java
OrderDTO orderDTO = new OrderFactory.PGOnly(Constants.MerchantType.PGOnly, theme).setTXN_AMOUNT("1.00").build();
new CheckoutPage().createOrder(orderDTO);
CashierPageFactory.getCashierPage(theme).payBy(Constants.PayMode.NB, new PaymentDTO().setBankName("ICICI"));
new ResponsePage().waitUntilLoads();
new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID()).executeUntilNotPending().validateStatus("TXN_SUCCESS").AssertAll();
```

### Template D: ApplyPromo → then Pay
```java
String txnToken = new InitTxn().buildRequest(mid, orderId, "100.00", custId, callbackUrl).executeAndGetTxnToken();
ApiV1ApplyPromo applyPromo = new ApiV1ApplyPromo(promoCode, txnToken, mid, orderId);
Response promoResp = applyPromo.executeAndReturn();
assertThat(promoResp.jsonPath().getString("promoStatus")).isEqualTo("APPLIED");
assertThat(promoResp.jsonPath().getDouble("discountAmount")).isGreaterThan(0.0);
// Proceed with OrderPay at discounted amount
```

---

## Core Flows

### Flow 1: InitiateTransaction — txnToken Generation

**Test file:** `scripts/api/theia/InitiateTransaction.groovy`
**Endpoint:** `Constants.NativeAPIResourcePath.INIT_TXN` = `/api/v1/initiateTransaction`
**API class:** `scripts.api.theia.InitiateTransaction`
**Priority:** P0

**Request:**
- Head: `version`, `signature` (computed from body)
- Body: `mid`, `orderId`, `requestType = 'Payment'`, `websiteName`, `txnAmount` (currency + value), `userInfo.custId`

**Success assertions:**
- `body.resultInfo.resultStatus == "S"`, `resultCode == "0000"`, `resultMsg == "Success"`
- `body.txnToken` non-null and non-empty

**Failure scenarios:**
- Missing mandatory body fields → `resultStatus='F', resultCode='1007'`, resultMsg='Missing mandatory element'
- txnAmount < 1 → `resultCode='2007'`, resultMsg='Txn amount is invalid'
- Non-existent aggMid → `resultCode='2006'`, resultMsg='Mid is invalid'
- Checksum mismatch on aggMid → `resultCode='2005'`, resultMsg='Checksum provided is invalid'
- Invalid promo code → `isPromoCodeValid=false` (txn still succeeds)

---

### Flow 2: FetchPayOptions — Payment Instrument Availability

**Test files:** `fetchPayOptions/TxnTokenFetchPayOptionsV1Test.groovy` (and variants)
**Endpoint:** `/api/v1/fetchPaymentOption` (V1/V2/V5)
**Priority:** P0

**Auth token variants:** TXN_TOKEN, SSO_TOKEN, CHECKSUM, ACCESS_TOKEN, GUEST_TOKEN

**Request:**
- Head: `version`, `requestId`, `requestTimestamp`, `tokenType`, `token`
- Body: `mid`, optional: `fetchAllPaymentOffers`, `applyPaymentOffer`
- Query params: `mid`, `orderId` (must match body)

**Key assertions:**
- Schema: `matchesJsonSchemaInClasspath('json-schemas/fetch-payment-options-v1-schema.json')`
- `body.merchantPayOption.paymentModes` non-empty list
- Each mode: `displayName` (non-empty), `isDisabled.status` ("false"/"true"), `payChannelOptions` (list)
- `isDisabled.status='true'` → `msg` non-empty (reason for disable)
- `pcfEnabled`, `walletOnly`, `activeMerchant` are booleans

**Failure scenarios:**
- Query param mid/orderId mismatch with token's merchant/order → `resultStatus='F'`
- Invalid tokenType → Session expired or system error

**Versions:** V1 (basic), V2 (enhanced NB priority), V5 (latest with additional attributes)

---

### Flow 3: FetchNBPaymentChannels — NetBanking Channel Availability

**Test file:** `fetchNbPaymentChannels/TxnTokenFetchNBPaymentChannelsV1Test.groovy`
**Endpoint:** `/api/v1/fetchNBPaymentChannels`
**Priority:** P0

**Request body required:** `type='MERCHANT'` or `'ADD_MONEY'` (mandatory)

**Key assertions:**
- Schema: `matchesJsonSchemaInClasspath('json-schemas/fetch-nb-payment-channels-v1-schema.json')`
- Merchant with NB: `nbPayOption` object, `payChannelOptions` non-empty
- Merchant without NB: `nbPayOption = null`
- `isDisabled.status` is string "false" or "true"
- Disabled channels via InitTxn.disablePaymentMode reflected correctly
- Localization fields present ONLY when `merchant.localeEnabled=true` AND language header passed

**Failure scenarios:**
- Missing body `type` → `resultStatus='F', resultCode='1001'`
- Query mid/orderId mismatch → error response

---

### Flow 4: VPAValidate — UPI VPA Validation

**Test file:** `vpaValidate/TxnTokenVPAValidateV1Test.groovy`
**Endpoint:** `/api/v1/vpaValidate`
**Priority:** P1

**Key assertions:**
- Valid Paytm VPA → `resultStatus='S'`
- Invalid VPA (alphabetical/numeric) → `resultStatus='F'`, "invalid UPI id"
- VPA with invalid PSP (`test@google`) → "unsuccessful payment request, try again"
- ⚠️ Rate limiting: After 5 calls with same VPA → 6th returns `resultCode='429'`

---

### Flow 5: SendOtp — OTP Generation

**Test file:** `scripts/api/theia/SendOtp.groovy`
**Endpoint:** `/api/sendOtp`
**Priority:** P1

**Success assertions:**
- `resultStatus='SUCCESS'` (not 'S'), `resultCode='01'`, `resultMsg='Otp sent to phone'`

**Versions:**
- V5 (current): hash-based DLT template IDs (autoReadHash determines template)
- V3 (legacy): OAuth template, disabled on prod

**Localization:** `resultMsgRegional` present only if `merchant.localeEnabled=true` AND language header passed

---

### Flow 6: CloseOrder — Order Cancellation

**Test file:** `scripts/api/theia/CloseOrder.groovy`
**Endpoint:** `/theia/api/v1/closeOrder` (Checksum-based auth)
**Priority:** P1

**Success assertions:**
- `head.responseTimestamp` non-empty
- `body.resultInfo.resultStatus='S'`, `resultCode='01'`, `resultMsg='SUCCESS'`

---

### Flow 7: FetchBinDetail — Card BIN Information

**Test file:** `fetchBinDetail/TxnTokenFetchBinDetailV1Test.groovy`
**Endpoint:** `/api/v1/fetchBinDetail`
**Priority:** P1

**Request body:** `bin` (first 6 digits), `paymentMode='DC'/'CC'`
**Response:** Card issuer info, EMI eligibility, surcharge, recurring capability

---

### Flow 8: ApplyPromo — Promo Code Application

**Test file:** `applyPromo/TxnTokenApplyPromoV1Test.groovy`
**Endpoint:** `/api/v1/applyPromo` (V1/V2)
**Priority:** P1

**Request body:** `promocode`, `paymentOptions` (list with transactionAmount + payMethod), `totalTransactionAmount`

**Key assertions:**
- Valid promo: `promoStatus='APPLIED'`, `discountAmount > 0`
- Invalid promo: `promoStatus='NOT_APPLICABLE'`

**Versions:** V1 (basic), V2 (enhanced), Item-level (`ItemLevelApplyPromo`)

---

### Flow 9: FetchMerchantInfo — Merchant Configuration

**Endpoint:** `/api/v1/fetchMerchantInfo` (V1/V2)
**Priority:** P1

**Response includes:** merchant name/logo/website, payment modes, MCC, merchant VPA, KYC status, promotional offers

---

### Flow 10: EMI Subvention — EMI Offer Validation

**Test file:** `emiSubvention/EmiSubventionApiTests.java`
**Priority:** P2

**API classes:** `ApiV1Bank`, `ApiV1Tenure`, `ApiV1Validate` (in `com.paytm.api.theia.emiSubvention`)

**Prerequisite:** Mock bank server at `theia.facade.properties` → `emi.subvention.base.url`

**Error response specs:**
- `SUCCESS_RESPONSE`: `resultStatus='s'`, `resultCode='0000'`
- `REQUEST_PARAMETER_NOT_VALID`: `resultStatus='F'`, `resultCode='1001'`
- `SSO_TOKEN_INVALID`: `resultStatus='F'`, `resultCode='2004'` (HTTP 401)
- `CARD_DETAIL_NOT_VALID`: `resultStatus='F'`, `resultCode='1006'`

---

### Flow 11: FetchCardIndexNumber — Card Tokenization (JWT)

**Endpoint:** `/api/v1/fetchCardIndexNumber` / **Priority:** P2
**API:** `com.paytm.api.theia.FetchCardIndexNumber`

---

### Flow 12: FetchBalance — Wallet Balance

**Endpoint:** V1 balance fetch / **Priority:** P2
**Test files:** `fetchBalance/SSOTokenFetchBalanceInfoV1Test.groovy`, `TxnTokenFetchBalanceInfoV1Test.groovy`

---

### Flow 13: FetchQRPaymentDetails — QR-based Payment

**API:** `com.paytm.api.theia.FetchQRPaymentDetails` / **Priority:** P1
**Test files:** `FetchQRPaymentDetailsAPITest.groovy`, `FetchQRPaymentDetailsV2APITest.groovy`

---

### Flow 14: FetchAllPaymentOffers — All Applicable Offers

**Endpoint:** `/api/v1/fetchAllPaymentOffers` / **Priority:** P2
**API:** `com.paytm.api.theia.FetchAllPaymentOffers`

---

### Flow 15: CompatibilityTest — Cross-service Contract Validation

**Test file:** `CompatibilityTest.groovy` / **Priority:** P0
Contract validation for API changes across service versions.

---

## State Machine

```
[Order Created]
       │
       ▼
[InitiateTransaction → txnToken]
       │
       ├──[CC/DC]──► [OrderPay (seamless)] ──► [Bank 3DS] ──► [TXN_SUCCESS]
       ├──[UPI]────► [QR/Intent] ──► [Instaproxy callback] ──► [TXN_SUCCESS]
       ├──[NB]────► [FetchNBPaymentChannels] ──► [ProcessTxnV1] ──► [Bank redirect] ──► [TXN_SUCCESS]
       ├──[Promo]──► [ApplyPromo] ──► [discountAmount] ──► [proceed to pay]
       ├──[EMI]────► [FetchEmiDetail] ──► [ApiV1Validate] ──► [seamless EMI] ──► [TXN_SUCCESS]
       └──[Cancel]──► [CloseOrder] ──► [TXN_FAILURE]
```

---

## DB Tables

| Table | Purpose | When to query |
|-------|---------|---------------|
| `PGPDB.FF4J_FEATURES` | Feature flags | `@BeforeClass` for conditional tests |
| `PGPDB.ORDERS` | Order state, txnToken validity | Verify txnToken not expired |
| `PGPDB.USERS` | User profile, saved cards | Card fetch, balance tests |
| `PGPDB.PAYMENT_METHODS` | Merchant configured modes | FetchPayOptions eligibility |

---

## Config Dependencies

- `LocalConfig.PGP_HOST` — base URI
- `Constants.NativeAPIResourcePath.*` — all theia path constants
- `LocalConfig.JWT_KEY` — for JWT-signed v2 endpoints
- `LocalConfig.STAGING_COMMUNICATION_GATEWAY_IP` — SMS log validation (SendOtp)

---

## Known Edge Cases

1. **txnToken expiry:** Expires in 15 min — generate fresh per test method, NOT `@BeforeClass`
2. **Signature computation:** OrderPay/CloseOrder compute checksum internally — never set body manually after
3. **Query param filtering:** mid/orderId in query must match token's merchant/order — mismatch = error
4. **Schema validation:** Most FetchXxx APIs validate against JSON schema in classpath
5. **Localization:** Conditional on both `merchant.localeEnabled=true` AND language header
6. **Rate limiting:** VPAValidate: 5 calls max per VPA, 6th returns code 429
7. **EMI mock bank:** EMI subvention tests require mock bank server running
8. **SMS DLT:** SendOtp V5 uses specific DLT template IDs based on FF4J flags

---

## Regression Risk Areas

- `InitiateTransaction` — break on signature algo or head schema changes
- `FetchPayOptions` (all token variants) — break on payment mode schema changes
- `FetchNBPaymentChannels` — break on bank list or channel config changes
- `ApplyPromo` — break on promo engine or discount calculation changes
- `VPAValidate` — break on UPI PSP registry or validation rule changes
- `SendOtp` — break on SMS template IDs or DLT compliance changes
- Multi-token APIs — break on token validation or auth logic changes

---

## Test Suite Structure

**R4 (theia1.xml) coverage:**
InitiateTransaction, FetchPayOptions (all token/version variants), FetchNBPaymentChannels, VPAValidate, ApplyPromo, FetchBinDetail, FetchMerchantInfo (V1/V2), FetchBalance, FetchCardIndexNumber, SubmitKYC, UpdateTransactionDetail, FetchQRPaymentDetails, OrderPayUnipsp, FetchEmiPaymentChannels, FetchPaymentPromotionAttributes, FetchUserPayModeStatus, FetchVpaDetails, CompatibilityTest, OfflineCompatibilityTest, CheckoutJsTests, DCCExpressUITests

**R2 (theia2.xml) coverage:**
FetchPayOptions (V1/V2/V5, all variants), ProcessTransactionAPI, CC_PG2, CheckEmiEligibility, GetEmiDetails, FetchAllPaymentOffers, CloseOrder, NativeFPOV2, NativeMF, Seamless, JusPay, InitiateTransaction, NativePaycall
