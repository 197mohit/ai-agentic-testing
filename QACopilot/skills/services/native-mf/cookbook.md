# NATIVE_MF — Mutual Fund Native Checkout Cookbook

`requestType = "NATIVE_MF"` enables the mutual fund checkout scenario with AGG→child
split settlement. Uses two merchants: aggregator (`ONLINE_SETTLEMENT_AGG`) and child (`ONLINE_SETTLEMENT`).

> Checksum validation is intentionally skipped (JIRA PGP-28112).

---

## Merchants

```java
Constants.MerchantType mutualFundMerchant = Constants.MerchantType.ONLINE_SETTLEMENT;      // child
Constants.MerchantType aggMerchant        = Constants.MerchantType.ONLINE_SETTLEMENT_AGG;   // aggregator
```

---

## Core InitTxn Pattern — AGG + Split

```java
// Split by AMOUNT (fixed value):
SplitInfo splitInfo = new SplitInfo()
        .setMid(mutualFundMerchant.getId())              // child MID
        .setAmount(new Amount().setValue("8").setPercentage(""));

SplitSettlementInfo splitSettlementInfo = new SplitSettlementInfo()
        .setSplitMethod("AMOUNT")
        .setSplitInfo(new SplitInfo[]{splitInfo});

InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, aggMerchant)
        .setTxnValue("10")
        .setRequestType("NATIVE_MF")                    // MANDATORY
        .setAggrMid(aggMerchant.getId())                // MANDATORY for AGG flow
        .setMerchantKey(aggMerchant.getKey())           // MANDATORY for AGG flow
        .setSplitSettlementInfo(splitSettlementInfo)
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
```

```java
// Split by PERCENTAGE:
SplitInfo splitInfo = new SplitInfo()
        .setMid(mutualFundMerchant.getId())
        .setAmount(new Amount().setValue("").setPercentage("80"));  // 80% to child

SplitSettlementInfo splitSettlementInfo = new SplitSettlementInfo()
        .setSplitMethod("PERCENTAGE")
        .setSplitInfo(new SplitInfo[]{splitInfo});
```

---

## OrderFactory.Native — AGG Flow

```java
// Net Banking:
OrderDTO orderDTO = new OrderFactory.Native(aggMerchant, initTxnDTO.orderFromBody(), txnToken, PayMethodType.NET_BANKING)
        .setBANK_CODE("ICICI")
        .setTXN_AMOUNT(txnAmount)
        .setAggMid(aggMerchant.getId())                 // MANDATORY for AGG
        .build();

// Debit Card:
OrderDTO orderDTO = new OrderFactory.Native(aggMerchant, initTxnDTO.orderFromBody(), txnToken, PayMethodType.DEBIT_CARD)
        .setTXN_AMOUNT(txnAmount)
        .setAggMid(aggMerchant.getId())
        .build();

// UPI:
OrderDTO orderDTO = new OrderFactory.Native(aggMerchant, initTxnDTO.orderFromBody(), txnToken, PayMethodType.UPI)
        .setPayerAccount("test@paytm")
        .setTXN_AMOUNT(txnAmount)
        .setAggMid(aggMerchant.getId())
        .build();

checkoutPage.createNativeOrder(orderDTO, isNativePlus);
```

---

## Assertions

### ResponsePage
```java
responsePage.waitUntilLoads();
responsePage.validateBankTxnId(Constants.ValidationType.NON_EMPTY)
        .validateMid(orderDTO.getMID())
        .validateOrderId(orderDTO.getORDER_ID())
        .validatePaymentMode("NB")             // or "DC", "UPI"
        .validateRespCode("01")
        .validateStatus("TXN_SUCCESS")
        .validateSplitSettlementInfo(splitSettlementInfo.getSplitMethod())  // "AMOUNT" or "PERCENTAGE"
        // DO NOT add .validateCheckSum() — intentionally skipped (PGP-28112)
        .assertAll();
```

### TxnStatus
```java
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateRespCode("01")
        .validateRespMsg("Txn Success")
        .validateMid(orderDTO.getMID())
        .validatePaymentMode("NB")
        .validateSplitSettlementInfo(splitSettlementInfo.getSplitMethod())
        .AssertAll();
```

### Peons (Webhook/Notification Validation)
```java
Peons peons = new Peons();
com.paytm.utils.merchant.Peon peon = peons.getAt(orderDTO.getORDER_ID());
SoftAssertion sAssert = new SoftAssertion();
sAssert.apply(
    peon.keys().containsExactly(
        "CURRENCY", "GATEWAYNAME", "RESPMSG", "BANKNAME", "PAYMENTMODE",
        "CUSTID", "MID", "MERC_UNQ_REF", "RESPCODE", "TXNID", "TXNAMOUNT",
        "ORDERID", "STATUS", "BANKTXNID", "TXNDATETIME", "TXNDATE",
        "CHECKSUMHASH", "splitSettlementInfo"),
    peon.mId().equals(orderDTO.getMID()),
    peon.payMode().equals("NB"),           // or "DC", "UPI"
    peon.respCode().equals("01"),
    peon.status().equals("TXN_SUCCESS")
);
sAssert.eval();
```

---

## Split Methods

| Method | SplitInfo configuration | Example |
|--------|------------------------|---------|
| `AMOUNT` | `.setValue("8").setPercentage("")` | 8 INR to child out of 10 total |
| `PERCENTAGE` | `.setValue("").setPercentage("80")` | 80% to child |

---

## NATIVE_ST vs NATIVE_MF — Key Differences

| Aspect | NATIVE_ST | NATIVE_MF |
|--------|-----------|-----------|
| Merchant | `STOCK_TRADE` | `ONLINE_SETTLEMENT_AGG` + `ONLINE_SETTLEMENT` |
| AGG setup | Not needed | `setAggrMid()` + `setMerchantKey()` MANDATORY |
| Split settlement | None | `SplitSettlementInfo` MANDATORY |
| Checksum | Validated | Skipped (PGP-28112) |
| Peons check | Not typical | MANDATORY |
| Flow type | Non-logged-in only | Non-logged-in |

---

## Common Mistakes — DO NOT DO

- Forgetting `setAggrMid(aggMerchant.getId())` in InitTxnDTO → AGG flow not enabled
- Forgetting `setAggMid()` in OrderFactory.Native → order not linked to aggregator
- Omitting `setMerchantKey(aggMerchant.getKey())` → checksum calculation wrong
- Adding `.validateCheckSum()` — intentionally NOT done for NATIVE_MF (PGP-28112)
- Using `ONLINE_SETTLEMENT` (child) as the InitTxnDTO merchant → must use AGG merchant
- Split AMOUNT: `setValue("8").setPercentage("")` — percentage must be empty string not null
- Split PERCENTAGE: `setValue("").setPercentage("80")` — value must be empty string not null
