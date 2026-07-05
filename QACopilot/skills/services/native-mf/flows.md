# NATIVE_MF — Test Flows

## Flow 1: Split by AMOUNT — NB

```java
SplitInfo: setMid(childMid).setAmount(new Amount().setValue("8").setPercentage(""))
SplitSettlementInfo: setSplitMethod("AMOUNT")
InitTxnDTO: setRequestType("NATIVE_MF"), setAggrMid(aggMid), setMerchantKey(aggKey)
OrderFactory.Native(aggMerchant, ..., NET_BANKING).setBANK_CODE("ICICI").setAggMid(aggMid)
createNativeOrder(orderDTO, isNativePlus=false)
responsePage: validateSplitSettlementInfo("AMOUNT")  // NO checksum validation
txnStatus: validateSplitSettlementInfo("AMOUNT")
Peons: peon.keys().containsExactly(..., "splitSettlementInfo"), peon.payMode().equals("NB")
```

## Flow 2: Split by AMOUNT — DC

Same as Flow 1 but `PayMethodType.DEBIT_CARD`. No `setBANK_CODE`.

## Flow 3: Split by AMOUNT — UPI

```java
OrderFactory.Native(aggMerchant, ..., UPI).setPayerAccount("test@paytm").setAggMid(aggMid)
validateSplitSettlementInfo("AMOUNT")
peon.payMode().equals("UPI")
```

## Flow 4: Split by PERCENTAGE — NB

```java
SplitInfo: setMid(childMid).setAmount(new Amount().setValue("").setPercentage("80"))
SplitSettlementInfo: setSplitMethod("PERCENTAGE")
// Same InitTxnDTO + OrderFactory pattern as AMOUNT flows
responsePage: validateSplitSettlementInfo("PERCENTAGE")
```

## Peons Validation (ALL flows)

```java
Peons peons = new Peons();
com.paytm.utils.merchant.Peon peon = peons.getAt(orderDTO.getORDER_ID());
SoftAssertion sAssert = new SoftAssertion();
sAssert.apply(
    peon.keys().containsExactly("CURRENCY","GATEWAYNAME","RESPMSG","BANKNAME","PAYMENTMODE",
        "CUSTID","MID","MERC_UNQ_REF","RESPCODE","TXNID","TXNAMOUNT","ORDERID","STATUS",
        "BANKTXNID","TXNDATETIME","TXNDATE","CHECKSUMHASH","splitSettlementInfo"),
    peon.mId().equals(orderDTO.getMID()),
    peon.payMode().equals("NB"),
    peon.respCode().equals("01"),
    peon.status().equals("TXN_SUCCESS")
);
sAssert.eval();
```

## Notes

1. Checksum NOT validated — skipped by design (PGP-28112).
2. `setAggMid()` in both InitTxnDTO AND OrderFactory.Native — both required.
3. PERCENTAGE split: `setValue("")` empty, not `setValue("0")`.
4. Peons check `splitSettlementInfo` key presence — this confirms notification was sent correctly.
