# theia — Runtime cheat sheet (impl prompts)

Use full `cookbook.md` on disk for edge cases; this file is the token-efficient subset.

## OrderPay — constructor only

```java
// CORRECT — constructor computes signature internally
OrderPay orderPay = new OrderPay(
    Constants.MerchantType.PGOnly_PG2_Refund,  // MID + key source
    orderId,
    "1.00",      // txnAmount
    "CC",        // paymentMode
    "HDFC"       // bankCode
);
Response resp = orderPay.execute();
```
- Params: `(Constants.MerchantType, orderId, txnAmount, paymentMode, bankCode)` — no txnToken, no requestTimestamp
- Never construct the request body manually — bypasses checksum, will fail

## Response shape

```java
JsonPath jp = resp.jsonPath();
softly.assertThat(jp.getString("body.resultInfo.resultStatus")).isEqualTo("S");
softly.assertThat(jp.getString("body.resultInfo.resultCode")).isNotNull();
softly.assertThat(jp.getString("body.txnId")).isNotBlank();
softly.assertThat(jp.getString("body.orderId")).isEqualTo(orderId);
softly.assertAll();
```

## API paths — always via Constants

```java
// CORRECT
Constants.NativeAPIResourcePath.THEIA_ORDER_PAY

// ILLEGAL — never hardcode
// "/theia/api/v1/processTransaction"
```

## Class name casing — exact

- `Txnstatushandlerinternal` ← correct (lowercase `status`, `handler`, `internal`)
- NOT `TxnStatusHandlerInternal` — compile error

## Special test patterns

**QR tests:**
```java
softly.assertThat(jp.getString("body.qrData")).isNotBlank();
// Then poll txn status separately — do not assert final status from OrderPay response
```

**Promo tests:**
```java
softly.assertThat(jp.getString("body.promoStatus")).isEqualTo("SUCCESS");
softly.assertThat(jp.getDouble("body.discountAmount")).isGreaterThan(0);
```

**FetchCardDetails:**
```java
// Assert masked card — never assert raw PAN
softly.assertThat(jp.getString("body.savedCards[0].cardNumber")).contains("XXXX");
```

## Forbidden (quick)

- No hardcoded `/theia/...` paths — use `Constants.NativeAPIResourcePath.*`
- No hardcoded `requestTimestamp`
- No manual OrderPay body construction
- No `TxnStatusHandlerInternal` (wrong casing)
- Never omit `softly.assertAll()`
