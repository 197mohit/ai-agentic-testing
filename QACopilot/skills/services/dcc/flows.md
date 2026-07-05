# DCC (Dynamic Currency Conversion) — Test Flows

## Flow 1: DCC Success — MDR Merchant, International Credit Card (USD)

**Test:** `DccPg2.successfulTransactionForMdrCC`

```java
// Merchant: DCC_PG2_MDR | Card: INTERNATIONAL_ICICI_CREDIT_CARD | Currency selected: USD
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.DCC_PG2_MDR)
        .setTxnValue("100").build();
InitTxnResponseDTO initTxnResponseDTO = InitTxn.executeInitTxn(initTxnDTO);
String orderId = initTxnDTO.getBody().getOrderId();

ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request
        .Builder(Constants.MerchantType.DCC_PG2_MDR.getId(),
                 initTxnResponseDTO.getBody().getTxnToken(), orderId)
        .setPaymentMode("CREDIT_CARD")
        .setCardNum(PaymentDTO.INTERNATIONAL_ICICI_CREDIT_CARD)
        .setAuthMode("otp")
        .build();
ProcessTxnV1Response response = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
NativeHelpers.submitJsonFormInBrowser(response.toString());
dccPage.selectCurrencyAndValidateConvenienceFee("USD");
dccBankPage.clickSuccessButton();

TxnStatus txnStatus = new TxnStatus(Constants.MerchantType.DCC_PG2_MDR.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateTxnId(Constants.ValidationType.NON_EMPTY)
        .validateStatus("TXN_SUCCESS")
        .validateGatewayName("IICP")
        .AssertAll();
verifyPgProxyLogs(orderId, "alipayplus.acquiring.order.paymentNotify");
```

**Assertions:**
- `TxnStatus.validateGatewayName("IICP")`
- `TxnStatus.validateStatus("TXN_SUCCESS")`
- pgproxy log: `dccPaymentInfo`, `dccId`, `foreignCurrencyCode`, all DCC fields present

---

## Flow 2: DCC Success — PCF Merchant, International Credit Card (USD)

**Test:** `DccPg2.successfulTransactionForPcfCC`

Same as Flow 1 but with `DCC_PG2_PCF` merchant — PCF fee is added on top of DCC conversion.

```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.DCC_PG2_PCF)
        .setTxnValue("100").build();
// ... same ProcessTxnV1 pattern with INTERNATIONAL_ICICI_CREDIT_CARD
// selectCurrencyAndValidateConvenienceFee("USD")
// dccBankPage.clickSuccessButton()
// validateGatewayName("IICP")
verifyPgProxyLogs(orderId, "alipayplus.acquiring.order.paymentNotify");
```

---

## Flow 3: DCC INR Path — Customer Declines Foreign Currency

**Test:** `DccPg2.successfulTransactionWithINRForPcfDC`

```java
// Merchant: DCC_PG2_PCF | Card: CORPORATE_INTERNATIONAL_PREPAID_CARD | Currency: INR
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.DCC_PG2_PCF)
        .setTxnValue("100").build();
// ... ProcessTxnV1 with CORPORATE_INTERNATIONAL_PREPAID_CARD
NativeHelpers.submitJsonFormInBrowser(response.toString());
dccPage.selectCurrencyAndValidateConvenienceFee("INR");   // customer keeps INR
dccBankPage.clickSuccessButton();
// TxnStatus still validateGatewayName("IICP") — gateway is IICP regardless
```

---

## Flow 4: DCC Failure — Close Order After DCC Page

**Test:** `DccPg2.unsuccessfulTransactionForMdrCC`

```java
// Same InitTxn + ProcessTxnV1, then:
NativeHelpers.submitJsonFormInBrowser(response.toString());
dccPage.selectCurrencyAndValidateConvenienceFee("USD");
Thread.sleep(5000);

// Force close the order:
CloseOrderDTO closeOrderDTO = new CloseOrderDTO();
Body body = new Body();
body.setMid(Constants.MerchantType.DCC_PG2_MDR.getId());
body.setOrderId(orderId);
body.setIsForceClose(true);
closeOrderDTO.setBody(body);
Head head = new Head();
head.setChannelId("WAP"); head.setVersion("v1"); head.setSigature("");
closeOrderDTO.setHead(head);
CloseOrderAPI closeOrderAPI = new CloseOrderAPI(closeOrderDTO);
Response closeResponse = closeOrderAPI.execute();
Assertions.assertThat(closeResponse.getBody().asString().contains("SUCCESS"));
verifyPgProxyLogs(orderId, "alipayplus.acquiring.order.closeNotify");
```

---

## Flow 5: DCC MerchantStatus / TxnStatus — DCC Payment Detail Fields

**Test:** `DccPg2.dccPg2MerchantStatusValidation`

After successful DCC transaction, TxnStatus body must contain `dccPaymentDetail` block:

```java
String body = txnStatus.execute().asString();
// All of these must be present:
"dccPaymentDetail", "dccId", "amountPerUnitForeignAmount",
"foreignCurrencyCode", "foreignCurrencySymbol", "foreignPayableAmount",
"foreignPaymentAmount", "foreignMarkupAmount", "foreignMarkupRatePercentage",
"expirationTimestamp", "exchangeRateSourceName", "isoForeignCurrencyCode",
"dccOffered", "foreignCurrencyName"
```

---

## Flow 6: DCC CheckoutJS Flow (Multi-Window)

**Test:** `DccPg2.pg2DccChekoutJsFlow`

```java
// InitTxn → loadMerchantConfig → createCheckoutJsOrder → payBy(CC)
// DCC page opens in a NEW browser window:
String[] windows = DriverManager.getDriver().getWindowHandles().toArray(new String[0]);
DriverManager.getDriver().switchTo().window(windows[1]);  // switch to DCC window
dccPage.selectCurrencyAndValidateConvenienceFee("USD");
dccBankPage.clickSuccessButton();
DriverManager.getDriver().switchTo().window(windows[0]);  // switch back

ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validateBankTxnId(Constants.ValidationType.NON_EMPTY)
        .validateStatus("TXN_SUCCESS").assertAll();
txnStatus.validateGatewayName("IICP").AssertAll();
verifyPgProxyLogs(orderId, "alipayplus.acquiring.order.paymentNotify");
```

---

## Log Search Strings

| Event               | logSearch string                                    |
|---------------------|-----------------------------------------------------|
| Payment success     | `"alipayplus.acquiring.order.paymentNotify"`        |
| Order close/cancel  | `"alipayplus.acquiring.order.closeNotify"`          |

---

## Notes for QA

1. DCC page appears only for international cards — domestic cards bypass the DCC step.
2. Both `selectCurrencyAndValidateConvenienceFee("USD")` and `("INR")` lead to gateway IICP.
3. PgProxy logs are polled with Awaitility (up to 4 minutes) — add appropriate await in new tests.
4. `submitJsonFormInBrowser` is mandatory before any dccPage interaction.
5. CheckoutJS flow: DCC bank page opens in window[1]; switch back to window[0] for ResponsePage.
6. `CloseOrderAPI` with `isForceClose=true` triggers `closeNotify` log event.
