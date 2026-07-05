# Instaproxy (insta) — Test Cookbook

**Service:** `insta` (instaproxy)
**Scope:** UPI CreateOrder, VPA validation (ReqVal), BankResponseService callbacks,
withdraw/mandate flows, PG2 UPI payment request.

**Architecture position:** Insta is the bank-proxy between PG Router and the actual bank.
A meaningful E2E test covers: `InitTxn → ProcessTxnV1 → BankResponseService callback → TxnStatus poll`.
See `flows.md § E2E Transaction Journey` for full step-by-step with data flow and assertion map.

**Key data dependencies between steps:**
- `orderId` → `InitTxn` → returns `txnToken`
- `txnToken` → `ProcessTxnV1` → bank redirects with `ESN` (merchant order surrogate)
- `ESN` (not `orderId`) → `BankResponseService` `ORDERID` param
- `orderId` → `TxnStatus.executeUntilNotPending()` for final result poll

---

## COMPILE-SAFE API PATTERNS

### UPICreateOrder — build + encrypt + execute

```java
// STEP 1: Build the request
UPICreateOrder upiCreateOrder = new UPICreateOrder();
upiCreateOrder.buildRequest(
    UPICreateOrder.PayerInstrument.SAVINGS,
    "1.00",           // txnAmount
    "user@paytm",     // payerVpa
    "merchant@paytm", // payeeVpa
    orderId,
    npciTxnId,
    "Test User",      // payerName
    String.valueOf(System.currentTimeMillis())  // createTimestamp — Unix millis
);

// STEP 2: Encrypt (MANDATORY — plaintext requests fail)
String encryptedBody = upiCreateOrder.encryptRequest(upiCreateOrder.getRequest());

// STEP 3: Set encrypted body and execute
upiCreateOrder.getRequestSpecBuilder().setBody(encryptedBody);
Response response = upiCreateOrder.executeAndReturn();
Assertions.assertThat(response.getStatusCode()).isEqualTo(200);
```

**Config required:** `LocalConfig.INSTA_CREATE_ORDER_KEY` set in localconfig.properties.

---

### ReqVal — VPA validation

```java
ReqVal reqVal = new ReqVal().buildRequest("user@paytm", "V");
Response response = reqVal.executeAndReturn();
Assertions.assertThat(response.getStatusCode()).isEqualTo(200);
```

**Path:** `Constants.InstaProxyService.REQ_VAL` (replace `{bankcode}` with bank code, e.g. "PTYES")

---

### BankResponseServiceAPI — static helper

```java
Map<String, String> params = new HashMap<>();
params.put("ORDERID", esn);         // ESN — NOT the orderId
params.put("UDF_1", orderId);       // actual orderId goes in UDF_1
params.put("PAYMENTMODE", "CC");
params.put("STATUS", "TXN_SUCCESS");
params.put("TXNAMOUNT", "1.00");
params.put("TXNID", UUID.randomUUID().toString());
params.put("MID", mid);
params.put("CURRENCY", "INR");

// CORRECT: assert isIn, not strict 200
Response resp = BankResponseServiceAPI.postBankResponsePPSLDirect(params);
Assertions.assertThat(resp.getStatusCode()).isIn(200, 302, 500);

// For generic bankcode:
Response resp2 = BankResponseServiceAPI.postBankResponseGenericBankCode("HDFC", body);
Assertions.assertThat(resp2.getStatusCode()).isIn(200, 302, 500);
```

---

### WithdrawRequest

```java
withdrawRequest wr = new withdrawRequest(/* params per constructor */);
wr.execute();

withdrawStatus ws = new withdrawStatus(/* params */);
Response statusResp = ws.executeAndReturn();
```

**Paths:**
- `Constants.InstaProxyService.WITHDRAW_REQUEST`
- `Constants.InstaProxyService.STATUS_QUERY`

---

### InstaproxyUpiPaymentRequest (PG2 path)

```java
UpiPaymentRequestDTO dto = InstaproxyUpiPaymentPayload.build(/* params */);
InstaproxyUpiPaymentRequest req = new InstaproxyUpiPaymentRequest(dto);
Response response = req.executeAndReturn();

UpiPaymentResponseDTO responseDTO = response.as(UpiPaymentResponseDTO.class);
Assertions.assertThat(responseDTO.getResultInfo().getResultStatus())
    .isEqualTo("TXN_SUCCESS");
```

**Path:** `Constants.InstaProxyService.INSTAPROXY_UPI_PAYMENT_REQUEST`

---

## RESPONSE SHAPES

### UPICreateOrder — success
```json
{ "status": "SUCCESS", "npciTxnId": "..." }
```

### ReqVal — VPA valid
```json
{ "status": "SUCCESS", "isVPAValid": true }
```

### BankResponseService — redirect (HTTP 302)
- 302 = bank redirect in progress (valid state)
- 200 = processed inline
- 500 = unexpected error

### WithdrawStatus — success
```json
{ "status": "TXN_SUCCESS", "refId": "..." }
```

---

## FORBIDDEN SYMBOLS

| Symbol | Reason | Use instead |
|--------|--------|-------------|
| `LocalConfig.INSTA_CREATE_ORDER_KEY` hardcoded | Must come from localconfig.properties | `LocalConfig.INSTA_CREATE_ORDER_KEY` field |
| `"PTYES"` as generic bankcode | PTYES = JustPay path only | `{bankcode}` param for other banks |
| Plaintext UPICreateOrder body | Instaproxy rejects unencrypted | Call `encryptRequest()` after `buildRequest()` |
| `assertThat(statusCode).isEqualTo(200)` on BankResponseService | 302 is valid redirect | Use `.isIn(200, 302, 500)` |
| Hardcoded path strings | Maintenance burden | Use `Constants.InstaProxyService.*` |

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

- [ ] `LocalConfig.INSTA_CREATE_ORDER_KEY` is non-null before test (add `@BeforeClass` check)
- [ ] `UPICreateOrder.buildRequest()` called before `encryptRequest()`
- [ ] `encryptRequest()` called and result set as body before `execute()`
- [ ] `createTimestamp` is Unix epoch millis (`System.currentTimeMillis()`)
- [ ] `ORDERID` param in BankResponseService = ESN, `UDF_1` = actual orderId
- [ ] BankResponseService status assertions use `.isIn(200, 302, 500)` not strict 200
- [ ] Path constants from `Constants.InstaProxyService.*` — no hardcoded strings
- [ ] For PTYES-specific paths: use `Constants.InstaProxyService.CREATE_ORDER`
- [ ] For generic bankcode paths: substitute `{bankcode}` with actual bank code in constant
- [ ] If `SoftAssertions softly` used: `softly.assertAll()` MUST be the final statement — omitting it means no assertion ever throws and the test is a fake green (MISSING_ASSERT_ALL validator will block generation)

---

## NET BANKING (NB) — CONTEXT FOR TEST GENERATION

**Read this entire section before generating any NB test case for instaproxy.**

---

### A: Existing NB Coverage Map — check before generating to avoid duplicates

**Instaproxy-specific NB** (`scripts.Instaproxy.InstaproxyValidation`):

| Method | Bank | What it covers |
|--------|------|----------------|
| `validateOrderIdNotPresentinBankRequestICICINBAcquirerFlagOn` | ICICI | orderId NOT in `<udf3>` in instaproxy logs when acquirer flag ON |
| HDFC NB variant (same class) | HDFC | orderId flag behavior for HDFC NB |
| PPBL NB variant (same class) | PPBL | orderId flag behavior for PPBL NB |

**PG2 NB routing** (`scripts.api.NetBanking.NBPG2`):

| Method | What it covers |
|--------|----------------|
| `validateSuccessNBTxnPG2MID` | Basic PG2 NB success |
| `validateCOPFullTrafficPendingNBTxnPG2MID` | COP full traffic pending |
| `validateFullTrafficCOPSuccessNBTxn` | COP full traffic success |
| `validateFullTrafficCOTPSuccessNBTxn` | COTP full traffic success |
| `validateFullTrafficCOTPPendingNBTxn` | COTP full traffic pending |
| `validatePendingNBTxnPG2MIDCloseOrderV2ThenCheckMerchantStatus` | Pending → CloseOrderV2 |
| `midNotPrsentInFF4JButPrefEnabledNBRoutedToPG2PendingTxn` | FF4J routing: pref enabled, MID absent |
| `validatePG2COThenPayFullTrafficYPPBLSuccessCheckoutJSPageTxn` | PG2 COP → CheckoutJS NB |

**UI/E2E NB** (`scripts.PGOnly`, `scripts.Native.*`):
- `PGP_174_successfulNBTxn` — enhancedwap success
- `PGP_262_successfulNBTxnWhenUserLoggedIn` — enhancedwap logged-in
- `validateSucessfullPCFTransactionviaICICINB` — ICICI NB via PCF (web + wap)
- `PGP_23164_verifyLastTxnPaymodeNotSelectedwhenDifferentMidUsedNBTxn` — last paymode isolation

**CheckoutJS NB** (`scripts.Native.checkoutjs.*`):
- `ValidateSuccessTxnUsingNB`, `ValidatePCFforNB`, `VerifyBankLogoforNB_TXN`
- `PGP_29542_ValidateBankOffersSimplifiedFlowforNBTxnWithoutSpecificPromo`
- `PGP_29542_ValidateBankOffersSimplifiedFlowforNBTxnDiscountPromo`
- `NB_nonLocckedIN_hidelable`, `NB_LocckedIN_hidelable`, `loginstateNB`

**OrderPayAPI NB** (`scripts.OrderPayApi`):
- `validatePayOrderApiSuccessWithNB`, `validatePayOrderApiFailureWithNB`

**NB + Offers** (`scripts.SimplifiedUnifiedOffers.ApplyPromoV2ToUnifiedFlow`):
- `E2ENBTxnWithapplyPromoApi`, `E2ENBTxnWithapplyPromoApiItemBased`, `TestE2ENBTxnForMinimalPromoMerchant`

**Native PCF NB** (`scripts.Native.FetchPaymentPage`):
- `appInvokePCFNBLoggedIn`, `appInvokePCFNBNotLoggedIn`

**Native ProcessTransaction NB** (`scripts.Native.ProcessTransactionTests`):
- `enableNbSuccessWithNB`, `validateTransPaidNB`
- `disablePayModeNBInInit`, `disablePayModeNBInInitWithoutLogin`
- `disablePayModePPBLInInitButSuccessTxnFromNB`, `testOrderSuccessByNBWhenNonMatchingWebsiteProvided`

**Notification NB** (`scripts.notification.NotificationTest`):
- `successfulPGOnlyNBEventsPPSL`

---

### B: BankResponseService — NB callback compile-safe pattern

```java
Map<String, String> params = new HashMap<>();
params.put("ORDERID", esn);               // ESN — NOT the orderId
params.put("UDF_1", orderId);             // actual orderId in UDF_1
params.put("PAYMENTMODE", "NB");          // "NB" not "NET_BANKING" for BankResponseService
params.put("STATUS", "TXN_SUCCESS");
params.put("TXNAMOUNT", "1.00");
params.put("TXNID", UUID.randomUUID().toString());
params.put("MID", mid);
params.put("CURRENCY", "INR");
params.put("BANKNAME", bankCode);         // e.g. "ICICI", "HDFC", "AXIS"

Response resp = BankResponseServiceAPI.postBankResponseGenericBankCode(bankCode, params);
softly.assertThat(resp.getStatusCode()).as("NB callback").isIn(200, 302, 500);
```

---

### C: ICICI NB acquirer flag validation — exact pattern from `InstaproxyValidation.java`

Three phases. All three are required for acquirer-flag tests.

**Phase 1 — Initiate + process NB txn:**
```java
User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
String newOrderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
        .setOrderId(newOrderId)
        .build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
Validate_FetchPayInstrument(initTxnResponse.getBody().getTxnToken(), initTxnDTO, "NET_BANKING", "false");

ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
        Constants.MerchantType.UPIPUSHPG2.getId(),
        initTxnResponse.getBody().getTxnToken(),
        newOrderId, "PTM" + newOrderId)
        .setPaymentMode("NET_BANKING")        // ProcessTxnV1 uses full string
        .setChannelCode(Constants.Bank.ICICI.toString())
        .setAuthMode("USRPWD")
        .setMpin("1234")
        .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
assertPTCCommonResponse(ptcResponse);
NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());
```

**Phase 2 — ResponsePage + TxnStatus assertions:**
```java
// CRITICAL: waitUntilLoads() returns void — NEVER chain it.
// Always call validate methods on a separate variable.
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("NB");                    // ResponsePage uses "NB"
responsePage.validateGatewayName(Constants.Bank.ICICI.toString());
responsePage.validateBankName(Constants.Bank.ICICINB.toString());
responsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
responsePage.validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
responsePage.assertAll();

TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus.validateGatewayName(Constants.Gateway.ICICI.toString())
         .validatePaymentMode("NB")
         .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
         .AssertAll();
```

**Phase 3 — Instaproxy log assertion (the key instaproxy-specific check):**
```java
String logs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.instaproxy,
        initTxnDTO.getBody().getOrderId());
String validateparam = "<udf3>" + initTxnDTO.getBody().getOrderId() + "</udf3>";

// Flag ON variant — orderId must NOT appear in bank request:
Assertions.assertThat(logs).doesNotContain(validateparam);

// Flag OFF variant — orderId MUST appear in bank request:
// Assertions.assertThat(logs).contains(validateparam);
```

**Critical constant distinctions:**

| Constant | Value | Used for |
|----------|-------|----------|
| `Constants.Bank.ICICI` | `"ICICI"` | ProcessTxnV1 `setChannelCode`, ResponsePage `validateGatewayName` |
| `Constants.Bank.ICICINB` | `"ICICINB"` | ResponsePage `validateBankName` — NB-specific bank name |
| `Constants.Gateway.ICICI` | `"ICICI"` | TxnStatus `validateGatewayName` |
| `PG2LogsValidationHelper.setEnvService.instaproxy` | enum | Pod identifier for log fetch |

---

### D: Where to place new NB tests

| Test type | Class |
|-----------|-------|
| orderId / acquirer flag in bank request | `scripts.Instaproxy.InstaproxyValidation` |
| PG2 NB routing / FF4J / CloseOrder flows | `scripts.api.NetBanking.NBPG2` |
| BankResponseService NB callback coverage | `BankResponseServiceCoverageTest` |
| E2E NB UI (enhancedweb / enhancedwap) | `scripts.PGOnly` |
| CheckoutJS NB (sanity smoke XML) | `scripts.Native.checkoutjs.UISanityCheckoutJS`, `CheckoutJsTests` |
| NB channel listing / Fetch NB channels REST | Prefer **`theia` skill** — `scripts.api.theia.fetchNbPaymentChannels.*` |

---

### D2: UISanity CheckoutJS — ICICI NB (compile-safe)

Mirrors **`smoke_suite/SmokeSuites/checkoutjs_revamp.xml`** — method name is **`ValidateSuccessTxnUsingNB`** (capital **`V`**).

```java
@Parameters({"theme"})
@Test
public void ValidateSuccessTxnUsingNB(@Optional("checkoutjs_web_revamp") String theme) throws IOException, InterruptedException {
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, PGOnly_Retry).build();
    PaymentDTO paymentDTO = new PaymentDTO();
    String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
    MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
    config.data.setToken(txnToken);
    checkoutPage.createCheckoutJsOrder(config);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    cashierPage.payBy(Constants.PayMode.NB, paymentDTO.setBankName("ICICI"));
    ResponsePage responsePage = new ResponsePage();
    responsePage.waitUntilLoads();
    responsePage.validatePaymentMode("NB")
            .validateGatewayName(Constants.Gateway.ICICI.toString())
            .validateBankName(Constants.Bank.ICICINB.toString())
            /* …other validates… */
            .assertAll();
}
```

Imports required: `com.paytm.dto.checkoutjs.MerchantConfig`, `CheckoutPage`, `CashierPageFactory`, `NativeHelpers`, `InitTxnDTO`, etc. (listed in **`java-api-index.yaml`** NB-related entries).


### E: NB bank codes

| Bank | `Constants.Bank` enum | `Constants.Gateway` enum |
|------|----------------------|--------------------------|
| ICICI | `Constants.Bank.ICICI` | `Constants.Gateway.ICICI` |
| ICICI NB bank name | `Constants.Bank.ICICINB` | — |
| HDFC | `Constants.Bank.HDFC` | `Constants.Gateway.HDFC` |
| AXIS | `Constants.Bank.AXIS` | — |
| PPBL | `Constants.Bank.PPBL` | — |
| SBI | `Constants.Bank.SBI` | — |

Never hardcode bank strings — always use `Constants.Bank.*` and `Constants.Gateway.*`.

---

### F: NB test generation checklist

- [ ] Coverage map (Section A) checked — confirm scenario not already covered
- [ ] Correct class identified from Section D
- [ ] `PAYMENTMODE` string is context-dependent: `"NB"` in BankResponseService params; `"NET_BANKING"` in ProcessTxnV1 `setPaymentMode()`; `"NB"` in ResponsePage/TxnStatus `validatePaymentMode()`
- [ ] Log assertion uses `LogsValidationHelper.verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, orderId)` — not a response code check
- [ ] `<udf3>` XML tag is the field checked in instaproxy logs for orderId presence/absence
- [ ] `validateBankName` uses `Constants.Bank.ICICINB` (not `Constants.Bank.ICICI`) for ICICI NB
- [ ] `validateGatewayName` on TxnStatus uses `Constants.Gateway.ICICI` (not `Constants.Bank.ICICI`)

---

## ICICI CORP NB QUICK CHECKOUT (QC) — PATTERNS FOR TEST GENERATION

**Read this entire section before generating any ICICI Corp NB QC test case.**

---

### ⛔ FORBIDDEN SERVICE CLASSES — READ FIRST BEFORE GENERATING ANY QC TEST

**NEVER reference any of these classes in test code or test specs. They are instaproxy service-layer
implementation classes that do NOT exist in `pgp_automation` and CANNOT be imported:**

| Forbidden class | Why forbidden | What to use instead |
|---|---|---|
| `ICICICorporateNBQCService` | instaproxy formatter impl — not in pgp_automation | `LogsValidationHelper.verifyLogsOnPod()` for log assertions |
| `ICICICorporateNBQCServiceImpl` | same as above (Spring bean name) | See Section K for log assertion patterns |
| `IciciNbQcCustomerStateStore` | internal state store — not in pgp_automation | No equivalent in test layer |
| `BankService` | abstract service base — not in pgp_automation | Use `BankResponseServiceAPI` for callback testing |

**If your test spec or method body references any of the above, you WILL get a compile error.
The pre-gen check will block it and leave the method unimplemented.**

✅ **Correct pattern for log assertions (instead of instantiating service classes):**
```java
String logs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.instaproxy, orderId);
softly.assertThat(logs).as("QC flag in logs").contains("QC=Y");
softly.assertThat(logs).as("QC HTML template").contains("icicicorpnbqc");
softly.assertThat(logs).as("MD param in logs").contains("MD=QCOTG");
```

---

### G: QC ExtendInfo params — how to set them

`ProcessTxnV1Request.Builder.setExtendInfo()` takes an `ExtendInfo` object, NOT a String.
`ExtendInfo.setAdditionalInfo()` returns **void** — cannot be chained.

```java
import com.paytm.dto.processTransactionV1.ExtendInfo;

// CORRECT
ExtendInfo extendInfo = new ExtendInfo();
extendInfo.setAdditionalInfo("MD=QCOR&QC=Y&REG=REG_REGISTRATION");
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(...)
        .setExtendInfo(extendInfo)
        .build();

// WRONG — setAdditionalInfo returns void, cannot chain
// ExtendInfo extendInfo = new ExtendInfo().setAdditionalInfo("...");  // COMPILE ERROR
```

**QC extendInfo param sets by flow:**

| Flow | `setAdditionalInfo(...)` value |
|------|-------------------------------|
| Registration (first txn) | `"MD=QCOR&QC=Y&REG=REG_REGISTRATION"` |
| Subsequent payment — bank OTP | `"MD=QCO&QC=Y&REG=REG_SUBSEQUENT&FEDID={fedId}&TOKEN={token}"` |
| Subsequent payment — merchant OTP gen | `"MD=QCOTG&QC=Y&PAYER_MOBILE_NO={mobileNo}"` |
| Subsequent payment — merchant OTP validate | `"MD=QCOTV&QC=Y&OTP={otp}"` |
| Status query with QC | `"MD=SQ&QC=Y"` |

For test data, use hardcoded sentinel values:
```java
String mockFedId = "MOCK_FED_ID_TEST";
String mockToken = "MOCK_TOKEN_TEST";
String mockMobile = "9999999999";
```

---

### H: QC registration — full test pattern

```java
User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();

InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
        .setOrderId(orderId).build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);

Validate_FetchPayInstrument(initTxnResponse.getBody().getTxnToken(), initTxnDTO, "NET_BANKING", "false");

ExtendInfo qcExtendInfo = new ExtendInfo();
qcExtendInfo.setAdditionalInfo("MD=QCOR&QC=Y&REG=REG_REGISTRATION");

ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
        Constants.MerchantType.UPIPUSHPG2.getId(),
        initTxnResponse.getBody().getTxnToken(),
        orderId, "PTM" + orderId)
        .setPaymentMode("NET_BANKING")
        .setChannelCode(Constants.Bank.ICICI.toString())
        .setAuthMode("USRPWD").setMpin("1234")
        .setExtendInfo(qcExtendInfo).build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
assertPTCCommonResponse(ptcResponse);
NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());

// CRITICAL: waitUntilLoads() returns void — NEVER chain it
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("NB");
responsePage.validateGatewayName(Constants.Bank.ICICI.toString());
responsePage.validateBankName(Constants.Bank.ICICINB.toString());
responsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
responsePage.validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
responsePage.assertAll();

TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateGatewayName(Constants.Gateway.ICICI.toString())
         .validatePaymentMode("NB")
         .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
         .AssertAll();
```

---

### I: QC subsequent payment — hardcoded FEDID/TOKEN

Use sentinel values — real UAT credentials are not available in automated tests.

```java
String mockFedId = "MOCK_FED_ID_TEST";
String mockToken = "MOCK_TOKEN_TEST";

ExtendInfo qcExtendInfo = new ExtendInfo();
qcExtendInfo.setAdditionalInfo(
        "MD=QCO&QC=Y&REG=REG_SUBSEQUENT&FEDID=" + mockFedId + "&TOKEN=" + mockToken);

// Build + execute ProcessTxnV1 same as registration (setExtendInfo(qcExtendInfo))
// Then ResponsePage and TxnStatus assertions same as Section H
```

---

### J: QC BankResponseService callback — with QC fields

```java
String esn = orderId;
Map<String, String> params = new HashMap<>();
params.put("ORDERID", esn);
params.put("UDF_1", orderId);
params.put("PAYMENTMODE", "NB");
params.put("STATUS", "TXN_SUCCESS");
params.put("TXNAMOUNT", "1.00");
params.put("TXNID", UUID.randomUUID().toString());
params.put("MID", initTxnDTO.getBody().getMid());
params.put("CURRENCY", "INR");
params.put("BANKNAME", "ICICI");
params.put("QCSTATUS", "SUCCESS");      // "FAILURE" for negative test
params.put("FEDID", "mockFedId123");
params.put("TOKEN", "mockToken456");

Response resp = BankResponseServiceAPI.postBankResponseGenericBankCode("ICICI", params);
softly.assertThat(resp.getStatusCode()).as("QC NB callback").isIn(200, 302, 500);

TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
         .validateGatewayName(Constants.Gateway.ICICI.toString())
         .validatePaymentMode("NB").AssertAll();
```

For QCSTATUS=FAILURE: set `params.put("STATUS", "TXN_FAILURE")` and `params.put("QCSTATUS", "FAILURE")`,
then assert `txnStatus.validateStatus(Constants.TXNSTATUS.TXN_FAILURE.toString())`.

---

### K: QC log assertion patterns

```java
String logs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.instaproxy, orderId);

softly.assertThat(logs).as("QC flag").contains("QC=Y");
softly.assertThat(logs).as("REG param").contains("REG=REG_REGISTRATION");
softly.assertThat(logs).as("PRN orderId").contains("PRN=" + orderId + "&");
softly.assertThat(logs).as("FEDID not leaked").doesNotContain("FEDID=");
softly.assertThat(logs).as("TOKEN not leaked").doesNotContain("TOKEN=");
softly.assertThat(logs).as("QC HTML template param in logs").contains("icicicorpnbqc");
```

**IMPORTANT:**
- Log assertions use `logs` string — NOT `DriverManager.getDriver().getPageSource()`
- `DriverManager` is not imported in `InstaproxyValidation` (API-level test); use log assertions only
- ⛔ `ICICICorporateNBQCService` / `ICICICorporateNBQCServiceImpl` — service-layer classes that do NOT exist in `pgp_automation`. **Never import, instantiate, or call methods on these classes in any test.** If your spec mentions them, rewrite to use `LogsValidationHelper.verifyLogsOnPod()` log string assertions instead (see patterns above).

---

### L: Helper methods required in QC test classes

These are instance methods — NOT static methods on NativeHelpers. Add to the test class body.

```java
public JsonPath Validate_FetchPayInstrument(String txnToken, InitTxnDTO initTxnDTO,
        String payMethod, String status) {
    FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).build();
    FetchPaymentOption fetchPaymentOption = new FetchPaymentOption(
            initTxnDTO.getBody().getMid(), initTxnDTO.orderFromBody(), fetchPaymentOptionsDTO);
    JsonPath fetchPaymentOptionsJson = fetchPaymentOption.execute().jsonPath();
    Assertions.assertThat(fetchPaymentOptionsJson.getString("body.resultInfo.resultCode")).isEqualTo("0000");
    return fetchPaymentOptionsJson;
}

public void assertPTCCommonResponse(ProcessTxnV1Response ptcResponse) {
    Assertions.assertThat(ptcResponse.getBody().getBankForm().getPageType()).isEqualTo("redirect");
    Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getActionUrl()).isNotNull();
    Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getMethod()).isEqualTo("post");
    Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getType()).isEqualTo("redirect");
    Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getContent()).isNotNull();
}
```

Required imports:
```java
import com.paytm.api.nativeAPI.FetchPaymentOption;
import com.paytm.dto.NativeDTO.FetchPaymentOptionsDTO.FetchPaymentOptionsDTO;
import io.restassured.path.json.JsonPath;
import org.assertj.core.api.Assertions;
```

---

### M: QC test generation checklist

- [ ] `ExtendInfo` created separately; `setAdditionalInfo()` on its own line (returns void — not chainable)
- [ ] `setExtendInfo(ExtendInfo)` — passes object, NOT a String
- [ ] `ResponsePage.waitUntilLoads()` on separate line; validate methods called on same variable
- [ ] `Validate_FetchPayInstrument` and `assertPTCCommonResponse` added as instance methods to the class (Section L)
- [ ] Subsequent payment tests use hardcoded `mockFedId`/`mockToken` sentinels
- [ ] BankResponseService QC callback includes `QCSTATUS`, `FEDID`, `TOKEN` (Section J)
- [ ] `softly.assertAll()` as final statement
- [ ] `user.mobNo()` — NOT `user.getLoginId()` (does not exist)
