# NATIVE_ST — Test Flows

## Flow 1: NB Success

```java
InitTxnDTO → setRequestType("NATIVE_ST") → Validate_InitTxn
OrderFactory.Native(STOCK_TRADE, ..., NET_BANKING).setChannelCode("ICICI")
createNativeOrder(orderDTO, isNativePlus=false)
responsePage: validatePaymentMode("NB"), validateRespCode("01"), validateStatus("TXN_SUCCESS"), validateCheckSum
txnStatus: validateRespMsg("Txn Successful.")  // with period
```

## Flow 2: DC Success

```java
OrderFactory.Native(STOCK_TRADE, ..., DEBIT_CARD).build()
createNativeOrder(orderDTO, false)
validatePaymentMode("DC"), validateCheckSum(stockMerchant.getKey())
```

## Flow 3: UPI Success (Native+)

```java
OrderFactory.Native(STOCK_TRADE, ..., UPI).setPayerAccount("test@paytm")
// isNativePlus = @Optional("true")
createNativeOrder(orderDTO, isNativePlus=true)
txnStatus.executeUntilNotPending()
validatePaymentMode("UPI")
```

## Flow 4: Saved DC (FetchPayInstrument + saveCard)

```java
SaveCardResponseBase base = savedCardHelpers.saveCard_custId_mId(cardNumber, custId, mid, expiry);
paymentDTO.setSavedCardId(base.getResponse().toString());
txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
Validate_FetchPayInstrument(txnToken, initTxnDTO, "DEBIT_CARD", "false");  // "false" = not disabled

OrderFactory.Native(STOCK_TRADE, ..., paymentDTO, DEBIT_CARD)
createNativeOrder(orderDTO, false)
```

## Flow 5: NB Failure (txnAmount=99.99)

```java
InitTxnDTO → setTxnValue("99.99") → setRequestType("NATIVE_ST")
OrderFactory.Native(..., NET_BANKING).setChannelCode("ICICI")
responsePage: validateStatus("TXN_FAILURE"), validateRespCode("227")
txnStatus: validateStatus("TXN_FAILURE"), validateRespCode("227")
```

## Flow 6: DC Failure (txnAmount=99.98)

Same as Flow 5 but `setTxnValue("99.98")` and `PayMethodType.DEBIT_CARD`.
