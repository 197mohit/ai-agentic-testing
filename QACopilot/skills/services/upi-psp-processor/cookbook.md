# UPI PSP Processor — Test Cookbook

**Service:** `upi-psp-processor` (UPI PSP acquiring module inside instaproxy)
**Scope:** Static QR e2e transactions, External Order Pay (3P SQR), UPI PSP Consult Fee,
UPI CC Risk Blacklist validation, VPA validation, Online/Offline UPI PSP flows.

**Suite XMLs:**
- `pgp_automation/testsuite/Passed_Suites/upi.xml`
- `pgp_automation/testsuite/Passed_Suites/upi_offline.xml`

---

## COMPILE-SAFE API PATTERNS

### UpiPspProcessor — Static QR Push flow

```java
// STEP 1: Build StaticQrUpiPSP request
StaticQrUpiPSPRequest.Builder builder = new StaticQrUpiPSPRequest.Builder(
    mid,
    orderId,
    txnAmount,
    payerVpa,         // e.g. "9759417123vpa4ba@ptys"
    payeeVpa,         // e.g. "paytmTest@ptys"
    "",               // bankCode (empty for PSP)
    payerPaymentInstrumentFee  // "" for no fee
);
StaticQrUpiPSPRequest req = new StaticQrUpiPSPRequest(builder, "", orderId);

// STEP 2: Execute via UpiPspProcessor
UpiPspProcessor upiPspProcessor = new UpiPspProcessor(req);
Response response = upiPspProcessor.execute();

// STEP 3: Assert response
StaticQrUpiPSPResponse pspResp = response.then()
    .statusCode(200)
    .body("body.resultCode", Matchers.equalToIgnoringCase("SUCCESS"))
    .body("body.resultCodeId", Matchers.equalToIgnoringCase("001"))
    .body("body.txnAmount", Matchers.equalTo(txnAmount))
    .body("body.mid", Matchers.equalTo(mid))
    .extract().as(StaticQrUpiPSPResponse.class);

// STEP 4: Generate UPI intent pay callback (simulates bank ACK)
UPIIntentRequestDTO dto = new UPIIntentRequestDTO();
dto.setAmount(txnAmount)
   .setInstaUrl(LocalConfig.PGP_HOST)
   .setOrderId(orderId)
   .setExternalSerialNo(pspResp.getBody().getExternalSerialNo())
   .setTxnStatus(Constants.Intent_Callback.SUCCESS.getStatus())
   .setResponseCode(Constants.Intent_Callback.SUCCESS.getRespCode())
   .setResponseMessage(Constants.Intent_Callback.SUCCESS.getRespmsg())
   .setMid(mid);
PGPHelpers.generateUpiIntentPayRequest(dto)
    .then().statusCode(200)
    .body("body.resultCode", Matchers.equalToIgnoringCase("SUCCESS"));

// STEP 5: Poll TxnStatus
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
         .validatePaymentMode("UPI")
         .validateGatewayName(Constants.Gateway.PPBL.toString())
         .validateRespCode("01")
         .AssertAll();
```

**Key merchant types:**
- `Constants.MerchantType.OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_DISABLED_MID`
- `Constants.MerchantType.OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_ENABLED_MID`
- `Constants.MerchantType.MDR_FEE_ON_UPI_SUBTYPE` (for consult fee tests)
- `Constants.MerchantType.YES_BANK_SQR` (for 3P SQR ExternalOrderPay)
- `Constants.MerchantType.AXIS_BANK_SQR` (for Axis Bank 3P SQR)

---

### ExternalOrderPay — 3P SQR (YES Bank / Axis Bank)

```java
// Build order pay request
OrderPayUpiPsp orderPayUpiPsp = new OrderPayUpiPsp.Builder()
    .setRequestTimeStamp(String.valueOf(System.currentTimeMillis()))
    .setBankCode("YESF")
    .setTxnStatus("SUCCESS")
    .setTxnDate(String.valueOf(System.currentTimeMillis()))
    .setOrderId(orderId)
    .setPayeeVpa("jptest.psqs10u092@yestransact")
    .setMid(mid)
    .setBankTxnId(orderId)
    .setRefId(bankTxnId)
    .setPayerVpa("9007750080@ypay")
    .setTxnAmount("1.00")
    .build();

JsonPath jsonPath = OrderPayUpiPspRequest.orderPayUpiPsp(orderPayUpiPsp);
Assertions.assertThat(jsonPath.getString("body.resultCode")).isEqualTo("ACCEPTED_SUCCESS");
Assertions.assertThat(jsonPath.getString("body.resultCodeId")).isEqualTo("001");
Assertions.assertThat(jsonPath.getString("body.resultMsg")).isEqualTo("accepted success");

// Validate logs (PG2 downstream service)
String logsResponse = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.DOWN_STEAM_REQUEST_RESPONSE,
    orderPayUpiPsp.getBody().getOrderId(), "ACQUIRING_CREATE_ORDER_PAY_V2", "REQUEST");
Assertions.assertThat(logsResponse).contains("deemedTxnInfo");
Assertions.assertThat(logsResponse).contains("\"txnStatus\":\"SUCCESS\"");
Assertions.assertThat(logsResponse).contains("\"flowType\":\"3P_SQR\"");

// Poll TxnStatus
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
         .validateTxnType("SALE")
         .validateGatewayName(Constants.Gateway.YESSQR.toString())
         .validateRespCode("01")
         .validatePaymentMode("UPI")
         .AssertAll();
```

**Bank TxnId helper (12-digit RRN):**
```java
public static String bankTxnId() {
    Random rand = new Random();
    long result = (long)(rand.nextDouble() * 900000000000L) + 100000000000L;
    return String.valueOf(result);
}
```

---

### StaticQr E2E — Axis Bank callback

```java
// Axis Bank Mock callback (simulates bank ACK to instaproxy)
String callBackUrl = com.paytm.utils.merchant.Constants.PGP_HOST
    + "/instaproxy/bankresponse/AXIF/UPI/RESPONSE";
String esn = bankTxnId();  // 18-digit ESN
JsonPath path = AxisBankMockApi.axisBankMockApi(callBackUrl, "paytms.1000db@axis", esn, "1.00");
Assertions.assertThat(path.getString("orderStatus")).isEqualTo("Success");

// Validate instaproxy logs
String logsReq = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.instaproxy, esn,
    "c.p.p.i.c.i.UPIQRFlowCommand.notifyTheiaQRTxn", "Request");
Assertions.assertThat(logsReq).contains("\"bankCode\":\"AXIF\"");
Assertions.assertThat(logsReq).contains("\"txnStatus\":\"SUCCESS\"");

TxnStatus txnStatus = new TxnStatus(mid, esn);
txnStatus.executeUntilNotPending();
txnStatus.validateGatewayName(Constants.Gateway.AXIF.toString())
         .validateStatus("TXN_SUCCESS")
         .validatePaymentMode("UPI")
         .AssertAll();
```

**Note:** Axis Bank ESN is 18-digit; YES Bank ESN is 12-digit. Use appropriately sized RRN generators.

---

### UpiPspConsultFee — MDR fee on UPI subtype

```java
// STEP 1: InitTxn for MDR fee merchant
User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(),
        Constants.MerchantType.MDR_FEE_ON_UPI_SUBTYPE)
    .setTxnValue(txnAmount)
    .build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();

// STEP 2: FetchPaymentOptions to get payment options
FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).build();
FetchPaymentOption fetchPaymentOption = new FetchPaymentOption(
    initTxnDTO.getBody().getMid(), initTxnDTO.orderFromBody(), fetchPaymentOptionsDTO);
JsonPath opts = fetchPaymentOption.execute().jsonPath();
Assertions.assertThat(opts.getString("body.resultInfo.resultStatus")).isEqualTo("S");

// STEP 3: UpiPspConsultFee — validates fee calculation per instrument
// payerPaymentInstrument: "UPI_SAVINGS", "UPI_CREDITLINE"
UpiPspConsultFee consultFee = new UpiPspConsultFee(txnToken, payerVpa, payerPaymentInstrument, txnAmount);
JsonPath feeResp = consultFee.execute().jsonPath();
Assertions.assertThat(feeResp.getString("body.resultInfo.resultCode")).isEqualTo("0000");
```

---

### TxnStatus — Polling pattern

```java
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();  // polls until status != PENDING
txnStatus
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(orderId)
    .validateTxnAmount(txnAmount)
    .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validatePaymentMode("UPI")
    .validateGatewayName(Constants.Gateway.PPBL.toString())
    .validateMid(mid)
    .AssertAll();
```

---

## MERCHANT TYPE REFERENCE

| Constant | Description |
|----------|-------------|
| `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_DISABLED_MID` | Offline small merchant, CC risk blacklist disabled |
| `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_ENABLED_MID` | Offline small merchant, CC risk blacklist enabled |
| `YES_BANK_SQR` | 3P Static QR via YES Bank |
| `AXIS_BANK_SQR` | 3P Static QR via Axis Bank |
| `MDR_FEE_ON_UPI_SUBTYPE` | MDR fee merchant for consult fee tests |
| `UPI_LITE_CC` | UPI Lite + UPI CC (online push + offline QR) |
| `UPILITE` | UPI Lite FF4J flag tests only |
| `UPI_CC_ADDNPAY` | ccOnUPI + CONVERT_TO_ADDANDPAY = ON |
| `UPI_CC_ADDNPAY_OFF` | ccOnUPI + CONVERT_TO_ADDANDPAY = OFF |
| `UPI_CC_ADDNPAY_NO` | ccOnUPI + CONVERT_TO_ADDANDPAY = absent |

---

## GATEWAY NAME REFERENCE

| Constant | Actual value |
|----------|-------------|
| `Constants.Gateway.PPBL` | PPBL (Paytm Payments Bank) |
| `Constants.Gateway.YESSQR` | YESSQR (YES Bank Static QR) |
| `Constants.Gateway.AXIF` | AXIF (Axis Bank) |

---

## CALLBACK URL PATTERNS

```java
// PPBL UPI push response
LocalConfig.PGP_HOST + "/instaproxy/secureresponse/PTYBLI/UPI/PUSH/RESP"

// Axis Bank UPI response
com.paytm.utils.merchant.Constants.PGP_HOST + "/instaproxy/bankresponse/AXIF/UPI/RESPONSE"
```

---

## LOG VALIDATION PATTERN

```java
// Validate PG2 downstream request logs
String logs = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.DOWN_STEAM_REQUEST_RESPONSE,
    orderId, "ACQUIRING_CREATE_ORDER_PAY_V2", "REQUEST");
Assertions.assertThat(logs).contains("deemedTxnInfo");
Assertions.assertThat(logs).contains("\"fundBackTrigger\":false");
Assertions.assertThat(logs).contains("\"flowType\":\"3P_SQR\"");

// Validate instaproxy logs
String instaLogs = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.instaproxy,
    esn, "c.p.p.i.c.i.UPIQRFlowCommand.notifyTheiaQRTxn", "Request");
```

---

## UPI CREDIT CARD (UPI CC) — Exact Patterns

**Source:** `scripts/api/UPI/UpiCreditCard.java`

> UPI CC is different from regular UPI — uses credit card on UPI rails.
> `setPaymentMode("UPI")` stays "UPI" — NOT "UPI_CREDIT_CARD".
> Gateway = `"PPBEX"` — NOT `"PPBL"` (regular UPI).

### Setup
```java
User user = userManager.getForRead(Label.UPILITECC);   // special label — NOT UPIPG2FF4JCONFIGUSER
Constants.MerchantType merchant = Constants.MerchantType.UPI_LITE_CC;
```

### Sub-flow A — Online UPI Push CC (no QR)
```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), merchant).build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();

// FPO V2 — assert CC mode available
Validate_FetchPayInstrument(txnToken, initTxnDTO, "UPI", "false");

// ProcessTxnV1 — 4-arg Builder (mid, txnToken, orderId, null)
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        merchant.getId(), initTxnResponse.getBody().getTxnToken(),
        initTxnDTO.getBody().getOrderId(), null)     // custId = null for push
    .setPaymentMode("UPI")                           // still "UPI" — NOT "UPI_CREDIT_CARD"
    .setPreferredOtpPage("bank")                     // UPI CC specific
    .setChannelCode("push")
    .setChannelId("WAP")
    .setMpin(PaymentDTO.CC_MPIN)                     // UPI CC specific
    .setRiskExtendInfo(PaymentDTO.CC_RISKEXTENDEDINFO) // UPI CC specific
    .setCreditBlock(PaymentDTO.CC_CREDITBLOCK)        // UPI CC specific
    .build();
NativeHelpers.executeProcessTxnV1(req);

// TxnStatus — gatewayName = "PPBEX" (NOT "PPBL")
TxnStatus txnStatus = new TxnStatus(merchant.getId(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
         .validatePaymentMode("UPI")
         .validateGatewayName("PPBEX")               // CRITICAL: PPBEX not PPBL
         .validateRespCode("01").validateRespMsg("Txn Success")
         .AssertAll();

// Log check — confirm credit card instrument
String pay = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy,
        initTxnDTO.getBody().getOrderId(), "Payment Request");
String esn = pay.substring(pay.indexOf("Payment Request") + 54, pay.indexOf(" | URL"));
String callBack = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy,
        esn, "Payload received from UPI");
Assertions.assertThat(callBack).contains("\"paymentInstrument\":\"CREDIT_CARD\"");
```

### Sub-flow B — Online UPI Collect CC
```java
// custId = "PTM" + orderId for collect (same as NB)
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        mid, txnToken, orderId, "PTM" + orderId)
    .setPaymentMode("UPI")
    .setTxnValue(txnamount)
    .setAuthMode("USRPWD")
    .setPayerAccount("test9972746530@paytm")         // payer VPA
    .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(req);
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).isEqualTo("S");
NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads().assertAll();           // lowercase a
```

### Sub-flow C — Offline QR Push CC
```java
User user = userManager.getForWrite(Label.UPILITECC);  // getForWrite for offline QR
String qrCodeId = QRHelper.generateQRViaWallet(merchantType);

// FetchQRPaymentDetails V2
FetchQRPaymentDetailsDTO dto = new FetchQRPaymentDetailsDTO.Builder()
        .setQRCodeId(qrCodeId).setMID(merchantType.getId())
        .setTokenType("SSO").setToken(user.ssoToken()).setVersion("v2").build();
dto.getHead().setVersion("v2");
JsonPath fetchQRResponse = new FetchQRPaymentDetails(dto, "V2").execute().jsonPath();
String orderId = fetchQRResponse.getString("body.paymentOptions.orderId");

// ProcessTxnV1 — 5-arg Builder for offline (mid, tokenType, token, orderId, amount)
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        merchantType.getId(), "SSO", user.ssoToken(), orderId, "2")
    .setPaymentMode("UPI")
    .setPreferredOtpPage("bank")
    .setChannelCode("push").setChannelId("APP")
    .setQRCodeId(qrCodeId)
    .setUpiAccRefId("242393")                        // UPI acc reference
    .setSeqNumber("PTM7cd75a30f600471f8eeada94a80cf1bd")
    .setMpin(PaymentDTO.CC_MPIN)
    .setRiskExtendInfo(PaymentDTO.CC_RISKEXTENDEDINFO)
    .setCreditBlock(PaymentDTO.CC_CREDITBLOCK)
    .setExtendInfoStaticFlow()                       // offline QR specific
    .setCardInfo(null)                               // null for offline CC
    .build();
NativeHelpers.executeProcessTxnV1(req);
```

### UPI CC Critical Traps

| Trap | Wrong ❌ | Correct ✅ |
|------|---------|-----------|
| User label | `UPIPG2FF4JCONFIGUSER` | `Label.UPILITECC` |
| Merchant | `UPIPUSHPG2` | `MerchantType.UPI_LITE_CC` |
| setPaymentMode | `"UPI_CREDIT_CARD"` | `"UPI"` (payment mode stays UPI) |
| gatewayName | `Gateway.PPBL` = "PPBL" | `"PPBEX"` (hardcoded string, no Gateway constant) |
| CC-specific setters | skip | `setMpin(CC_MPIN)` + `setRiskExtendInfo(CC_RISKEXTENDEDINFO)` + `setCreditBlock(CC_CREDITBLOCK)` |
| Offline QR Builder | 4-arg | 5-arg: `(mid, "SSO", ssoToken, orderId, amount)` |
| Offline `setCardInfo` | `setCardInfo("|4xxx...")` | `setCardInfo(null)` |

### FPO ccOnUPI Flag Merchants
```java
Constants.MerchantType.UPI_CC_ADDNPAY       // CONVERT_TO_ADDANDPAY_TXN = ON
Constants.MerchantType.UPI_CC_ADDNPAY_OFF   // CONVERT_TO_ADDANDPAY_TXN = OFF
Constants.MerchantType.UPI_CC_ADDNPAY_NO    // CONVERT_TO_ADDANDPAY_TXN = not present
// FPO assert: body.ccOnUPIAllowed = "true"
```

---

## UPI LITE — Exact Patterns

**Source:** `scripts/api/UPI/UpiLite.java`

> UPI Lite = low-value UPI payments from a pre-loaded Lite balance.
> `setPaymentMode("UPI_LITE")` — different from "UPI".
> `validatePaymentMode("UPI")` in TxnStatus — Lite shows as "UPI" in status.
> `validateGatewayName("PPBEX")` — same as UPI CC.

### Setup
```java
User user = userManager.getForRead(Label.UPILITECC);    // same label as UPI CC
Constants.MerchantType merchant = Constants.MerchantType.UPI_LITE_CC;
// or: MerchantType.UPILITE  (for FF4J flag-only tests)
```

### FPO V2 — special Lite params
```java
// CRITICAL: FPO for Lite needs 3 extra params vs regular FPO
FetchPaymentOptionsDTO fpoDto = new FetchPaymentOptionsDTO.Builder(txnToken)
        .setMid(merchant.getId())
        .setGenerateOrderId(orderId)
        .setIsLiteEligible(true)    // true → UPI_LITE appears in response
        .setTpap(true)              // required for Lite
        .build();
// Assert: body.merchantPayOption.paymentModes.paymentMode contains "UPI_LITE"
```

### Online Push — 6-arg ProcessTxnV1 Builder
```java
// CRITICAL: 6 args — (mid, txnToken, orderId, null, null, null)
// Regular NB = 4 args, EMI = 5 args, UPI Lite online = 6 args
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        merchant.getId(), txnToken, orderId, null, null, null)
    .setPaymentMode("UPI_LITE")
    .setPreferredOtpPage("bank")
    .setAuthMode("USRPWD")
    .setChannelCode("push").setChannelId("WAP")
    .setUpiAccRefId("236077")
    .setCreditBlock(PaymentDTO.LITE_CREDITBLOCK)    // NOT CC_CREDITBLOCK
    .build();
ProcessTxnV1Response response = NativeHelpers.executeProcessTxnV1(req);

// Extract ARPC from Lite response
String arpc = response.getBody().getUpiLiteResponseData().getArpc();
```

### Offline QR Push — 8-arg ProcessTxnV1 Builder
```java
// getForWrite for offline
User user = userManager.getForWrite(Label.UPILITECC);
String qrCodeId = QRHelper.generateQRViaWallet(merchantType);
// FetchQRDetails: .setIsLiteEligible(true).build() + dto.getHead().setVersion("v2")
String orderId = fetchQRResponse.getString("body.paymentOptions.orderId");

// CRITICAL: 8-arg Builder — adds tokenType, token, txnAmount, paymentMode, extra
ProcessTxnV1Request req = new ProcessTxnV1Request
        .Builder(merchant.getId(), "SSO", user.ssoToken(), orderId, "2", null, "UPI_LITE", null)
    .setQRCodeId(qrCodeId)
    .setExtendInfoStaticFlow()
    .setCreditBlock(PaymentDTO.LITE_CREDITBLOCKQR)   // QR variant — NOT LITE_CREDITBLOCK
    .setRiskExtendInfo(PaymentDTO.LITE_RISKEXTENDEDINFO)
    .setChannelId("APP")
    .build();
req.getBody().getUpiLiteRequestData();               // trigger internal setup
String arpc = NativeHelpers.executeProcessTxnV1(req).getBody().getUpiLiteResponseData().getArpc();
```

### TxnStatus
```java
txnStatus.validateStatus("TXN_SUCCESS")
         .validatePaymentMode("UPI")    // "UPI" — NOT "UPI_LITE"
         .validateGatewayName("PPBEX") // NOT "PPBL"
         .AssertAll();
```

### ARPC Log Check
```java
String pay = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, orderId, "Payment Request");
String esn = pay.substring(pay.indexOf("Payment Request") + 54, pay.indexOf(" | URL"));
String callBack = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, esn, "Payload received from UPI");
Assertions.assertThat(callBack).contains("\"arpc\":\"" + arpc + "\"");
```

### FF4J staticPrefUpdateApi
```java
staticPrefUpdateApi ss = new staticPrefUpdateApi();
ss.buildRequestStaticPref("UPI_LITE_ENABLED", "Y", mid);  // "Y" or "N"
ss.execute();
```

### UPI Lite Critical Traps

| Trap | Wrong ❌ | Correct ✅ |
|------|---------|-----------|
| setPaymentMode | `"UPI"` | `"UPI_LITE"` |
| validatePaymentMode (TxnStatus) | `"UPI_LITE"` | `"UPI"` |
| Online Builder args | 4-arg like NB | **6-arg**: `(mid, txnToken, orderId, null, null, null)` |
| Offline Builder args | 4 or 5 arg | **8-arg**: `(mid, "SSO", ssoToken, orderId, "2", null, "UPI_LITE", null)` |
| CreditBlock constant (online) | `CC_CREDITBLOCK` | `LITE_CREDITBLOCK` |
| CreditBlock constant (offline) | `LITE_CREDITBLOCK` | `LITE_CREDITBLOCKQR` (different for QR) |
| RiskExtendInfo (online) | set it | **NOT set** for online push |
| RiskExtendInfo (offline) | skip | `LITE_RISKEXTENDEDINFO` **must be set** |
| ARPC extraction | skip | `response.getBody().getUpiLiteResponseData().getArpc()` — then log verify |

### PaymentDTO Constants for UPI Lite
```java
PaymentDTO.LITE_CREDITBLOCK       // online push
PaymentDTO.LITE_CREDITBLOCKQR     // offline QR push
PaymentDTO.LITE_RISKEXTENDEDINFO  // offline only
```

---

## VARIANT TABLE

| Variant | Merchant | Flow | Suite |
|---------|----------|------|-------|
| UPI CC risk blacklist disabled | `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_DISABLED_MID` | StaticQR push | upi.xml |
| UPI CC risk blacklist enabled | `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_ENABLED_MID` | StaticQR push | upi.xml |
| YES Bank 3P SQR success | `YES_BANK_SQR` | ExternalOrderPay | upi.xml |
| YES Bank 3P SQR failure | `YES_BANK_SQR` | ExternalOrderPay failure | upi.xml |
| Axis Bank SQR e2e | `AXIS_BANK_SQR` | Bank callback mock | upi.xml |
| MDR fee UPI savings | `MDR_FEE_ON_UPI_SUBTYPE` | UpiPspConsultFee | upi.xml |
| MDR fee UPI credit line | `MDR_FEE_ON_UPI_SUBTYPE` | UpiPspConsultFee | upi.xml |
| VPA validation offline | Any offline merchant | UpiPspValidateVpa | upi_offline.xml |
| UPI CC online push | `UPI_LITE_CC` | UpiCreditCard | upi.xml |
| UPI CC online collect | `UPI_LITE_CC` | UpiCreditCard | upi.xml |
| UPI CC offline QR push | `UPI_LITE_CC` | UpiCreditCard | upi_offline.xml |
| UPI CC offline QR collect | `UPI_LITE_CC` | UpiCreditCard | upi_offline.xml |
| UPI Lite online push | `UPI_LITE_CC` | UpiLite | upi.xml |
| UPI Lite offline QR push | `UPI_LITE_CC` | UpiLite | upi_offline.xml |
| UPI Lite FF4J (pref Y + eligible=false) | `UPI_LITE_CC` | UpiLite | upi.xml |
| UPI Lite FF4J (pref N + eligible=true) | `UPILITE` | UpiLite | upi.xml |


---

## VALIDATION CHECKLIST

- [ ] `userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER)` — PPI wallet tests ke liye sahi label
- [ ] Correct merchant type: `UPIPPI_WALLET_ENABLED_MID` (positive), `UPIPPI_WALLET_DISABLED_*` / `*_FLAG_OFF_*` (negative)
- [ ] FPO assert: `upiSubTypeMerchantEligibility` contains `"UPI_PPIWALLET"` (NOT `"PPI_WALLET"`)
- [ ] FPO negative: `upiSubTypeMerchantEligibilityAddnPay` doesNotContain `"UPI_PPIWALLET"`
- [ ] recAuth response: `bankForm.pageType="redirect"`, `actionUrl` non-null, `method="POST"`
- [ ] `payerPaymentInstrument = "PPI_WALLET"` in ProcessTxnV1 request (NOT `"UPI_PPIWALLET"`)
- [ ] `payerAccount` = paytm wallet VPA format (e.g. `"9759417329@paytmwallet"`)
- [ ] TxnStatus: `executeUntilNotPending()` before any status assertion — never immediate
- [ ] orderId: `CommonHelpers.generateOrderId()` — never hardcoded
- [ ] `Assertions.assertThat(...)` from `org.assertj.core.api.Assertions` — NOT `org.testng.Assert`
- [ ] SoftAssertions where multiple assertions exist: `softly.assertAll()` at end
