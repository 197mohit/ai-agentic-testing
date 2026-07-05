# DCC (Dynamic Currency Conversion) — QA Cookbook

DCC lets international cardholders pay in their home currency at checkout.
Gateway: **IICP** (AliPay+ acquirer). Only credit/prepaid international cards trigger DCC flow.

---

## Merchant Types

| Merchant Constant      | Use Case                              |
|------------------------|---------------------------------------|
| `DCC_PG2_MDR`          | Standard MDR merchant (no PCF)        |
| `DCC_PG2_PCF`          | MDR + Payer Convenience Fee merchant  |
| `DCC_PG2_USD`          | USD-default currency merchant         |

---

## DCC Native API Flow (Primary Pattern)

```java
// Step 1 — InitTxn
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.DCC_PG2_MDR)
        .setTxnValue("100")
        .build();
InitTxnResponseDTO initTxnResponseDTO = InitTxn.executeInitTxn(initTxnDTO);
String orderId = initTxnDTO.getBody().getOrderId();

// Step 2 — ProcessTxnV1 with international card
ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request
        .Builder(Constants.MerchantType.DCC_PG2_MDR.getId(),
                 initTxnResponseDTO.getBody().getTxnToken(), orderId)
        .setPaymentMode("CREDIT_CARD")
        .setCardNum(PaymentDTO.INTERNATIONAL_ICICI_CREDIT_CARD)
        .setAuthMode("otp")
        .build();
ProcessTxnV1Response response = NativeHelpers.executeProcessTxnV1(processTxnV1Request);

// Step 3 — Launch DCC browser page
NativeHelpers.submitJsonFormInBrowser(response.toString());

// Step 4 — Select currency on DCC page and validate convenience fee
dccPage.selectCurrencyAndValidateConvenienceFee("USD");  // or "INR" for no-DCC path

// Step 5 — Simulate bank success
dccBankPage.clickSuccessButton();

// Step 6 — Validate TxnStatus
TxnStatus txnStatus = new TxnStatus(Constants.MerchantType.DCC_PG2_MDR.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateTxnId(Constants.ValidationType.NON_EMPTY)
        .validateStatus("TXN_SUCCESS")
        .validateGatewayName("IICP")
        .AssertAll();

// Step 7 — Verify pgproxy logs
verifyPgProxyLogs(orderId, "alipayplus.acquiring.order.paymentNotify");
```

---

## DCC INR Path (Customer Declines Foreign Currency)

```java
// Same as above, but select INR instead of USD:
dccPage.selectCurrencyAndValidateConvenienceFee("INR");
dccBankPage.clickSuccessButton();
// TxnStatus still validateGatewayName("IICP") — gateway is same
```

---

## DCC Failure / Close Order Pattern

```java
NativeHelpers.submitJsonFormInBrowser(response.toString());
dccPage.selectCurrencyAndValidateConvenienceFee("USD");
Thread.sleep(5000);  // wait for DCC session to establish

CloseOrderDTO closeOrderDTO = new CloseOrderDTO();
Body body = new Body();
body.setMid(Constants.MerchantType.DCC_PG2_MDR.getId());
body.setOrderId(orderId);
body.setIsForceClose(true);
closeOrderDTO.setBody(body);
Head head = new Head();
head.setChannelId("WAP");
head.setVersion("v1");
head.setSigature("");
closeOrderDTO.setHead(head);
CloseOrderAPI closeOrderAPI = new CloseOrderAPI(closeOrderDTO);
Response closeResponse = closeOrderAPI.execute();
Assertions.assertThat(closeResponse.getBody().asString().contains("SUCCESS"));
verifyPgProxyLogs(orderId, "alipayplus.acquiring.order.closeNotify");
```

---

## DCC CheckoutJS Flow (Multi-window)

```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.DCC_PG2_MDR).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
MerchantConfig config = checkoutJsPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setToken(txnToken);
checkoutJsPage.createCheckoutJsOrder(config);
PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
cashierPage.payBy(Constants.PayMode.CC, paymentDTO);

// DCC page opens in new window — switch to it
String[] windows = DriverManager.getDriver().getWindowHandles().toArray(new String[0]);
DriverManager.getDriver().switchTo().window(windows[1]);
dccPage.selectCurrencyAndValidateConvenienceFee("USD");
dccBankPage.clickSuccessButton();
DriverManager.getDriver().switchTo().window(windows[0]);
```

---

## PgProxy Log Verification (CRITICAL)

DCC log verification uses **pgproxy-notification.log** via grep on server, NOT pod logs:

```java
private static void verifyPgProxyLogs(String orderId, String logSearch) throws InterruptedException {
    String grepcmd = "grep \"" + orderId + "\" /paytm/logs/pgproxy-notification.log | "
            + "grep \"" + logSearch + "\"";
    Awaitility.await().atMost(4, TimeUnit.MINUTES)
            .until(() -> LogsValidationHelper.getLogsOnServer(
                    ServerConfigProvider.SERVICE.PG_PROXY_NOTIFICATION, grepcmd).contains(logSearch));
    String logs = LogsValidationHelper.getLogsOnServer(
            ServerConfigProvider.SERVICE.PG_PROXY_NOTIFICATION, grepcmd);

    // Required log fields (all must be present in paymentNotify log):
    Assertions.assertThat(logs).contains("dccPaymentInfo");
    Assertions.assertThat(logs).contains("dccSupported");
    Assertions.assertThat(logs).contains("foreignCurrencyName");
    Assertions.assertThat(logs).contains("exchangeRateSourceName");
    Assertions.assertThat(logs).contains("expirationTimestamp");
    Assertions.assertThat(logs).contains("foreignCurrencySymbol");
    Assertions.assertThat(logs).contains("dccId");
    Assertions.assertThat(logs).contains("foreignMarkupAmount");
    Assertions.assertThat(logs).contains("dccOffered");
    Assertions.assertThat(logs).contains("foreignPayableAmount");
    Assertions.assertThat(logs).contains("isoForeignCurrencyCode");
    Assertions.assertThat(logs).contains("foreignCurrencyCode");
    Assertions.assertThat(logs).contains("foreignMarkupRatePercentage");
    Assertions.assertThat(logs).contains("foreignPaymentAmount");
    Assertions.assertThat(logs).contains("amountPerUnitForeignAmount");
}
```

---

## TxnStatus DCC Fields Validation

```java
String body = txnStatus.execute().asString();
// dccPaymentDetail block must be present:
Assertions.assertThat(body).contains("dccPaymentDetail");
Assertions.assertThat(body).contains("dccId");
Assertions.assertThat(body).contains("amountPerUnitForeignAmount");
Assertions.assertThat(body).contains("foreignCurrencyCode");
Assertions.assertThat(body).contains("foreignCurrencySymbol");
Assertions.assertThat(body).contains("foreignPayableAmount");
Assertions.assertThat(body).contains("foreignPaymentAmount");
Assertions.assertThat(body).contains("foreignMarkupAmount");
Assertions.assertThat(body).contains("foreignMarkupRatePercentage");
Assertions.assertThat(body).contains("expirationTimestamp");
Assertions.assertThat(body).contains("exchangeRateSourceName");
Assertions.assertThat(body).contains("isoForeignCurrencyCode");
Assertions.assertThat(body).contains("dccOffered");
Assertions.assertThat(body).contains("foreignCurrencyName");
```

---

## Card Constants

| Constant                                      | Use Case                         |
|-----------------------------------------------|----------------------------------|
| `PaymentDTO.INTERNATIONAL_ICICI_CREDIT_CARD`  | Success path (DCC offered)       |
| `PaymentDTO.CORPORATE_INTERNATIONAL_PREPAID_CARD` | Alt card (failure / INR path)|

---

## Common Mistakes — DO NOT DO

- Using domestic card → DCC page will NOT appear; flow will fail silently
- Forgetting `submitJsonFormInBrowser` before `dccPage` interactions → NPE
- Not switching browser window in CheckoutJS flow → dccPage actions on wrong window
- Using `MCC_MID` instead of `DCC_PG2_*` → completely different flow (MCC, not DCC)
- Log search string: use `"alipayplus.acquiring.order.paymentNotify"` for success, `"alipayplus.acquiring.order.closeNotify"` for close — don't mix them
