# Refunds — QA Cookbook

Refund test flows in pgp_automation. Two paths: **sync** (`initiateRefundRequest`) and
**async** (`initiateAsyncRefund`). Both require `validateRefundAllowedWithChecksum` as prerequisite.

> Note: `refund-service` skill covers the microservice APIs. This skill covers pgp_automation
> end-to-end test patterns (UI + API hybrid).

---

## MANDATORY Prerequisite — validateRefundAllowedWithChecksum

Every refund test MUST call this before the test body:

```java
prerequisite:
{
    PGPHelpers.validateRefundAllowedWithChecksum(MerchantType.PGOnly_PG2_Refund.getId());
}
```

This checks whether the merchant is configured for refunds. Without it, refund may silently
fail with no meaningful error → assertion fail with confusing message.

---

## Merchant Types

| Merchant Constant       | Use Case                              |
|-------------------------|---------------------------------------|
| `PGOnly_PG2_Refund`     | CC, DC, UPI refund (standard)         |
| `WalletOnly_PG2_Refund` | Wallet-only refund                    |
| `REFUND_HYBRID`         | Hybrid (CC + wallet) refund           |

---

## Sync Refund Pattern (UI → RefundApi)

```java
// Step 1 — Do transaction
OrderDTO orderDTO = new OrderFactory.PGOnly(MerchantType.PGOnly_PG2_Refund, theme).build();
checkoutPage.createOrder(orderDTO);
cashierPage.payBy(PayMode.CC);
responsePage.waitUntilLoads();
responsePage.validateStatus("TXN_SUCCESS").validateRespCode("01").assertAll();

// Step 2 — Get txnId
TxnStatus txnStatus = PGPHelpers.getTxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.validateTxnId(ValidationType.NON_EMPTY).validateSuccessResponse().AssertAll();

// Step 3 — Initiate sync refund (orderId = refId convention)
initiateRefundRequest(
    orderDTO.getMID(), orderDTO.getMerchantKey(),
    orderDTO.getORDER_ID(),          // orderId
    orderDTO.getORDER_ID(),          // refId (same as orderId by convention)
    orderDTO.getTXN_AMOUNT(),
    txnStatus.getResponse().getTXNID(),
    postConvFlag                      // "" empty string
);

// Step 4 — Validate refund status
getRefundStatus(orderDTO.getMID(), orderDTO.getMerchantKey(), orderDTO.getORDER_ID(), true)
    .validateSuccessRefund()
    .assertAll();
```

---

## Async Refund Pattern (PGPHelpers.initiateAsyncRefund)

```java
// After transaction + TxnStatus (same as sync):
PGPHelpers.initiateAsyncRefund(
    orderDTO.getMID(),
    orderDTO.getMerchantKey(),
    orderDTO.getORDER_ID(),                    // orderId
    orderDTO.getORDER_ID(),                    // refId
    txnStatus.getResponse().getTXNID(),        // txnId
    orderDTO.getTXN_AMOUNT(),                  // refund amount
    "REFUND",                                  // txnType
    "",                                        // postConvFlag
    null                                       // extendedInfo (null = default)
);

PGPHelpers.getRefundStatus(orderDTO.getMID(), orderDTO.getMerchantKey(), orderDTO.getORDER_ID(), true)
    .validateSuccessRefund()
    .validatePAYMENTMODE(txnStatus.getResponse().getPAYMENTMODE(), 0)
    .assertAll();
```

---

## Direct RefundApi (API-only, no UI)

```java
TreeMap<String, String> treemap = new TreeMap<>();
treemap.put("MID", mid);
treemap.put("ORDERID", orderId);
treemap.put("REFID", refId);
treemap.put("COMMENTS", "COMMENTS");
treemap.put("REFUNDAMOUNT", refundAmount);
treemap.put("TXNID", txnId);
treemap.put("TXNTYPE", "REFUND");
String checksum = PGPUtil.getChecksum(merchantKey, treemap);
treemap.put("CHECKSUM", checksum);

RefundApi refundApi = new RefundApi(mid, merchantKey, orderId, refId, refundAmount, txnId, "");
Response response = refundApi.executeAndReturn();
Assertions.assertThat(response.jsonPath().get("STATUS").toString()).isEqualTo("TXN_ACCEPT");
```

---

## Wallet Refund — WalletPaymentConfirmation Required

```java
// For WalletOnly refund: must call WalletPaymentConfirmation before initiating refund
TxnStatus txnStatus = PGPHelpers.getTxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.validateSuccessResponse().AssertAll();

// MANDATORY for wallet:
WalletPaymentConfirmation paymentConfirmations = new WalletPaymentConfirmation()
    .confirmation(txnStatus.txnStatusResponse.TXNID);
JsonPath js = paymentConfirmations.execute().jsonPath();

// Then initiate refund (sync or async)
initiateRefundRequest(mid, merchantKey, orderId, orderId, txnAmount, txnId, "");
getRefundStatus(mid, merchantKey, orderId, true)
    .validateStatus(TXN_SUCCESS, 0)
    .validateGATEWAY(txnStatus.getResponse().getGATEWAYNAME(), 0)
    .validatePAYMENTMODE(txnStatus.getResponse().getPAYMENTMODE(), 0)
    .assertAll();
```

---

## Refund Status Assertion Methods

```java
RefundStatus refundStatus = getRefundStatus(mid, merchantKey, orderId, true);

refundStatus.validateSuccessRefund();                          // STATUS == TXN_SUCCESS
refundStatus.validateStatus(TXN_SUCCESS, 0);                  // index-based (0 = first refund)
refundStatus.validatePAYMENTMODE(paymentMode, 0);             // match original payment mode
refundStatus.validateGATEWAY(gatewayName, 0);                 // match original gateway
refundStatus.assertAll();                                      // flush all soft assertions
```

---

## SyncRefund (Direct API)

```java
// SyncRefund is used for forced-sync refund flows (not the standard async path)
import com.paytm.api.refund.SyncRefund;
SyncRefund syncRefund = new SyncRefund(mid, merchantKey, orderId, refId, txnAmount, txnId);
Response response = syncRefund.execute();
Assertions.assertThat(response.jsonPath().getString("body.resultInfo.resultCode"))
    .isEqualTo("601");  // 601 = refund accepted/initiated
```

---

## RefundReversal

```java
// RefundReversal cancels an already-initiated but not yet settled refund
import com.paytm.api.RefundReversal;
RefundReversal refundReversal = new RefundReversal(mid, merchantKey, orderId, refId);
Response response = refundReversal.execute();
```

---

## postConvFlag Convention

`postConvFlag = ""` (empty string) in all tests. Never pass `null` — it causes NPE in checksum computation.

---

## Common Mistakes — DO NOT DO

- Skipping `validateRefundAllowedWithChecksum` → refund silently fails, confusing assertion
- Using orderId as refId works by convention — but refId must be **unique per refund attempt**
- WalletOnly refund without `WalletPaymentConfirmation` → refund fails with wallet state error
- Calling refund on a `TXN_FAILURE` order → result code `Invalid refund request. Kindly retry once original order is successful.`
- Partial refund > original amount → rejected; full refund = pass txnAmount exactly
