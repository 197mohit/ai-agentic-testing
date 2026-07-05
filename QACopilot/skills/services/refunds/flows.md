# Refunds — Test Flows

## Flow 1: Sync Refund — CC (Full Amount)

**Test:** `Refund.successfulPGOnlyCCRefund`

```java
prerequisite: { PGPHelpers.validateRefundAllowedWithChecksum(MerchantType.PGOnly_PG2_Refund.getId()); }
// Pay via CC → TxnStatus → initiateRefundRequest → getRefundStatus.validateSuccessRefund()
initiateRefundRequest(mid, merchantKey, orderId, orderId, txnAmount, txnId, "");
getRefundStatus(mid, merchantKey, orderId, true).validateSuccessRefund().assertAll();
```

---

## Flow 2: Sync Refund — DC (Decimal Amount)

**Test:** `Refund.successfulPGOnlyDCRefund`

```java
OrderDTO orderDTO = new OrderFactory.PGOnly(MerchantType.PGOnly_PG2_Refund, theme)
    .setTXN_AMOUNT("10.50").build();
// Pay via DC → TxnStatus → initiateRefundRequest → getRefundStatus
getRefundStatus(mid, merchantKey, orderId, true)
    .validateStatus(TXN_SUCCESS, 0).assertAll();
```

---

## Flow 3: Sync Refund — Wallet

**Test:** `Refund.successfulWalletOnlyRefund`

```java
WalletHelpers.modifyBalance(user, Double.valueOf(orderDTO.getTXN_AMOUNT()));
// Pay via WALLET → TxnStatus
// MANDATORY: WalletPaymentConfirmation before refund
WalletPaymentConfirmation paymentConfirmations = new WalletPaymentConfirmation()
    .confirmation(txnStatus.txnStatusResponse.TXNID);
paymentConfirmations.execute().jsonPath();
// Then initiate refund
initiateRefundRequest(mid, merchantKey, orderId, orderId, txnAmount, txnId, "");
getRefundStatus(mid, merchantKey, orderId, true)
    .validateStatus(TXN_SUCCESS, 0).assertAll();
```

---

## Flow 4: Sync Refund — UPI

**Test:** `Refund.successfulPGOnlyUPIRefund`

```java
prerequisite: { PGPHelpers.validateRefundAllowedWithChecksum(MerchantType.PGOnly.getId()); }
// Pay via UPI → txnStatus.executeUntilNotPending() → initiateRefundRequest
getRefundStatus(mid, merchantKey, orderId, true)
    .validateStatus(TXN_SUCCESS, 0).assertAll();
```

---

## Flow 5: Async Refund — CC

**Test:** `RefundAsync.successfulPGOnlyCCRefund_async`

```java
// Pay via CC → TxnStatus:
TxnStatus txnStatus = PGPHelpers.getTxnStatus(mid, orderId).validateSuccessResponse().AssertAll();

// Async refund:
PGPHelpers.initiateAsyncRefund(mid, merchantKey, orderId, orderId,
    txnStatus.getResponse().getTXNID(), txnAmount, "REFUND", "", null);

PGPHelpers.getRefundStatus(mid, merchantKey, orderId, true)
    .validateSuccessRefund()
    .validatePAYMENTMODE(txnStatus.getResponse().getPAYMENTMODE(), 0)
    .assertAll();
```

---

## Flow 6: Async Refund — DC (Decimal)

**Test:** `RefundAsync.successfulPGOnlyDCRefund_async`

Same as Flow 5 but `setTXN_AMOUNT("10.50")` and `payBy(PayMode.DC)`.

---

## Flow 7: Async Refund — Wallet

**Test:** `RefundAsync.successfulWalletOnlyRefund_async`

```java
// WalletPaymentConfirmation before refund (same as sync wallet):
WalletPaymentConfirmation paymentConfirmations = new WalletPaymentConfirmation()
    .confirmation(txnStatus.txnStatusResponse.TXNID);
paymentConfirmations.execute().jsonPath();

PGPHelpers.initiateAsyncRefund(mid, merchantKey, orderId, orderId,
    txnStatus.getResponse().getTXNID(), txnAmount, "REFUND", "", null);
PGPHelpers.getRefundStatus(mid, merchantKey, orderId, true)
    .validateSuccessRefund()
    .validateGATEWAY(txnStatus.getResponse().getGATEWAYNAME(), 0)
    .validatePAYMENTMODE(txnStatus.getResponse().getPAYMENTMODE(), 0)
    .assertAll();
```

---

## Flow 8: Hybrid Refund (CC + Wallet Split)

**Test:** `Refund.successfulHybridRefund`

```java
// Merchant: REFUND_HYBRID
// User must have wallet balance below txnAmount (triggers CC+wallet split)
double amountToBeRetainedInWallet = Double.valueOf(orderDTO.getTXN_AMOUNT()) - 1.00;
WalletHelpers.modifyBalance(user, amountToBeRetainedInWallet);
// Pay via CC → ResponsePage → TxnStatus → refund
```

---

## Sync vs Async — Key Differences

| Aspect | Sync (`initiateRefundRequest`) | Async (`initiateAsyncRefund`) |
|--------|-------------------------------|-------------------------------|
| Helper | `PGPHelpers.initiateRefundRequest` | `PGPHelpers.initiateAsyncRefund` |
| txnType arg | N/A (implicit) | `"REFUND"` |
| extendedInfo | N/A | `null` |
| validatePaymentMode | Not typical | `.validatePAYMENTMODE(mode, 0)` |

---

## Notes for QA

1. `validateRefundAllowedWithChecksum` MUST be in `prerequisite:` block before test body.
2. refId = orderId is convention — but must be unique per refund attempt.
3. WalletOnly: always call `WalletPaymentConfirmation` before initiating any refund.
4. `postConvFlag = ""` — always empty string, never null.
5. `validateStatus(TXN_SUCCESS, 0)` — index `0` = first refund entry in the list.
6. UPI refund: `txnStatus.executeUntilNotPending()` before `getTXNID()` — UPI is async.
