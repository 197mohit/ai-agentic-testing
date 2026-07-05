# MCC (Multi Currency Conversion) — QA Cookbook

MCC lets merchants accept payment in foreign currency. Gateway routes via FxEngine (PYFX provider).
Primary distinguisher: `InitTxnDTO.Builder.setCurrency("USD")`.

Sub-variant: **MCC_ADD_COLLECT** — MCC + Add-and-Pay UPI wallet flow.

---

## Merchant Types

| Merchant Constant       | Use Case                                  |
|-------------------------|-------------------------------------------|
| `MCC_MID`               | Standard MCC credit card flow             |
| `ADDNPAY_MCC_ADDMONEY`  | MCC + Add-and-Pay (UPI collect) flow      |

---

## MCC Standard Flow (Native API)

```java
// Step 1 — InitTxn with foreign currency
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.MCC_MID)
        .setCurrency("USD")          // CRITICAL — this is what enables MCC
        .setTxnValue("100")
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
String orderId = initTxnDTO.getBody().getOrderId();

// Step 2 — FPO validation (mccPaymentInfo must be present)
JsonPath fpoJson = PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
Assertions.assertThat(fpoJson.getString("body.mccPaymentInfo.foreignCurrencyName")).isNotNull();
Assertions.assertThat(fpoJson.getString("body.mccPaymentInfo.foreignCurrencyCode")).isEqualTo("USD");
Assertions.assertThat(fpoJson.getString("body.mccPaymentInfo.foreignCurrencySymbol")).isNotNull();
Assertions.assertThat(fpoJson.getString("body.orderAmount")).isNotNull();

// Step 3 — ProcessTxnV1 with MCC international card
ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request
        .Builder(Constants.MerchantType.MCC_MID.getId(), txnToken, orderId)
        .setPaymentMode("CREDIT_CARD")
        .setCardNum(PaymentDTO.INTERNATIONAL_ICMC_CREDIT_CARD)  // or MCC_INTERNATIONAL_CREDIT_CARD
        .setAuthMode("otp")
        .build();
ProcessTxnV1Response response = NativeHelpers.executeProcessTxnV1(processTxnV1Request);

// Step 4 — TxnStatus
TxnStatus txnStatus = new TxnStatus(Constants.MerchantType.MCC_MID.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").AssertAll();
```

---

## MCC Log Validation

### ACQUIRING_CREATE_ORDER log (FxEngine called)
```java
String createOrderLogs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "ACQUIRING_CREATE_ORDER");
Assertions.assertThat(createOrderLogs).contains("mccInfo");
Assertions.assertThat(createOrderLogs).contains("mccSupported=true");
Assertions.assertThat(createOrderLogs).contains("foreignCurrencyCode=USD");
Assertions.assertThat(createOrderLogs).contains("fxProviderType=PYFX");
```

### FxEngine logs (from theia_facade)
```java
// FxEngine rate request:
Assertions.assertThat(logs).contains("FxEngineRatesRequest payload:");
// FxEngine rate response:
Assertions.assertThat(logs).contains("FxEngineRate API response");
Assertions.assertThat(logs).contains("code=FX0000, message=Success");
```

### ACQUIRING_PAY_ORDER log
```java
String payOrderLogs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "ACQUIRING_PAY_ORDER");
Assertions.assertThat(payOrderLogs).contains("mccServiceInstId=ICMCC1IN");
Assertions.assertThat(payOrderLogs).contains("internationalCardPayment=TRUE");
Assertions.assertThat(payOrderLogs).contains("mcc=TRUE");
```

---

## MCC UI Flow (CheckoutJS)

```java
// Currency selector and info button:
cashierPage.USDCurrency();                  // select USD on cashier page
cashierPage.iButton_ConvFeeAmount();        // click info button for conversion fee
cashierPage.chargeFeeAmtAtPG();             // get displayed fee amount
```

---

## MCC Currency Restriction Test

```java
// Test: SGD rejected when merchant pref MCC_CURRENCY_SUPPORTED=USD,GDP,EUR
// Expected: SGD currency not shown / transaction fails with unsupported currency
// Merchant pref check before test: MCC_CURRENCY_SUPPORTED value must not include SGD
```

---

## MCC + Add-and-Pay (MCC_ADD_COLLECT Flow)

```java
// Merchant: ADDNPAY_MCC_ADDMONEY
// User: ZEROWALLET label
// Wallet type must be set explicitly:
String walletState = "PAYTM_PRIME_WALLET";   // FULLKYC = "PAYTM_PRIME_WALLET"
WalletHelpers.setWalletType(CustId, walletState);

// For MINKYC:
String walletState = "PAYTM_BASIC_PLUS";
WalletHelpers.setWalletType(CustId, walletState);

OrderDTO orderDTO = new OrderFactory.AddnPay(Constants.MerchantType.ADDNPAY_MCC_ADDMONEY, theme, user).build();
WalletHelpers.modifyBalance(user, Double.valueOf(orderDTO.getTXN_AMOUNT()) - 1.00);
new CheckoutPage().createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.payBy(Constants.PayMode.SAVED_UPI);   // pay via UPI collect
```

### MCC_ADD_COLLECT Log Validation (FULLKYC)
```java
// Wallet limit check log:
String walletLimitLogs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "wallet-web/walletLimits");
Assertions.assertThat(walletLimitLogs).contains("\"isWalletCategoryRequired\":true");

// ACQUIRING_PAY_ORDER — walletRbiType in Base64 passThroughExtendInfo:
String logs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "ACQUIRING_PAY_ORDER");
String passThroughExtendInfo = logs.substring(
        logs.indexOf("passThroughExtendInfo") + 24,
        logs.indexOf("\",\"virtualPaymentAddr\""));
String decrypted = PGPHelpers.Base64Decode(passThroughExtendInfo);
Assertions.assertThat(decrypted).contains("\"walletRbiType\":\"FULL KYC\"");

// Instaproxy — payee-code in collect-merchant-request:
String instaUPILogs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.instaproxy, orderId,
        "PPBL_UPI/upi/collect-merchant-request");
Assertions.assertThat(instaUPILogs).contains("payee-code=" + FULLKYC_PC);  // "4814"
// For MINKYC:
Assertions.assertThat(instaUPILogs).contains("payee-code=" + MINKYC_PC);   // "7013"
```

### MCC_ADD_COLLECT PC Codes
| KYC Type  | Payee Code (`payee-code`) | Wallet State          |
|-----------|---------------------------|-----------------------|
| FULL KYC  | `4814`                    | `PAYTM_PRIME_WALLET`  |
| MIN KYC   | `7013`                    | `PAYTM_BASIC_PLUS`    |

### MCC_ADD_COLLECT Response Validation
```java
responsePage.validatePaymentMode("PPI")
        .validateGatewayName("WALLET")
        .validateBankName("WALLET")
        .validateRespCode("01")
        .validateRespMsg("Txn Success")
        .validateStatus("TXN_SUCCESS");
txnStatus.validateGatewayName("WALLET").validatePaymentMode("PPI");
WalletHelpers.validateBalance(user, 0.00);
```

---

## Card Constants

| Constant                                      | Use Case                            |
|-----------------------------------------------|-------------------------------------|
| `PaymentDTO.INTERNATIONAL_ICMC_CREDIT_CARD`   | Standard MCC international card     |
| `PaymentDTO.MCC_INTERNATIONAL_CREDIT_CARD`    | Alt MCC international card          |

---

## DCC vs MCC — Key Differences

| Aspect              | DCC                              | MCC                              |
|---------------------|----------------------------------|----------------------------------|
| Who converts        | Payment gateway (IICP)           | Merchant at order creation       |
| InitTxn trigger     | International card at checkout   | `setCurrency("USD")`             |
| Merchant constant   | `DCC_PG2_MDR`, `DCC_PG2_PCF`    | `MCC_MID`                        |
| Page objects        | DCC page + DCC bank page         | Standard cashier page            |
| Gateway             | IICP                             | Normal (WALLET for AddNPay)      |
| Log location        | pgproxy-notification.log (grep)  | theia_facade pod logs            |
| FX provider         | N/A                              | PYFX (`ICMCC1IN`)                |

---

## Common Mistakes — DO NOT DO

- Using DCC_PG2_* merchant for MCC tests → DCC flow, not MCC
- Forgetting `setCurrency("USD")` in InitTxnDTO → MCC not triggered
- Using domestic card for MCC → internationalCardPayment=FALSE → mcc=FALSE in logs
- MCC_ADD_COLLECT: wrong wallet state → walletRbiType wrong → payee-code mismatch
- Not calling `WalletHelpers.setWalletType()` before `modifyBalance` → wallet category not set
- Confusing FxEngine log check format: look for `code=FX0000` not `resultCode=FX0000`
