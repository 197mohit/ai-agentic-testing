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
