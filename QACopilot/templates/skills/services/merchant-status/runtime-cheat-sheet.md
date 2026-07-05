# merchant-status — Runtime cheat sheet (impl prompts)

Use full `cookbook.md` on disk for edge cases; this file is the token-efficient subset.

## GetPaymentStatus

- DTO: `new GetPaymentStatusDTO.Builder(orderId, Constants.MerchantType.PGOnly).build()`
- Never pass `orderDTO.getAggrMid()` — always `Constants.MerchantType.PGOnly`
- Response shape — **nested**:
  ```java
  JsonPath jp = r.jsonPath();
  softly.assertThat(r.getStatusCode()).isEqualTo(200);
  softly.assertThat(jp.getString("body.resultInfo.resultStatus")).isEqualToIgnoringCase("S");
  softly.assertThat(jp.getString("body.resultInfo.resultCode")).isEqualTo("0000");
  softly.assertThat(jp.getString("body.resultInfo.resultMsg")).isNotBlank();
  softly.assertAll();
  ```

## TxnStatus

- `new TxnStatus(mid, orderId).executeUntilNotPending()` — always poll before asserting
- Response shape — **root-level** (NOT nested under `body`):
  ```java
  txnStatus.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll();
  ```
- Error codes: `"4004"` = txn not found, `"1000"` = invalid merchant

## Card payment setup

```java
PaymentDTO paymentDTO = new PaymentDTO();
paymentDTO.setCreditCardNumber(PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD);
paymentDTO.setExpMonth(PaymentDTO.EXP_MONTH);     // "10"
paymentDTO.setExpYear(PaymentDTO.EXP_YEAR);       // "2035"
paymentDTO.setCvvNumber("123");
```

## Forbidden (quick)

- No `executePaymentFlow()`, `validateResponse()` — do not exist
- No `user.getCreditCard()` — User only has `mobNo()` / password helpers
- No `setCardNumber`, `setExpiryMonth`, `setExpiryYear`, `setCardCVV` — wrong names
- Never mix TxnStatus root-level fields with GetPaymentStatus nested fields in same assertion block
- Never omit `softly.assertAll()`
