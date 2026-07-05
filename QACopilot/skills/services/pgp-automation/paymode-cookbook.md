# Paymode Cookbook — All Payment Modes (Exact Java Patterns)

**Source:** Extracted from actual test files — CC_PG2.java, PG2Debitcard.java, PG2Wallet.java,
PG2PostPaid.java, NBPG2.java, PureHybrid.java, UpiPspProcessorTests.java

**Rule:** Use ONLY the class names, method signatures, and builder patterns shown here.
Never invent alternatives. If something is not listed → ask or grep the source.

---

## ⚡ Critical Traps — Read First

| Trap | Wrong ❌ | Correct ✅ |
|------|---------|-----------|
| Wallet paymentMode in FPO | `"WALLET"` | `"BALANCE"` |
| Wallet paymentMode in TxnStatus | `"WALLET"` | `"PPI"` |
| PostPaid mode string | `"POSTPAID"` | `"PAYTM_DIGITAL_CREDIT"` |
| PostPaid in TxnStatus | `"POSTPAID"` | `"Paytm Postpaid"` (with space) |
| Wallet custId | `"PTM" + orderId` | `""` (empty string) |
| PostPaid custId | `"PTM" + orderId` | `""` (empty string) |
| NB custId | `""` | `"PTM" + orderId` |
| CC/DC execute | `NativeHelpers.executeProcessTxnV1()` | `checkoutPage.createNativeOrder(orderDTO, true)` |
| NB execute | `checkoutPage.createNativeOrder()` | `NativeHelpers.executeProcessTxnV1()` |
| ResponsePage chain | `new ResponsePage().waitUntilLoads().validate...` | `ResponsePage rp = new ResponsePage(); rp.waitUntilLoads(); rp.validate...` |
| TxnStatus assert | `.assertAll()` | `.AssertAll()` (uppercase A) |
| ResponsePage assert | `.AssertAll()` | `.assertAll()` (lowercase a) |
| Wallet user type | `getForRead(...)` | `getForWrite(...)` |
| Hybrid user label | `Label.UPIPG2FF4JCONFIGUSER` | `Label.PG2WALLETUSER` |
| CC pending amount | `"99.51"` | `"99.84"` |
| NB pending amount | `"99.84"` | `"99.51"` |

---

## 1. NET BANKING (NB)

**Source:** `scripts/api/NetBanking/NBPG2.java`

### Setup
```java
User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
Constants.MerchantType merchant = Constants.MerchantType.UPIPUSHPG2;
String mid = merchant.getId();
```

### InitTxn
```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), merchant)
        .setOrderId(LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId())
        .build();
String orderId = initTxnDTO.getBody().getOrderId();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();
```

### FetchPaymentOption (assert NET_BANKING enabled)
```java
// FPO mode string: "NET_BANKING"
Validate_FetchPayInstrument(txnToken, initTxnDTO, "NET_BANKING", "false");
```

### ProcessTxnV1 — NB specific
```java
// custId = "PTM" + orderId  (NB ONLY — wallet/postpaid use "")
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        mid, txnToken, orderId, "PTM" + orderId)
    .setPaymentMode("NET_BANKING")
    .setChannelCode(Constants.Bank.ICICI.toString())  // or HDFC
    .setAuthMode("USRPWD")
    .setMpin("1234")
    .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(req);
```

### Assert PTC redirect response (NB is async → redirect)
```java
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).isEqualTo("S");
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultCode()).isEqualTo("0000");
Assertions.assertThat(ptcResponse.getBody().getBankForm().getPageType()).isEqualTo("redirect");
Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getActionUrl()).isNotNull();
```

### Submit bank redirect (ORDER MATTERS — notify FIRST)
```java
CommonHelpers.webFormContextNotify(orderId);                    // 1st
NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());  // 2nd
```

### ResponsePage — Success
```java
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)  // only on success, skip for pending
    .validateCurrency("INR")
    .validateMid(mid)
    .validateOrderId(orderId)
    .validatePaymentMode("NB")
    .validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode())
    .validateRespMsg(Constants.ResponseCode.TXN_SUCCESS.getRespMsg())
    .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    .validateTxnAmount(CommonHelpers.stringToDoubleWithTwoDigitAfterDecimalPoint(
            initTxnDTO.txnAmountFromBody()))
    .validateTxnDate(new Date())
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateGatewayName(Constants.Bank.ICICI.toString())   // "ICICI" (bank code)
    .validateBankName(Constants.Bank.ICICINB.toString())    // "ICICINB" (bank name variant)
    .assertAll();   // lowercase 'a'
```

### TxnStatus Poll
```java
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(orderId)
    .validateTxnAmount(initTxnDTO.txnAmountFromBody())
    .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    .validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode())
    .validateRespMsg(Constants.ResponseCode.TXN_SUCCESS.getRespMsg())
    .validatePaymentMode("NB")
    .validateGatewayName(Constants.Gateway.ICICI.toString())
    .validateMid(mid)
    .AssertAll();   // uppercase 'A'
```

### Data Triggers
```
DEFAULT amount → TXN_SUCCESS
setTxnValue("99.51") → PENDING
```

### Bank Constants
```java
Constants.Bank.ICICI      // channelCode + gatewayName: "ICICI"
Constants.Bank.ICICINB    // bankName: "ICICINB"
Constants.Bank.HDFC       // channelCode + gatewayName: "HDFC"
Constants.Bank.HDFCBANK   // bankName: "HDFCBANK"
Constants.Gateway.ICICI   // TxnStatus gatewayName
Constants.Gateway.HDFC    // TxnStatus gatewayName
```

### Notification
```java
CommonHelpers.verifyPaymentNotify(orderId);  // after success
```

---

## 2. CREDIT CARD (CC)

**Source:** `scripts/api/CC/CC_PG2.java`

### Setup
```java
User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
Constants.MerchantType merchant = Constants.MerchantType.PG2_CC_DC;
String mid = merchant.getId();
```

### InitTxn
```java
// Note: NO .setOrderId() here — orderId auto-generated
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), merchant).build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();
String orderID = initTxnDTO.getBody().getOrderId();
```

### FetchPaymentOption
```java
// FPO mode string: "CREDIT_CARD"
Validate_FetchPayInstrument(txnToken, initTxnDTO, "CREDIT_CARD", "false");
```

### Build cardInfo + OrderDTO (CC uses OrderFactory.Native — NOT ProcessTxnV1Request)
```java
PaymentDTO paymentDTO = new PaymentDTO();
// cardInfo format: "|{cardNumber}|{cvv}|{expMonth}{expYear}"
String cardInfo = "|" + paymentDTO.VISA_CREDIT_CARD_NUMBER
        + "|" + paymentDTO.getCvvNumber()
        + "|" + paymentDTO.getExpMonth() + paymentDTO.getExpYear();

OrderDTO orderDTO = new OrderFactory.Native(merchant, initTxnDTO.orderFromBody(), txnToken, PayMethodType.CREDIT_CARD)
        .setORDER_ID(orderID)
        .setCardInfo(cardInfo)
        .setAUTH_MODE("otp")
        .setCHANNEL_ID("WAP")
        .build();
```

### Execute — CC uses checkoutPage.createNativeOrder() (NOT NativeHelpers)
```java
checkoutPage.createNativeOrder(orderDTO, true);
// second param true = wait for response page
```

### ResponsePage
```java
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderId(orderDTO.getORDER_ID())
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validateStatus("TXN_SUCCESS");
// Note: CC ResponsePage doesn't chain assertAll() inline — validate then separate assertAll
responsePage.assertAll();
```

### TxnStatus
```java
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
// CC-specific: TXNID contains "0000"
Assertions.assertThat(txnStatus.txnStatusResponse.TXNID.contains("0000")).isTrue();
txnStatus
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(initTxnDTO.getBody().getOrderId())
    .validateTxnAmount(initTxnDTO.txnAmountFromBody())
    .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    .validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode())
    .validateRespMsg(Constants.ResponseCode.TXN_SUCCESS.getRespMsg())
    .validatePaymentMode("CC")
    .validateMid(mid)
    .AssertAll();
```

### Data Triggers
```
DEFAULT or setTxnValue("100") → TXN_SUCCESS
setTxnValue("99.84")          → PENDING
setTxnValue("99.99")          → TXN_FAILURE (bank decline)
```

### Notification
```java
CommonHelpers.verifyPaymentNotify(orderID);
```

---

## 3. DEBIT CARD (DC)

**Source:** `scripts/api/Debitcard/PG2Debitcard.java`

### Setup — same as CC
```java
User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
Constants.MerchantType merchant = Constants.MerchantType.PG2_CC_DC;
String mid = merchant.getId();
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), merchant)
        .setTxnValue("100").build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();
String orderID = initTxnDTO.getBody().getOrderId();
```

### FetchPaymentOption
```java
// FPO mode string: "DEBIT_CARD"
Validate_FetchPayInstrument(txnToken, initTxnDTO, "DEBIT_CARD", "false");
```

### Build cardInfo + OrderDTO
```java
PaymentDTO paymentDTO = new PaymentDTO();
// DC uses DEBIT_CARD_NUMBER (not VISA_CREDIT_CARD_NUMBER)
String cardInfo = "|" + paymentDTO.DEBIT_CARD_NUMBER
        + "|" + paymentDTO.getCvvNumber()
        + "|" + paymentDTO.getExpMonth() + paymentDTO.getExpYear();

OrderDTO orderDTO = new OrderFactory.Native(merchant, initTxnDTO.orderFromBody(), txnToken, PayMethodType.DEBIT_CARD)
        .setMID(mid)              // DC adds .setMID() — CC does NOT
        .setORDER_ID(orderID)
        .setCardInfo(cardInfo)
        .setAUTH_MODE("otp")
        .setCHANNEL_ID("WAP")
        .build();
```

### Execute (same as CC)
```java
checkoutPage.createNativeOrder(orderDTO, true);
```

### ResponsePage
```java
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderId(orderDTO.getORDER_ID())
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validateStatus("TXN_SUCCESS")
    .assertAll();
```

### TxnStatus
```java
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
// DC-specific: uses txnStatus.getResponse() not txnStatusResponse
Assertions.assertThat(txnStatus.getResponse().getTXNID()).contains("0000");
txnStatus
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(initTxnDTO.getBody().getOrderId())
    .validateTxnAmount(initTxnDTO.txnAmountFromBody())
    .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    .validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode())
    .validateRespMsg(Constants.ResponseCode.TXN_SUCCESS.getRespMsg())
    .validatePaymentMode("DC")
    .validateGatewayName(Constants.Gateway.HDFC.toString())
    .validateMid(merchant.getId())
    .AssertAll();
```

### Data Triggers (same as CC)
```
setTxnValue("100")   → TXN_SUCCESS
setTxnValue("99.84") → PENDING
```

---

## 4. WALLET (PPI)

**Source:** `scripts/api/Wallet/PG2Wallet.java`

### Setup — getForWRITE (not Read) + modifyBalance FIRST
```java
// MUST be getForWrite — wallet balance is modified
User user = userManager.getForWrite(Label.UPIPG2FF4JCONFIGUSER);
// Set wallet balance to 10 BEFORE InitTxn
WalletHelpers.modifyBalance(user, 10.0);
```

### InitTxn
```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), MerchantType.UPIPUSHPG2).build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();
String orderID = initTxnDTO.orderFromBody();
```

### FetchPaymentOption
```java
// FPO mode string: "BALANCE" (NOT "WALLET")
Validate_FetchPayInstrument(txnToken, initTxnDTO, "BALANCE", "false");
```

### ProcessTxnV1 — Wallet specific
```java
// custId = "" (empty string) for wallet
// paymentMode = "BALANCE" (NOT "WALLET")
// NO setChannelCode, NO setMpin
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        MerchantType.UPIPUSHPG2.getId(), txnToken, initTxnDTO.getBody().getOrderId(), "")
    .setPaymentMode("BALANCE")
    .setAuthMode("USRPWD")
    .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(req);
```

### Assert PTC — Wallet is SYNCHRONOUS (different overload)
```java
// Use overload with initTxnDTO (NOT the redirect version)
assertPTCCommonResponse(ptcResponse, initTxnDTO);
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).isEqualTo("S");
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultCode()).isEqualTo("0000");
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultMsg()).isEqualTo("Success");
// paymentMode in response = "PPI" (NOT "WALLET" or "BALANCE")
Assertions.assertThat(ptcResponse.getBody().getTxnInfo().getPAYMENTMODE()).isEqualTo("PPI");
Assertions.assertThat(ptcResponse.getBody().getTxnInfo().getRESPCODE()).isEqualTo("01");
Assertions.assertThat(ptcResponse.getBody().getTxnInfo().getSTATUS())
        .isEqualTo(Constants.TXNSTATUS.TXN_SUCCESS.toString());
```

### ESN verification (wallet ESN = 19 chars)
```java
verifyEsnLength(initTxnDTO, 19);
// Note: uses initTxnDTO overload (not orderId string)
```

### TxnStatus
```java
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(initTxnDTO.getBody().getOrderId())
    .validateTxnAmount(initTxnDTO.txnAmountFromBody())
    .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validatePaymentMode("PPI")                              // NOT "WALLET"
    .validateGatewayName(Constants.Gateway.WALLET.toString())
    .validateMid(MerchantType.UPIPUSHPG2.getId())
    .AssertAll();
```

### Notification
```java
CommonHelpers.verifyPaymentNotify(orderID);
```

### Failed wallet scenario
```java
// Set balance low, set txnAmount very high → insufficient balance
WalletHelpers.modifyBalance(user, 10.0);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), MerchantType.UPIPUSHPG2)
        .setTxnValue("200000").build();  // way above balance
// ... same ProcessTxnV1 ...
// PTC result for failure:
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).isEqualTo("F");
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultCode()).isEqualTo("0001");
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultMsg())
        .isEqualTo(Constants.ResponseCode.WALLET_INSUFFICIENT_BALANCE.getRespMsg());
Assertions.assertThat(ptcResponse.getBody().getTxnInfo().getSTATUS())
        .isEqualTo(Constants.TXNSTATUS.TXN_FAILURE.toString());
```

---

## 5. POSTPAID (Paytm Postpaid)

**Source:** `scripts/api/PostPaid/PG2PostPaid.java`

### Setup
```java
User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
// Merchant same as wallet: UPIPUSHPG2
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), MerchantType.UPIPUSHPG2).build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();
String orderID = initTxnDTO.getBody().getOrderId();
```

### FetchPaymentOption
```java
// FPO mode string: "PAYTM_DIGITAL_CREDIT"
Validate_FetchPayInstrument(txnToken, initTxnDTO, "PAYTM_DIGITAL_CREDIT", "false");
```

### ProcessTxnV1 — PostPaid specific
```java
// custId = "" (empty), channelId = "WEB" (not WAP), authMode = "3D"
// NO setChannelCode, NO setMpin
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        MerchantType.UPIPUSHPG2.getId(), txnToken, initTxnDTO.getBody().getOrderId(), "")
    .setPaymentMode("PAYTM_DIGITAL_CREDIT")
    .setAuthMode("3D")
    .setChannelId("WEB")   // WEB not WAP
    .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(req);
```

### Assert PTC (synchronous like wallet)
```java
assertPTCCommonResponse(ptcResponse, initTxnDTO);
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).isEqualTo("S");
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultCode()).isEqualTo("0000");
// paymentMode in response = "Paytm Postpaid" (full name with space)
Assertions.assertThat(ptcResponse.getBody().getTxnInfo().getPAYMENTMODE()).isEqualTo("Paytm Postpaid");
Assertions.assertThat(ptcResponse.getBody().getTxnInfo().getRESPCODE()).isEqualTo("01");
Assertions.assertThat(ptcResponse.getBody().getTxnInfo().getSTATUS())
        .isEqualTo(Constants.TXNSTATUS.TXN_SUCCESS.toString());
```

### ESN verification
```java
// PostPaid uses orderId string (not initTxnDTO) — different from Wallet!
CommonHelpers.verifyEsnLength(orderID, 19);
```

### TxnStatus
```java
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(initTxnDTO.getBody().getOrderId())
    .validateTxnAmount(initTxnDTO.txnAmountFromBody())
    .validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validatePaymentMode("Paytm Postpaid")                    // full name WITH space
    .validateGatewayName(Constants.Gateway.PAYTMCC.toString())
    .validateMid(MerchantType.UPIPUSHPG2.getId())
    .AssertAll();
```

---

## 6. HYBRID (PPI + CC/DC)

**Source:** `scripts/PureHybrid/PureHybrid.java`

### Setup — different Label!
```java
Double txnAmount = 2.0;
User user = userManager.getForWrite(Label.PG2WALLETUSER);    // NOT UPIPG2FF4JCONFIGUSER
String merchantId = Constants.MerchantType.PURE_HYBRID.getId();

OrderDTO orderDTO = new OrderFactory.PGOnly(merchantId, theme)
        .setSSO_TOKEN(user.ssoToken())
        .setTXN_AMOUNT(txnAmount.toString())
        .build();

// Set wallet balance = txnAmount - 1 (wallet will be short by 1 → forces card top-up)
WalletHelpers.modifyBalance(user, Double.parseDouble(orderDTO.getTXN_AMOUNT()) - 1);
```

### Execute — UI flow
```java
CheckoutPage checkoutPage = new CheckoutPage();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.waitUntilLoads();
cashierPage.payBy(Constants.PayMode.CC);   // or DC for Hybrid+DC
```

### ResponsePage
```java
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage
    .validatePaymentMode("HYBRID")
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validateStatus("TXN_SUCCESS")
    .validateTxnAmount(orderDTO.getTXN_AMOUNT())
    .validateOrderId(orderDTO.getORDER_ID())
    .validateChildTxnsPresent()              // ← Hybrid-specific assertion
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .assertAll();
```

### TxnStatus — validates child transactions
```java
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(orderDTO.getORDER_ID())
    .validateTxnAmount(orderDTO.getTXN_AMOUNT())
    .validateStatus("TXN_SUCCESS")
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validateMid(orderDTO.getMID())
    .validatePaymentMode("HYBRID")
    .validateTxnDate(new Date())
    .validateChildTxnPresent(TxnStatus.ChildTxnType.WALLET)  // wallet child
    .validateChildTxnPresent(TxnStatus.ChildTxnType.CC)      // card child (or DC)
    .AssertAll();
```

---

## 7. UPI (Static QR / PSP Processor path)

**Source:** `scripts/api/UPI/UpiPspProcessorTests.java`

> UPI uses a completely different API path — NOT InitTxn/ProcessTxnV1.
> Static QR path: `StaticQrUpiPSPRequest` → `UpiPspProcessor` → `UPIIntentRequestDTO` callback

### Build Request
```java
String txnAmount = "100.00";
String orderId = CommonHelpers.generateOrderId();
Constants.MerchantType merchant = Constants.MerchantType.OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_DISABLED_MID;
String mid = merchant.getId();
String payerVpa = "9759417123vpa4ba@ptys";
String payeeVpa = "paytmTest@ptys";

StaticQrUpiPSPRequest.Builder builder = new StaticQrUpiPSPRequest.Builder(
        mid, orderId, txnAmount, payerVpa, payeeVpa, "", "");
StaticQrUpiPSPRequest request = new StaticQrUpiPSPRequest(builder, "", orderId);
```

### Execute PSP
```java
Response response = new UpiPspProcessor(request).execute();
StaticQrUpiPSPResponse pspResponse = response.then()
    .statusCode(200)
    .body("body.resultCode", Matchers.equalToIgnoringCase("SUCCESS"))
    .body("body.resultCodeId", Matchers.equalToIgnoringCase("001"))
    .body("body.txnAmount", Matchers.equalTo(txnAmount))
    .body("body.mid", Matchers.equalTo(mid))
    .extract().as(StaticQrUpiPSPResponse.class);
```

### Simulate UPI Callback (SUCCESS)
```java
UPIIntentRequestDTO callbackDTO = new UPIIntentRequestDTO();
callbackDTO
    .setAmount(txnAmount)
    .setInstaUrl(LocalConfig.PGP_HOST)
    .setOrderId(orderId)
    .setExternalSerialNo(pspResponse.getBody().getExternalSerialNo())
    .setTxnStatus(Constants.Intent_Callback.SUCCESS.getStatus())
    .setResponseCode(Constants.Intent_Callback.SUCCESS.getRespCode())
    .setResponseMessage(Constants.Intent_Callback.SUCCESS.getRespmsg())
    .setMid(mid);
PGPHelpers.generateUpiIntentPayRequest(callbackDTO)
    .then().statusCode(200)
    .body("body.resultCode", Matchers.equalToIgnoringCase("SUCCESS"));
```

### TxnStatus
```java
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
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

### UPI CC Risk Blacklist variant
```java
// For UPI_CREDIT_CARD instrument type — add 6th param:
StaticQrUpiPSPRequest.Builder builder = new StaticQrUpiPSPRequest.Builder(
        mid, orderId, txnAmount, payerVpa, payeeVpa, "UPI_CREDIT_CARD", "");
StaticQrUpiPSPRequest request = new StaticQrUpiPSPRequest(builder, "UPI_CREDIT_CARD", orderId);
// If BLACKLIST ENABLED → expect FAIL:
response.then().body("body.resultCode", Matchers.equalToIgnoringCase("FAIL"))
               .body("body.resultCodeId", Matchers.equalToIgnoringCase("009"));
```

---

## 7b. UPI INTENT (Deeplink / CreateUpiLink Flow)

**Source:** `scripts/Native/UpiIntent.java`, `scripts/UPI/OnlineUpi/ReqauthFlowUPIIntentTest.java`

> UPI Intent = deeplink-based UPI payment. 3 sub-flows: PaytmMoney (CreateUpiLink), Deeplink (ProcessTxnV1), COP (StaticQrUpiPSP direct).
> CRITICAL: `InitTxnDTO.Builder(null, merchant)` — ssoToken is **null** for Intent (no user login needed).
> CRITICAL: Uses `PGPHelpers.getTxnStatus()` — NOT `new TxnStatus()`.

### Merchants
```java
Constants.MerchantType.UPI_INTENT      // PaytmMoney flow + COP StaticQR
Constants.MerchantType.UPI_INTENTONLY  // deeplink-only, nonMatchingWebsite allowed
Constants.MerchantType.REQAUTH_FLOW_UPI_CONFEE_MID  // ReqAuth + convenience fee
```

---

### Sub-flow A — PaytmMoney (CreateUpiLink path)

```java
// ssoToken = null — UPI Intent doesn't need user login
Constants.MerchantType merchant = Constants.MerchantType.UPI_INTENT;
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// FPO — assert UPI enabled
FetchPaymentOptResponseDTO fetchPaymentOptResponse =
        NativeHelpers.fetchPaymentOptionResponse(txnToken, merchant.getId(), initTxnDTO.orderFromBody());
Assertions.assertThat(NativeHelpers.isFetchPaymentOptionStatusMatched(
        fetchPaymentOptResponse, PayMethodType.UPI.toString(), false)).isTrue();

// CreateUpiLink — generates intent link
CreateUpiLinkRequest req = new CreateUpiLinkRequest(
        merchant.getId(), merchant.getKey(), txnToken,
        "", "", initTxnDTO.getBody().getOrderId());
CreateUpiLinkResponse createUpiLinkResponse = new CreateUpiLinkApi(req)
        .execute().as(CreateUpiLinkResponse.class);
Assertions.assertThat(createUpiLinkResponse.getBody().getResultCodeId())
        .isEqualToIgnoringCase("001");
Assertions.assertThat(createUpiLinkResponse.getBody().getResultCode())
        .isEqualToIgnoringCase("SUCCESS");

// Simulate bank callback — SUCCESS
PGPHelpers.generateUpiIntentPayRequest(
        createUpiLinkResponse,
        initTxnDTO.txnAmountFromBody(),
        merchant.getId(),
        Constants.Intent_Callback.SUCCESS);

// TxnStatus — use PGPHelpers.getTxnStatus (NOT new TxnStatus())
PGPHelpers.getTxnStatus(merchant.getId(), initTxnDTO.orderFromBody())
        .validateStatus("TXN_SUCCESS")
        .validateGatewayName("PPBL")
        .validatePaymentMode("UPI")
        .AssertAll();
```

---

### Sub-flow B — Deeplink (ProcessTxnV1 path)

```java
Constants.MerchantType merchant = Constants.MerchantType.UPI_INTENTONLY;
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
        .setRequestType("NATIVE")     // CRITICAL for deeplink flow
        .setTxnValue("2.0")
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// ProcessTxnV1 — 3-arg Builder (mid, txnToken, orderId) — unique to UPI Intent
ProcessTxnV1Request req = new ProcessTxnV1Request
        .Builder(merchant.getId(), txnToken, initTxnDTO.orderFromBody())
        .setPaymentMode("UPI_INTENT")   // NOT "UPI"
        .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(req);

// Extract ESN from deeplink
String deepLink = ptcResponse.getBody().getDeepLinkInfo().getDeepLink();
Map<String, String> map = PGPHelpers.parseUpiIntentDeepLink(deepLink);
String esn = map.get("tr");           // "tr" param = ExternalSerialNo

// Simulate bank callback with ESN from deeplink
UPIIntentRequestDTO callbackDTO = new UPIIntentRequestDTO();
callbackDTO.setAmount("2.0")
           .setInstaUrl(LocalConfig.PGP_HOST)
           .setOrderId(initTxnDTO.orderFromBody())
           .setExternalSerialNo(esn)   // ESN from deeplink "tr" param
           .setTxnStatus(Constants.Intent_Callback.SUCCESS.getStatus())
           .setResponseCode(Constants.Intent_Callback.SUCCESS.getRespCode())
           .setResponseMessage(Constants.Intent_Callback.SUCCESS.getRespmsg())
           .setMid(merchant.getId());
PGPHelpers.generateUpiIntentPayRequest(callbackDTO)
        .jsonPath().getString("body.resultCode").equalsIgnoreCase("SUCCESS");

// TxnStatus — PGPHelpers variant
PGPHelpers.getTxnStatus(merchant.getId(), initTxnDTO.orderFromBody())
        .validateStatus("TXN_SUCCESS")
        .validatePaymentMode("UPI")
        .validateGatewayName("PPBL")
        .AssertAll();
```

---

### Sub-flow C — COP StaticQR (no InitTxn)

```java
// 2-arg StaticQrUpiPSPRequest — no orderId pre-generated
StaticQrUpiPSPRequest staticReq = new StaticQrUpiPSPRequest.Builder(merchant.getId(), "2.0").build();
StaticQrUpiPSP staticQrUpiPSP = new StaticQrUpiPSP(staticReq);
Response response = staticQrUpiPSP.execute();
StaticQrUpiPSPResponse pspResponse = response.as(StaticQrUpiPSPResponse.class);
Assertions.assertThat(pspResponse.getBody().getResultCode()).isEqualToIgnoringCase("SUCCESS");

// orderId comes from PSP response (not pre-generated)
UPIIntentRequestDTO callbackDTO = new UPIIntentRequestDTO();
callbackDTO.setAmount("2.0")
           .setInstaUrl(LocalConfig.PGP_HOST)
           .setOrderId(pspResponse.getBody().getOrderId())     // from PSP response
           .setExternalSerialNo(pspResponse.getBody().getExternalSerialNo())
           .setTxnStatus(Constants.Intent_Callback.SUCCESS.getStatus())
           .setResponseCode(Constants.Intent_Callback.SUCCESS.getRespCode())
           .setResponseMessage(Constants.Intent_Callback.SUCCESS.getRespmsg())
           .setMid(merchant.getId());
PGPHelpers.generateUpiIntentPayRequest(callbackDTO);

PGPHelpers.getTxnStatus(merchant.getId(), pspResponse.getBody().getOrderId())
        .validateStatus("TXN_SUCCESS").validatePaymentMode("UPI")
        .validateGatewayName("PPBL").AssertAll();
```

---

### Failure Flow (Intent_Callback.FAIL)

```java
// Same as success but FAIL callback → order stays open → need CloseOrder
callbackDTO.setTxnStatus(Constants.Intent_Callback.FAIL.getStatus())
           .setResponseCode(Constants.Intent_Callback.FAIL.getRespCode())
           .setResponseMessage(Constants.Intent_Callback.FAIL.getRespmsg());
Response response = PGPHelpers.generateUpiIntentPayRequest(callbackDTO);
Assertions.assertThat(response.jsonPath().getString("body.resultCode")).isEqualToIgnoringCase("FAIL");
Assertions.assertThat(response.jsonPath().getString("body.resultCodeId")).isEqualToIgnoringCase("009");

// CRITICAL: After FAIL callback, order stays PENDING — must CloseOrder manually
CloseOrderDTO closeOrderDTO = new CloseOrderDTO();
closeOrderDTO.setHead(new com.paytm.dto.CloseOrder.Head().setChannelId("WAP").setVersion("v1").setSigature(""))
             .setBody(new com.paytm.dto.CloseOrder.Body().setIsForceClose(true)
                     .setOrderId(orderId).setMid(merchant.getId()));
new CloseOrderAPI(closeOrderDTO).execute();

PGPHelpers.getTxnStatus(merchant.getId(), orderId)
        .validateStatus("TXN_FAILURE").validateRespCode("227").AssertAll();
```

---

### UPI Intent Critical Traps

| Trap | Wrong ❌ | Correct ✅ |
|------|---------|-----------|
| ssoToken in InitTxn | `user.ssoToken()` | `null` (no user login for Intent) |
| TxnStatus class | `new TxnStatus(mid, orderId)` | `PGPHelpers.getTxnStatus(mid, orderId)` |
| ProcessTxnV1 Builder args | 4-arg like NB | **3-arg**: `(mid, txnToken, orderId)` |
| setPaymentMode | `"UPI"` | `"UPI_INTENT"` |
| ESN source (deeplink) | from initTxn | `PGPHelpers.parseUpiIntentDeepLink(deepLink).get("tr")` |
| ESN source (COP) | hardcoded | `pspResponse.getBody().getExternalSerialNo()` |
| After FAIL callback | check TxnStatus directly | MUST call `CloseOrderAPI` first |
| setRequestType | skip | `setRequestType("NATIVE")` for deeplink flow |
| generateUpiIntentPayRequest overload | wrong signature | 4-arg: `(linkResponse, amount, mid, callback)` OR 1-arg: `(dto)` |

### Imports for UPI Intent
```java
import com.paytm.api.CreateUpiLinkApi;
import com.paytm.api.CloseOrderAPI;
import com.paytm.api.StaticQrUpiPSP;
import com.paytm.dto.createUPILink.CreateUpiLinkRequest;
import com.paytm.dto.createUPILink.CreateUpiLinkResponse;
import com.paytm.dto.UPIIntentRequestDTO;
import com.paytm.apphelpers.PGPHelpers;
import java.util.Map;
```

---

## 8. EMI (Equated Monthly Installment — Unified Subvention Flow)

**Source:** `scripts/api/PromoAndEmiSubvention/TestUnifiedFlows.java`, `CustomCheckoutE2ETxn.java`, `EMISubventionTxnTokenFlow.java`

> EMI has **two execution paths** — choose based on ticket context.

---

### Path A — ProcessTxnV1 (API-only, no browser)

#### Merchant + User setup
```java
Constants.MerchantType merchant = Constants.MerchantType.EMI_DISCOVERY; // or EMI, EMI_NEW_FLOW
User user = userManager.getForRead(Label.BASIC);                        // or Label.PPBL
String ssoToken = user.ssoToken();
String custId   = user.custId();
```

#### Step 1 — OfferApply (get unifiedOffersToken)
```java
// JSON template string (item-based OR amount-based) — set via setContext()
OfferApply offerApply = (OfferApply) new OfferApply(emi_body_item_based)
        .setContext("head.token", ssoToken)
        .setContext("body.mid", merchant.getId())
        .setContext("body.custId", custId)
        .setContext("body.paymentDetails.orderAmount", 2000.25)
        .setContext("body.paymentDetails.paymentOptions[0].cardNo", paymentDTO.HDFC_CREDIT_CARD_NUMBER);

JsonPath jsonpath      = offerApply.execute().jsonPath();
String unifiedOffersToken = jsonpath.getString("body.unifiedOffersToken");
String originalAmount     = jsonpath.getString("body.paymentDetails[0].tenureDetails[0].originalAmount");
String payableAmount      = jsonpath.getString("body.paymentDetails[0].tenureDetails[0].payableAmount");
TxnAmount txnAmount       = new TxnAmount(payableAmount);  // CRITICAL: wrap in TxnAmount
```

#### Step 2 — InitTxn (3-arg builder — passes unifiedOffersToken)
```java
// CRITICAL: 3rd arg = unifiedOffersToken (NOT present in regular CC/DC/NB)
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(ssoToken, merchant, unifiedOffersToken)
        .setTxnValue(originalAmount)
        .setPayableAmount(txnAmount)    // CRITICAL: set both txnValue AND payableAmount
        .setCustId(custId)
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
String orderId  = initTxnDTO.orderFromBody().toString();
```

#### Step 3 — ProcessTxnV1 (5-arg builder — EMI-specific)
```java
// CRITICAL: Builder takes 5 args for EMI: (mid, tokenType, txnToken, orderId, txnAmountValue)
//           NB uses 4-arg Builder — EMI adds txnAmountValue as 5th param
private static final String CHANNEL_CODE = "HDFC";           // issuing bank code
private static final String EMI_TYPE     = "CREDIT_CARD";    // or "DEBIT_CARD"
private static final String PLAN_ID      = "HDFC|3";         // format: "BANK|months"

ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        merchant.getId(), "TXN_TOKEN", txnToken, orderId, txnAmount.getValue())
    .setPaymentMode("EMI")
    .setCardInfo("|" + paymentDTO.HDFC_CREDIT_CARD_NUMBER + "|111|122025")
    .setAuthMode("otp")
    .setChannelCode(CHANNEL_CODE)   // issuing bank: "HDFC"
    .setEmiType(EMI_TYPE)           // "CREDIT_CARD" or "DEBIT_CARD"
    .setPlanId(PLAN_ID)             // "HDFC|3" format: BANK|months
    .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(req);
```

#### Step 4 — Complete payment (browser form submit)
```java
CommonHelpers.webFormContextNotify(orderId);
NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.assertAll();
```

#### Step 5 — TxnStatus assertions
```java
TxnStatus txnStatus = new TxnStatus(merchant.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .validateOrderid(orderId)
    .validateStatus("TXN_SUCCESS")
    .validateTxnType("SALE")
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validatePaymentMode("CREDIT_CARD")  // NOT "EMI" — validatePaymentMode uses card type
    .validateChildTxnsPresent()          // CRITICAL: EMI always has child txns
    .validateMid(merchant.getId())
    .AssertAll();                        // uppercase A
```

---

### Path B — createNativeOrder (CheckoutJS / NativePlus path)

```java
// OfferApply same as Path A → get unifiedOffersToken, originalAmount, payableAmount
TxnAmount txnAmount = new TxnAmount(payableAmount);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(ssoToken, merchant, unifiedOffersToken)
        .setTxnValue(originalAmount).setPayableAmount(txnAmount).setCustId(custId).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// OrderFactory — use PayMethodType.CREDIT_CARD (not EMI)
OrderDTO orderDTO = new OrderFactory.Native(merchant, initTxnDTO.orderFromBody(), txnToken, PayMethodType.CREDIT_CARD)
        .build();
CheckoutPage checkoutPage = new CheckoutPage();
checkoutPage.createNativeOrder(orderDTO, isNativePlus);  // isNativePlus = true for NativePlus

ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();

// TxnStatus — same as Path A
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validatePaymentMode("CREDIT_CARD").validateChildTxnsPresent().AssertAll();
```

---

### EMI Critical Traps

| Trap | Wrong ❌ | Correct ✅ |
|------|---------|-----------|
| ProcessTxnV1Request.Builder args | 4 args like NB | **5 args**: `(mid, "TXN_TOKEN", txnToken, orderId, txnAmount.getValue())` |
| InitTxnDTO.Builder args | 2 args `(ssoToken, mid)` | **3 args**: `(ssoToken, mid, unifiedOffersToken)` |
| validatePaymentMode | `"EMI"` | `"CREDIT_CARD"` (or `"DEBIT_CARD"` for DC EMI) |
| Missing child txn check | skip validateChildTxnsPresent | **MUST call** `validateChildTxnsPresent()` |
| PLAN_ID format | `"3"` or `"HDFC-3"` | `"HDFC|3"` (pipe separator: `BANK\|months`) |
| payableAmount unwrapped | `initTxnDTO.setPayableAmount("2000")` | `new TxnAmount(payableAmount)` then `.setPayableAmount(txnAmount)` |
| TxnStatus uppercase A | `.assertAll()` | `.AssertAll()` (capital A — same as all other modes) |

### Merchant Constants
```java
Constants.MerchantType.EMI              // basic EMI merchant
Constants.MerchantType.EMI_DISCOVERY    // EMI with offer discovery
Constants.MerchantType.EMI_NEW_FLOW     // new unified flow merchant
```

### User Labels for EMI
```java
Label.BASIC   // standard user (most EMI tests)
Label.PPBL    // PPBL wallet user (when PPBL card needed)
```

---

## 9. Summary Comparison Table (NB/CC/DC/Wallet/PostPaid/Hybrid/UPI)

| Aspect | NB | CC | DC | WALLET | POSTPAID | HYBRID | UPI |
|--------|----|----|-----|--------|----------|--------|-----|
| User type | getForRead | getForRead | getForRead | **getForWrite** | getForRead | **getForWrite** | getForRead |
| User Label | UPIPG2FF4JCONFIGUSER | UPIPG2FF4JCONFIGUSER | UPIPG2FF4JCONFIGUSER | UPIPG2FF4JCONFIGUSER | UPIPG2FF4JCONFIGUSER | **PG2WALLETUSER** | - |
| Merchant | UPIPUSHPG2 | **PG2_CC_DC** | **PG2_CC_DC** | UPIPUSHPG2 | UPIPUSHPG2 | **PURE_HYBRID** | OFFLINE_SMALL_... |
| FPO string | NET_BANKING | CREDIT_CARD | DEBIT_CARD | **BALANCE** | **PAYTM_DIGITAL_CREDIT** | - | - |
| custId | **"PTM"+orderId** | (N/A—NativeOrder) | (N/A—NativeOrder) | **""** | **""** | - | - |
| Execute via | NativeHelpers | **checkoutPage.createNativeOrder** | **checkoutPage.createNativeOrder** | NativeHelpers | NativeHelpers | **CashierPage.payBy** | UpiPspProcessor |
| setChannelCode | Bank.ICICI | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| setMpin | "1234" | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| setAuthMode | USRPWD | otp (in cardInfo) | otp (in cardInfo) | USRPWD | **3D** | - | - |
| setChannelId | ❌ | WAP | WAP | ❌ | **WEB** | - | - |
| Sync/Async | **Async** | Sync | Sync | Sync | Sync | Sync | Async |
| webFormContextNotify | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| ResponsePage mode | "NB" | "CC" | "DC" | ❌(no RP) | ❌(no RP) | "HYBRID" | ❌ |
| TxnStatus mode | "NB" | "CC" | "DC" | **"PPI"** | **"Paytm Postpaid"** | "HYBRID" | "UPI" |
| Gateway | Gateway.ICICI | - | Gateway.HDFC | **Gateway.WALLET** | **Gateway.PAYTMCC** | - | **Gateway.PPBL** |
| ESN check | ❌ | ❌ | ❌ | verifyEsnLength(initTxnDTO,19) | **CommonHelpers.verifyEsnLength(orderId,19)** | ❌ | ❌ |
| Pending trigger | "99.51" | **"99.84"** | "99.84" | high amount | - | - | - |
| Child txn assert | ❌ | ❌ | ❌ | ❌ | ❌ | **validateChildTxnPresent(WALLET+CC)** | ❌ |

---

## 10. Imports Quick Reference

```java
// Always needed
import com.paytm.api.TxnStatus;
import com.paytm.api.nativeAPI.InitTxn;
import com.paytm.appconstants.Constants;
import com.paytm.apphelpers.CommonHelpers;
import com.paytm.apphelpers.NativeHelpers;
import com.paytm.base.test.PGPBaseTest;
import com.paytm.base.test.User;
import com.paytm.dto.NativeDTO.InitTxn.InitTxnDTO;
import com.paytm.dto.NativeDTO.InitTxn.response.InitTxnResponseDTO;
import com.paytm.pages.ResponsePage;

// NB only
import com.paytm.api.CloseOrderAPI;
import com.paytm.api.CloseOrderV2Api;
import com.paytm.dto.CloseOrder.CloseOrderDTO;
import com.paytm.dto.processTransactionV1.ProcessTxnV1Request;
import com.paytm.dto.processTransactionV1.response.ProcessTxnV1Response;

// CC / DC only
import com.paytm.dto.OrderDTO;
import com.paytm.dto.OrderFactory;
import com.paytm.dto.PaymentDTO;
import com.paytm.utils.merchant.util.PayMethodType;
import com.paytm.pages.CheckoutPage;

// Wallet only
import com.paytm.apphelpers.WalletHelpers;

// Hybrid only
import com.paytm.dto.processTransactionV1.HybridPayModeDetail;
import com.paytm.pages.CashierPageFactory;
import com.paytm.pages.CashierPage;

// UPI only
import com.paytm.dto.upiIntent.staticQR.StaticQrUpiPSPRequest;
import com.paytm.dto.upiIntent.staticQR.Response.StaticQrUpiPSPResponse;
import com.paytm.dto.UPIIntentRequestDTO;
import com.paytm.apphelpers.PGPHelpers;
import org.hamcrest.Matchers;
```

---

## 11. ResponseCode & TXNSTATUS Constants

```java
// Success
Constants.ResponseCode.TXN_SUCCESS.getRespCode()   // "01"
Constants.ResponseCode.TXN_SUCCESS.getRespMsg()    // "Txn Success"
Constants.TXNSTATUS.TXN_SUCCESS.toString()         // "TXN_SUCCESS"

// Pending
Constants.ResponseCode.TXN_STATUS_PENDING.getRespCode()         // ResponsePage pending
Constants.ResponseCode.TXN_STATUS_PENDING.getRespMsg()
Constants.ResponseCode.MERCHANT_STATUS_TXN_PENDING.getRespCode()  // TxnStatus pending
Constants.ResponseCode.MERCHANT_STATUS_TXN_PENDING.getRespMsg()
Constants.TXNSTATUS.PENDING.toString()             // "PENDING"

// Failure
Constants.ResponseCode.TXN_FAILURE.getRespCode()
Constants.ResponseCode.TXN_FAILURE.getRespMsg()
Constants.ResponseCode.PAYMENT_FAILED.getRespCode()  // after CloseOrder
Constants.TXNSTATUS.TXN_FAILURE.toString()         // "TXN_FAILURE"

// Wallet
Constants.ResponseCode.WALLET_INSUFFICIENT_BALANCE.getRespCode()
Constants.ResponseCode.WALLET_INSUFFICIENT_BALANCE.getRespMsg()
```
