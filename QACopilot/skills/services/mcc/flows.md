# MCC (Multi Currency Conversion) — Test Flows

## Flow 1: MCC Standard — Credit Card, USD Currency

```java
// setCurrency("USD") in InitTxn is the primary MCC trigger
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.MCC_MID)
        .setCurrency("USD")
        .setTxnValue("100")
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
String orderId = initTxnDTO.getBody().getOrderId();

// FPO must have mccPaymentInfo:
JsonPath fpoJson = PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
Assertions.assertThat(fpoJson.getString("body.mccPaymentInfo.foreignCurrencyCode")).isEqualTo("USD");
Assertions.assertThat(fpoJson.getString("body.mccPaymentInfo.foreignCurrencyName")).isNotNull();
Assertions.assertThat(fpoJson.getString("body.mccPaymentInfo.foreignCurrencySymbol")).isNotNull();
Assertions.assertThat(fpoJson.getString("body.orderAmount")).isNotNull();

ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request
        .Builder(Constants.MerchantType.MCC_MID.getId(), txnToken, orderId)
        .setPaymentMode("CREDIT_CARD")
        .setCardNum(PaymentDTO.INTERNATIONAL_ICMC_CREDIT_CARD)
        .setAuthMode("otp")
        .build();
ProcessTxnV1Response response = NativeHelpers.executeProcessTxnV1(processTxnV1Request);

TxnStatus txnStatus = new TxnStatus(Constants.MerchantType.MCC_MID.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").AssertAll();
```

---

## Flow 2: MCC Log Validation

After Flow 1, verify all three log stages:

```java
// Stage A — ACQUIRING_CREATE_ORDER (mccInfo + fxProviderType)
String createLogs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "ACQUIRING_CREATE_ORDER");
Assertions.assertThat(createLogs).contains("mccInfo");
Assertions.assertThat(createLogs).contains("mccSupported=true");
Assertions.assertThat(createLogs).contains("foreignCurrencyCode=USD");
Assertions.assertThat(createLogs).contains("fxProviderType=PYFX");

// Stage B — FxEngine rate exchange logs (in theia_facade)
Assertions.assertThat(createLogs).contains("FxEngineRatesRequest payload:");
Assertions.assertThat(createLogs).contains("FxEngineRate API response");
Assertions.assertThat(createLogs).contains("code=FX0000, message=Success");

// Stage C — ACQUIRING_PAY_ORDER (mcc=TRUE, instId)
String payLogs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "ACQUIRING_PAY_ORDER");
Assertions.assertThat(payLogs).contains("mccServiceInstId=ICMCC1IN");
Assertions.assertThat(payLogs).contains("internationalCardPayment=TRUE");
Assertions.assertThat(payLogs).contains("mcc=TRUE");
```

---

## Flow 3: MCC UI — Currency Display and Info Button

```java
// CheckoutJS cashier page — currency selector and conversion fee info:
cashierPage.USDCurrency();               // switch to USD currency display
cashierPage.iButton_ConvFeeAmount();     // click 'i' button for conversion fee info
cashierPage.chargeFeeAmtAtPG();          // get displayed PG charge fee amount
```

---

## Flow 4: MCC Currency Restriction (Unsupported Currency)

```java
// Merchant pref: MCC_CURRENCY_SUPPORTED=USD,GDP,EUR
// Test: attempt SGD — expect rejection
// When setCurrency("SGD") is passed and SGD not in pref → mccSupported=false
// FPO body.mccPaymentInfo should be absent or mccSupported=false
```

---

## Flow 5: MCC + Add-and-Pay — FULLKYC Wallet

**Test class:** `MCC_ADD_COLLECT.addnPay_UPI_Collect_FULLKYC`

```java
User user = userManager.getForWrite(Label.ZEROWALLET);
String CustId = user.custId();
WalletHelpers.setWalletType(CustId, "PAYTM_PRIME_WALLET");  // FULLKYC type

OrderDTO orderDTO = new OrderFactory.AddnPay(
        Constants.MerchantType.ADDNPAY_MCC_ADDMONEY, theme, user).build();
WalletHelpers.modifyBalance(user, Double.valueOf(orderDTO.getTXN_AMOUNT()) - 1.00);
new CheckoutPage().createOrder(orderDTO);

CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.payBy(Constants.PayMode.SAVED_UPI);

ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("PPI")
        .validateGatewayName("WALLET")
        .validateBankName("WALLET")
        .validateRespCode("01")
        .validateRespMsg("Txn Success")
        .validateStatus("TXN_SUCCESS")
        .assertAll();

TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
        .validateGatewayName("WALLET")
        .validatePaymentMode("PPI")
        .AssertAll();
WalletHelpers.validateBalance(user, 0.00);

// Log: walletRbiType=FULL KYC in Base64-encoded passThroughExtendInfo
String logs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "ACQUIRING_PAY_ORDER");
String passThrough = logs.substring(
        logs.indexOf("passThroughExtendInfo") + 24,
        logs.indexOf("\",\"virtualPaymentAddr\""));
Assertions.assertThat(PGPHelpers.Base64Decode(passThrough))
        .contains("\"walletRbiType\":\"FULL KYC\"");

// Log: payee-code=4814 in instaproxy collect-merchant-request
String instaLogs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.instaproxy, orderId,
        "PPBL_UPI/upi/collect-merchant-request");
Assertions.assertThat(instaLogs).contains("payee-code=4814");
```

---

## Flow 6: MCC + Add-and-Pay — MINKYC Wallet

**Test class:** `MCC_ADD_COLLECT.addnPay_UPI_Collect_MINKYC`

```java
User user = userManager.getForRead(Label.ZEROWALLET);
WalletHelpers.setWalletType(CustId, "PAYTM_BASIC_PLUS");  // MINKYC type
// ... same AddnPay flow ...
// payee-code=7013 (MINKYC_PC)
Assertions.assertThat(instaLogs).contains("payee-code=7013");
```

---

## MCC + Add-and-Pay: ExtendInfo Decryption Chain

```java
// theia_facade ACQUIRING_PAY_ORDER log → extract passThroughExtendInfo (Base64)
String pt = logs.substring(logs.indexOf("passThroughExtendInfo") + 24,
                           logs.indexOf("\",\"virtualPaymentAddr\""));
String decrypted = PGPHelpers.Base64Decode(pt);
// decrypted → contains "walletRbiType":"FULL KYC"

// instaproxy log → extract extendInfo (Base64) → extract passThroughExtendInfo (Base64)
String extInfo = instaLogs.substring(instaLogs.indexOf("\"extendInfo\"") + 14,
                                     instaLogs.indexOf("\", \"settleType\""));
String decryptedInsta = PGPHelpers.Base64Decode(extInfo);
String ptInsta = decryptedInsta.substring(decryptedInsta.indexOf("\"passThroughExtendInfo\"") + 24,
                                          decryptedInsta.indexOf("\",\"directPassThroughInfo"));
String decryptedInstaFinal = PGPHelpers.Base64Decode(ptInsta);
// decryptedInstaFinal → contains "walletRbiType":"FULL KYC"
```

---

## Notes for QA

1. `setCurrency("USD")` in InitTxnDTO is the **only** MCC trigger — without it, FxEngine is not called.
2. FPO `body.mccPaymentInfo` block is populated by theia_facade before payment; verify before ProcessTxnV1.
3. MCC instId is always `ICMCC1IN` (ICICI MCC acquirer); log check: `mccServiceInstId=ICMCC1IN`.
4. MCC_ADD_COLLECT: wallet type must be set BEFORE `modifyBalance` — order matters.
5. PC code 4814 = FULLKYC, 7013 = MINKYC — these are passed as `payee-code` in UPI collect request.
6. For MCC + AddNPay: gateway = WALLET, paymentMode = PPI (not CREDIT_CARD).
7. FxEngine success code is `FX0000` — if FxEngine fails, MCC flow aborts.
