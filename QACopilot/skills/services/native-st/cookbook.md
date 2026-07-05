# NATIVE_ST — Stock Trading Native Checkout Cookbook

`requestType = "NATIVE_ST"` enables the stock trading checkout scenario.
Applies to **non-logged-in flow only**. Merchant: `MerchantType.STOCK_TRADE`.

---

## Core InitTxn Pattern

```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.STOCK_TRADE)
        .setRequestType("NATIVE_ST")      // MANDATORY — enables stock trading flow
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
```

For failure scenario (specific amount triggers decline):
```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.STOCK_TRADE)
        .setRequestType("NATIVE_ST")
        .setTxnValue("99.99")             // 99.99 → bank decline (NB failure)
        .build();                         // 99.98 → DC failure
```

---

## OrderFactory.Native — Payment Mode Patterns

### Net Banking
```java
OrderDTO orderDTO = new OrderFactory.Native(
        Constants.MerchantType.STOCK_TRADE,
        initTxnDTO.orderFromBody(),
        txnToken,
        PayMethodType.NET_BANKING)
    .setChannelCode("ICICI")
    .build();
checkoutPage.createNativeOrder(orderDTO, isNativePlus);
```

### Debit Card
```java
OrderDTO orderDTO = new OrderFactory.Native(
        Constants.MerchantType.STOCK_TRADE,
        initTxnDTO.orderFromBody(),
        txnToken,
        PayMethodType.DEBIT_CARD)
    .build();
```

### UPI
```java
OrderDTO orderDTO = new OrderFactory.Native(
        Constants.MerchantType.STOCK_TRADE,
        initTxnDTO.orderFromBody(),
        txnToken,
        PayMethodType.UPI)
    .setPayerAccount("test@paytm")
    .build();
```

### Saved DC (with FetchPayInstrument check)
```java
SaveCardResponseBase responseBase = savedCardHelpers.saveCard_custId_mId(
        paymentDTO.getDebitCardNumber(),
        initTxnDTO.getBody().getUserInfo().getCustId(),
        Constants.MerchantType.STOCK_TRADE.getId(),
        expiry);
paymentDTO.setSavedCardId(responseBase.getResponse().toString());
txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// Verify card is visible and enabled:
Validate_FetchPayInstrument(txnToken, initTxnDTO, "DEBIT_CARD", "false");

OrderDTO orderDTO = new OrderFactory.Native(
        Constants.MerchantType.STOCK_TRADE,
        initTxnDTO.orderFromBody(),
        txnToken,
        paymentDTO,                        // pass PaymentDTO with savedCardId
        PayMethodType.DEBIT_CARD)
    .build();
```

---

## createNativeOrder + isNativePlus

```java
// isNativePlus controls Native vs Native+ flow:
checkoutPage.createNativeOrder(orderDTO, isNativePlus);
// Default: @Optional("false") Boolean isNativePlus
// Native+: @Optional("true") Boolean isNativePlus (UPI tests)
```

---

## Assertions

### Success
```java
responsePage.waitUntilLoads();
responsePage.validateBankTxnId(Constants.ValidationType.NON_EMPTY)
        .validateCurrency("INR")
        .validateMid(orderDTO.getMID())
        .validateOrderId(orderDTO.getORDER_ID())
        .validatePaymentMode("NB")           // or "DC", "UPI"
        .validateRespCode("01")
        .validateRespMsg("Txn Success")
        .validateStatus("TXN_SUCCESS")
        .validateCheckSum(Constants.MerchantType.STOCK_TRADE.getKey())
        .assertAll();

TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateTxnId(Constants.ValidationType.NON_EMPTY)
        .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
        .validateOrderid(orderDTO.getORDER_ID())
        .validateStatus("TXN_SUCCESS")
        .validateRespCode("01")
        .validateRespMsg("Txn Successful.")    // NOTE: period at end, not "Txn Success"
        .validateMid(orderDTO.getMID())
        .validatePaymentMode("NB")
        .AssertAll();
```

### Failure (99.99 / 99.98 trigger)
```java
responsePage.validateRespCode("227")
        .validateRespMsg("Your payment has been declined by your bank. Please contact your bank for any queries. If money has been deducted from your account, your bank will inform us within 48 hrs and we will refund the same")
        .validateStatus("TXN_FAILURE")
        .validateCheckSum(Constants.MerchantType.STOCK_TRADE.getKey())
        .assertAll();

txnStatus.validateStatus("TXN_FAILURE").validateRespCode("227").AssertAll();
```

---

## FetchPayInstrument — Saved Card Eligibility

```java
FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).build();
FetchPaymentOption fetchPaymentOption = new FetchPaymentOption(
        initTxnDTO.getBody().getMid(),
        initTxnDTO.orderFromBody(),
        fetchPaymentOptionsDTO);
JsonPath json = fetchPaymentOption.execute().jsonPath();
Assertions.assertThat(json.getString("body.resultInfo.resultCode")).isEqualTo("0000");
// "false" = not disabled = card is eligible:
Assertions.assertThat(json.param("status", "false")
        .getList("body.merchantPayOption.paymentModes.findAll { paymentModes -> paymentModes.isDisabled.status == status }.paymentMode"))
        .contains("DEBIT_CARD");
```

---

## Failure Trigger Amounts

| Amount | Payment Mode | Expected |
|--------|-------------|----------|
| `99.99` | NB | TXN_FAILURE, respCode 227 |
| `99.98` | DC | TXN_FAILURE, respCode 227 |

---

## Common Mistakes — DO NOT DO

- Using logged-in flow (with user SSO token) for NATIVE_ST — non-logged-in only
- Forgetting `.setRequestType("NATIVE_ST")` → standard flow, not stock trading
- Using wrong merchant — must be `STOCK_TRADE`, not `PGOnly`
- TxnStatus respMsg is `"Txn Successful."` (with period) not `"Txn Success"` — don't mix them
