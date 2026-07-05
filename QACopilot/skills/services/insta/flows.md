# Business Flows: insta (instaproxy)

**Service:** `insta` (Bitbucket repo: `instaproxy`)
**Purpose:** UPI collect and intent payment proxy — sits between PG and UPI PSP banks.
Handles UPI CreateOrder (offline/online), ReqVal (VPA validation), BankResponseService
(PPSL/generic callbacks), withdraw (UPI mandate), instaproxy UPI payment request flows,
and NB bank requests / callbacks where Instaproxy is on the NB path (`PAYMENTMODE=NB`,
ProcessTxn `"NET_BANKING"` + acquirer log checks).

---

## Architecture Position: Where Insta Sits

```
User → Merchant/App → [Theia] → [Acquiring] → [Payments] → [Router] → [INSTA] → Bank
                                                                              ↑
                                               Bank Callback ─────────────────┘
```

**Insta is the bank-proxy layer.** It:
1. Receives `ProcessTransactionV1` from the Router (upstream)
2. Builds and submits the bank request (HTML form or REST)
3. Receives the Bank callback at `BankResponseService` endpoint
4. Posts the result back upstream (Router → Payments → Acquiring)
5. Exposes `v1/transaction-status` for TxnStatus polling

**Test implication:** A meaningful Insta test covers at least 2 system boundaries:
- PG→Insta (`ProcessTxnV1` call) AND Insta←Bank (callback via `BankResponseServiceAPI`)
- Single-boundary tests (just InitTxn or just BankResponseService) are coverage-only tests, not E2E.

---

## E2E Transaction Journey: Create Order → Payment → Result

This is the canonical sequence for a successful NB/UPI transaction through Insta.
Use this as the test scenario template for any new happy-path or variant test.

### Step-by-Step with API Mapping

```
STEP 1  InitTxn (Theia boundary)
        API class : com.paytm.api.Theia.InitTxn
        Method    : new InitTxn().buildRequest(mid, orderId, txnAmount, custId, callbackUrl)
                    .executeAndGetTxnToken()
        Output    : txnToken  ← carry forward to Step 3
        Assert    : txnToken is non-null, non-empty

STEP 2  FetchPayOptions / FetchPayInstrument (payment instrument availability)
        API class : com.paytm.api.Theia.ProcessTransaction.FetchPayOptions  (or NativeHelpers)
        Input     : txnToken (from Step 1)
        Output    : available payment instruments, channelCode
        Assert    : NET_BANKING instrument present (for NB tests)
                    UPI instrument present (for UPI tests)

STEP 3  ProcessTransactionV1 (PG → Bank bridge — Insta handles this)
        API class : com.paytm.api.Theia.ProcessTransaction.ProcessTransactionV1
        Input     : txnToken (Step 1), paymentMode, bankName / VPA
        Method    : new ProcessTransactionV1()
                       .setTxnToken(txnToken)
                       .setPaymentMode("NET_BANKING")
                       .setChannelCode(Constants.Bank.ICICI.toString())
                       .execute()
        Output    : bank redirect URL or form HTML
        Assert    : response is non-error; redirect URL contains expected bank domain
                    OR: NativeHelpers.submitJsonFormInBrowser() succeeds

STEP 4  Bank Callback → BankResponseService (Bank → Insta — key Insta boundary)
        API class : com.paytm.api.Instaproxy.BankResponseServiceAPI  (static)
        Input     : ORDERID=ESN, UDF_1=orderId, STATUS, TXNAMOUNT, TXNID, MID, CURRENCY
                    PAYMENTMODE="NB" (short form — NOT "NET_BANKING")
                    BANKNAME=bankCode (e.g., "ICICI")
        Method    : BankResponseServiceAPI.postBankResponseGenericBankCode(bankCode, params)
        Assert    : response status in {200, 302}  — 302 is VALID (redirect after callback)
                    NEVER assert strict 200 here

STEP 5  TxnStatus polling (PAYRESULT_QUERY loop — Theia → Notification-Service)
        API class : com.paytm.api.Theia.TxnStatus
        Method    : TxnStatus.executeUntilNotPending(orderId, txnToken)
        Assert    : STATUS == "TXN_SUCCESS"
                    PAYMENTMODE == "NB" (not "NET_BANKING" — TxnStatus uses short form too)
                    TXNAMOUNT matches original (double-decimal normalized)
                    GATEWAY_NAME == Constants.Gateway.ICICI.toString()  (not "ICICINB")
```

### Data Flow: What Gets Passed Between Steps

```
orderId (test input)
    └─► InitTxn(orderId) → txnToken
                               └─► ProcessTxnV1(txnToken) → ESN (from bank redirect or PG logs)
                                                                 └─► BankResponseService(ORDERID=ESN, UDF_1=orderId)
                                                                          └─► TxnStatus(orderId) → final STATUS
```

**Critical:** `ORDERID` in BankResponseService params = **ESN** (merchant order surrogate), not the original `orderId`.
`UDF_1` = the actual `orderId`. Wrong mapping here → callback silently fails, TxnStatus stays PENDING.

### What to Assert at Each System Boundary

| Boundary | What to Assert | API/Method |
|----------|---------------|------------|
| PG → Insta (`ProcessTxnV1`) | Non-null response; redirect URL present | `ProcessTransactionV1.execute()` |
| Bank → Insta (callback) | HTTP `{200, 302}` — never strict 200 | `BankResponseServiceAPI.postBankResponse*()` |
| Insta → PG (result posted) | TxnStatus not PENDING after poll | `TxnStatus.executeUntilNotPending()` |
| PG → Merchant (notification) | Out of automation scope — verify via DB/logs | `PGPDB.ORDERS` table |

---

## Test Scenario Templates (use these as starting points for new test methods)

### Template A: NB Happy Path (Success)
```java
// Step 1: Create order context
String txnToken = new InitTxn()
    .buildRequest(mid, orderId, "1.00", custId, callbackUrl)
    .executeAndGetTxnToken();
assertNotNull(txnToken, "InitTxn must return a txnToken");

// Step 2: Route via Insta (NB path)
new ProcessTransactionV1()
    .setTxnToken(txnToken)
    .setPaymentMode("NET_BANKING")
    .setChannelCode(Constants.Bank.ICICI.toString())
    .execute();

// Step 3: Simulate bank callback (Insta boundary — core assertion)
Map<String, String> cbParams = new HashMap<>();
cbParams.put("ORDERID", esn);          // ESN, not orderId
cbParams.put("UDF_1", orderId);
cbParams.put("PAYMENTMODE", "NB");     // short form here
cbParams.put("STATUS", "TXN_SUCCESS");
cbParams.put("TXNAMOUNT", "1.00");
cbParams.put("TXNID", "INSTA" + System.currentTimeMillis());
cbParams.put("MID", mid);
cbParams.put("CURRENCY", "INR");
int cbStatus = BankResponseServiceAPI.postBankResponseGenericBankCode("ICICI", cbParams);
assertThat(cbStatus).isIn(200, 302);   // 302 is valid

// Step 4: Poll for final status
TxnStatus result = TxnStatus.executeUntilNotPending(orderId, txnToken);
assertEquals(result.getStatus(), "TXN_SUCCESS");
assertEquals(result.getPaymentMode(), "NB");
```

### Template B: NB Failure Path (Bank Declines)
Same as A but `STATUS=TXN_FAILURE` in callback params.
Assert TxnStatus returns `TXN_FAILURE`, not PENDING.
Do NOT assert specific failure reason — it varies by bank.

### Template C: UPI Collect Path (replaces Steps 2-3)
```java
// Replace ProcessTxnV1 NB block with:
String npciRef = new UPICreateOrder()
    .buildRequest(payerVpa, payeeVpa, orderId, txnAmount, ...)
    .encryptAndExecute()
    .getNpciTxnRef();
assertNotNull(npciRef);
// Then BankResponseService with PAYMENTMODE="UPI" and ORDERID=ESN
```

---

---

## Scope split: NB channel listing vs Instaproxy

- **`Passed_Suites/theia1.xml` — NB payment-channels REST** (`SSOTokenFetchNBPaymentChannelsV1Test`, etc.): PG **Theia** FetchPayOptions surface; keep primary patterns in **`theia` skill**.
- **`smoke_suite/SmokeSuites/PG2.xml`, `checkoutjs_revamp.xml`, `*redirectional.xml`** — NB/ICICI success + PCF ICICI NB: reuse **BankResponseService + ProcessTxn + UI page objects**; this **insta** skill documents compile-safe overlaps (constants, `TxnStatus`, `ResponsePage`, instaproxy logs).

---

## Core Flows

### Flow 1: UPI CreateOrder — offline UPI transaction (Happy Path)

**Preconditions:**
- VPA is valid and bank is reachable
- `INSTA_CREATE_ORDER_KEY` configured in `localconfig.properties`
- Order created in PG (orderId exists)

**Test steps:**
1. Build request via `UPICreateOrder.buildRequest(payerInstrument, txnAmount, payerVpa, payeeVpa, orderId, npciTxnId, payerName, createTimestamp)`
2. Encrypt body: `encryptedBody = upiCreateOrder.encryptRequest(upiCreateOrder.getRequest())`
3. Set encrypted body on the request spec and execute
4. Assert HTTP 200
5. Validate response contains expected NPCI transaction reference

**Key config:** `LocalConfig.INSTA_CREATE_ORDER_KEY` (AES key for request encryption)
**API class:** `com.paytm.api.Instaproxy.UPICreateOrder`
**Path:** `Constants.InstaProxyService.CREATE_ORDER` = `/instaproxy/bankresponse/PTYES/UPI/CreateOrder`

**Test type:** API
**Priority:** P0

---

### Flow 2: ReqVal — VPA validation

**Preconditions:** Valid UPI VPA exists in test environment

**Test steps:**
1. Call `new ReqVal().buildRequest(vpa, "V")` (type "V" = validate)
2. Execute and assert HTTP 200
3. Assert VPA is valid in response

**API class:** `com.paytm.api.Instaproxy.ReqVal`
**Path:** `Constants.InstaProxyService.REQ_VAL` = `/instaproxy/bankresponse/{bankcode}/UPI/ReqValAdd`

**Test type:** API
**Priority:** P1

---

### Flow 3: BankResponseService — PPSL Direct callback coverage

**Preconditions:** None (uses dummy ESN/order for coverage tests)

**Test steps:**
1. Build params map with `ORDERID`, `UDF_1`, `PAYMENTMODE`, `STATUS=TXN_SUCCESS`, `TXNAMOUNT`, `TXNID`, `MID`, `CURRENCY`
2. Call `BankResponseServiceAPI.postBankResponsePPSLDirect(params)` for CC, UPI, NB payment modes
3. Assert response status is in `{200, 302, 500}` — NOT strict 200 (302 redirects are valid)
4. Test invalid PAYMENTMODE → assert `{200, 500}` (no 302 since no redirect target)

**API class:** `com.paytm.api.Instaproxy.BankResponseServiceAPI` (static methods)
**Test type:** API (code coverage)
**Priority:** P1

---

### Flow 4: Withdraw Request — UPI mandate withdraw

**Preconditions:**
- Merchant has UPI mandate enabled
- Valid VPA and mandate details configured

**Test steps:**
1. Build withdraw request via `withdrawRequest` API class
2. Execute and assert HTTP 200
3. Poll withdraw status via `withdrawStatus` until resolved

**API classes:** `com.paytm.api.Instaproxy.withdrawRequest`, `com.paytm.api.Instaproxy.withdrawStatus`
**Paths:** `Constants.InstaProxyService.WITHDRAW_REQUEST`, `Constants.InstaProxyService.STATUS_QUERY`

**Test type:** API
**Priority:** P1

---

### Flow 5: Instaproxy UPI Payment Request (PG2 path)

**Preconditions:**
- PG2 merchant with UPI enabled
- `UpiPaymentRequestDTO` populated with merchant info, VPA, amount, orderId

**Test steps:**
1. Build `UpiPaymentRequestDTO` using `InstaproxyUpiPaymentPayload` helper
2. Execute `InstaproxyUpiPaymentRequest` API
3. Assert response result code is success
4. Assert `UpiPaymentResponseResultInfo.resultStatus` == "TXN_SUCCESS"

**API class:** `com.paytm.api.Instaproxy.UpiPayment.InstaproxyUpiPaymentRequest`
**DTOs:** `UpiPaymentRequestDTO`, `UpiPaymentResponseDTO`, `UpiPaymentResponseResultInfo`
**Path:** `Constants.InstaProxyService.INSTAPROXY_UPI_PAYMENT_REQUEST`

**Test type:** API
**Priority:** P0

---

## State Machine

```
[Order Created in PG]
       │
       ▼
[UPI CreateOrder → instaproxy]
       │
       ├──[success]──► [NPCI txn created] ──► [BankResponseService callback] ──► [TXN_SUCCESS in PG]
       │
       ├──[VPA invalid]──► [ReqVal failure] ──► [Order stays PENDING]
       │
       └──[bank timeout]──► [PENDING] ──► (TxnStatus.executeUntilNotPending() resolves)
```

---

## DB Tables

| Table | Purpose | When to query |
|-------|---------|---------------|
| `PGPDB.FF4J_FEATURES` | Feature flags for UPI flows | `@BeforeClass` for conditional tests |
| `PGPDB.ORDERS` | Order + NPCI txn mapping | Verify NPCI ref stored |

---

## Config Dependencies

- `LocalConfig.INSTA_CREATE_ORDER_KEY` — AES key for UPICreateOrder encryption (MANDATORY)
- `LocalConfig.PGP_HOST` — base URI for all instaproxy endpoints
- `Constants.InstaProxyService.*` — all path constants (never hardcode paths)

## Deployment Configuration (Jenkins / QACopilot deploy)

- **Java version:** `8` — Jenkins deploy job receives `javaVersion=java8`
- **Deploy job:** `middleware+insta-service-e2e`
- **QACopilot command:** `python main.py deploy PG-XXXX --service insta --env qa12`

---

## Known Edge Cases

1. **Encryption mandatory**: UPICreateOrder request body MUST be encrypted — plaintext fails silently with a 500
2. **PTYES vs generic bankcode**: PTYES-specific paths differ from generic `{bankcode}` paths — check which path applies per bank
3. **302 is valid**: BankResponseService endpoints redirect on success — never assert strict 200; use `.isIn(200, 302, 500)`
4. **ESN vs orderId**: `BankResponseServiceAPI` uses `ORDERID = ESN` (merchant order surrogate), `UDF_1 = actual orderId`
5. **createTimestamp**: Must be Unix epoch millis — use `System.currentTimeMillis()`

---

## Regression Risk Areas

- `BankResponseServiceCoverageTest.java` — break risk when new payment modes or bank codes are added
- `UPICreateOrderTest.java` — break risk when encryption key rotation or API schema changes
- `JustPayIntegrationInstaTest.java` — break risk when JustPay/PTYES callback contract changes

---

### Flow 6: BankResponseService — NB Bank Callback

**Preconditions:** ESN and orderId available from a prior InitTxn or test fixture

**Test steps:**
1. Build params map with `PAYMENTMODE="NB"`, `ORDERID=ESN`, `UDF_1=orderId`, `BANKNAME=bankCode`, `STATUS`, `TXNAMOUNT`, `TXNID`, `MID`, `CURRENCY`
2. Call `BankResponseServiceAPI.postBankResponseGenericBankCode(bankCode, params)`
3. Assert response status `.isIn(200, 302, 500)` — 302 is a valid bank redirect

**API class:** `com.paytm.api.Instaproxy.BankResponseServiceAPI` (static)
**Test type:** API (coverage)
**Priority:** P1

**Key distinction:** `PAYMENTMODE` is `"NB"` (short form) in BankResponseService params — not `"NET_BANKING"`.

---

### Flow 7: ICICI NB Acquirer Flag Validation (instaproxy-specific)

**Preconditions:**
- `UPIPG2FF4JCONFIGUSER` label user available
- `Constants.MerchantType.UPIPUSHPG2` merchant configured
- Instaproxy pod accessible for log fetch

**Test steps:**
1. InitTxn with UPIPUSHPG2 merchant → get txnToken
2. Validate FetchPayInstrument returns `NET_BANKING` instrument
3. ProcessTxnV1 with `setPaymentMode("NET_BANKING")`, `setChannelCode(Constants.Bank.ICICI.toString())`
4. Submit form in browser via `NativeHelpers.submitJsonFormInBrowser()`
5. Assert ResponsePage: `validatePaymentMode("NB")`, `validateBankName(Constants.Bank.ICICINB.toString())`, `validateGatewayName(Constants.Bank.ICICI.toString())`
6. TxnStatus.executeUntilNotPending() → assert `validateGatewayName(Constants.Gateway.ICICI.toString())`
7. Fetch instaproxy logs: `LogsValidationHelper.verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, orderId)`
8. Assert `<udf3>{orderId}</udf3>` is **absent** in logs (flag ON variant) or **present** (flag OFF variant)
9. SyncRefund → assert refundId log is also clean of the `<udf3>` tag

**API class:** `ProcessTxnV1Request`, `InitTxn`, `LogsValidationHelper`, `SyncRefund`
**Test class:** `scripts.Instaproxy.InstaproxyValidation`
**Test type:** API + Log validation
**Priority:** P1

**State machine:**
```
[InitTxn] → [FetchPayInstrument = NET_BANKING] → [ProcessTxnV1 ICICI NB]
     → [ResponsePage TXN_SUCCESS] → [TxnStatus TXN_SUCCESS]
     → [Log fetch] → [assert <udf3> absent/present based on flag]
     → [SyncRefund] → [assert refund log also clean]
```

---

### Flow 8: PCF ICICI NB — redirection / PGOnly suites

**Referenced suites:** `regression_service_suite/redirectional.xml`, `Pg2_Suite/redirectional.xml`, `Passed_Suites_UI_Module/redirectional.xml`.

**Owning tests:** `@Test validateSucessfullPCFTransactionviaICICINB` (exact spelling — typo is in framework) on `scripts.PGOnly` or `scripts.UI.redirectionalflowP0NewCases`; theme typically `enhancedweb_revamp`.

**Preconditions:** Hybrid order with `Constants.MerchantType.PPBL_NB_PCF` via `OrderFactory.Hybrid`.

**Happy path:** create order → `CashierPage` NB tab → select ICICI → verify PCF fee → submit → `ResponsePage` validations (`validateGatewayName("ICICI")`, `validatePaymentMode("NB")`) — **`waitUntilLoads()` not chainable.**

---

### Flow 9: Smoke NB routing — NBPG2 (`smoke_suite/SmokeSuites/PG2.xml`)

**Test class:** `scripts.api.NetBanking.NBPG2`

**Smoke method:** `validateFullTrafficCOTPSuccessNBTxn` — PG2 full-traffic COTP NB success (`PG2.xml` NB test block).

---

### Flow 10: CheckoutJS NB sanity (`smoke_suite/SmokeSuites/checkoutjs_revamp.xml`)

**Primary class:** `scripts.Native.checkoutjs.UISanityCheckoutJS`.

**Compile-critical names:**
- **`ValidateSuccessTxnUsingNB`** — capital `V`; `@Optional("checkoutjs_web_revamp")` theme; NB pay ICICI (`Constants.PayMode.NB` + `paymentDTO.setBankName("ICICI")`); assertions use `Constants.Gateway.ICICI` and `Constants.Bank.ICICINB`.

**Companion methods/classes in same suite:** `validatePCFforNB`; `UISanityJSonRedirection.NBSuccessTxn`; `PGOnly.PGP_174_successfulNBTxn` (standard/checkout block).
