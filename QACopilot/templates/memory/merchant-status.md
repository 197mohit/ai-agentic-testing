---
service: merchant-status
last_updated: 2026-05-16
version: 1.8
---

## Known Good Patterns
<!-- Things that work and should be reused -->
- `GetPaymentStatusDTO.Builder(orderId, merchant).build()` — 2-param form works for PGOnly; never pass `orderDTO.getAggrMid()` (returns null for PGOnly)
- `TxnStatus.executeUntilNotPending()` followed by `.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll()` — correct chain for E2E assertions
- `new OrderFactory.PGOnly(Constants.MerchantType.PGOnly, theme).setTXN_AMOUNT("1.00").build()` — canonical order creation for PGOnly merchants
- Root-level `STATUS`, `ORDERID` fields in TxnStatus response (from `TxnStatus.execute().jsonPath()`) — do NOT nest under a body object
- `GetPaymentStatus` response shape: `body.resultInfo.resultStatus`, `body.resultInfo.resultCode`, `body.orderId` (nested under `body`)
- UI order creation: `new CheckoutPage().createOrder(orderDTO)`
- Getting cashier page: `CashierPageFactory.getCashierPage(theme)`
- Setting card details on `PaymentDTO`: `setCreditCardNumber(String)`, `setDebitCardNumber(String)`, `setExpMonth(String)`, `setExpYear(String)`, `setCvvNumber(String)`
- Using `PaymentDTO` constants: `PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD`, `PaymentDTO.EXP_MONTH`, `PaymentDTO.EXP_YEAR`
- Paying by mode: `cashier.payBy(Constants.PayMode.CC, paymentDTO)`
- Waiting for page load: `new ResponsePage().waitUntilLoads()`
- Initializing `TxnStatus`: `new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID())`
- Accessing `TxnStatusResponse` fields: `txnStatus.getResponse().getSTATUS()`, `txnStatus.getResponse().getRESPCODE()`, `txnStatus.getResponse().getORDERID()`
- Retrieving raw `TxnStatus` response for `jsonPath`: `Response raw = txnStatus.execute();` followed by `raw.jsonPath()`
- Reserving test users: `userManager.getForWrite(Label.BASIC)`
- `OrderDTO.setExtendInfo(String)` takes a plain `String` argument (not a Map)

## Known Bad Patterns
<!-- Things that fail at compile or runtime — learned from actual runs -->
- `.getAggrMid()` — returns null for PGOnly merchants; use 2-param `GetPaymentStatusDTO.Builder` instead
- `TxnStatus.getStatus()` / `TxnStatus.getRespCode()` — wrong; fields are accessed via `validateStatus()` / `validateRespCode()` chain, or root-level `STATUS` and `ORDERID` via `jsonPath()`
- `new SoftAssertion()` (singular) — compile error; correct is `new SoftAssertions()` (plural, AssertJ)
- `softly.assertThat(...)` without `softly.assertAll()` — assertions are collected but never evaluated; test appears green while assertions silently pass. QACopilot CodeValidator now hard-blocks generation when assertAll is missing (MISSING_ASSERT_ALL)
- `PaymentDTO.setCardNumber()` / `PaymentDTO.setCardNo()` / `PaymentDTO.setExpiryMonth()` / `PaymentDTO.setExpiryYear()` / `PaymentDTO.setCardCVV()` / `PaymentDTO.setCardCvv()` / `PaymentDTO.setCvv()` — all non-existent; correct setters are `setCreditCardNumber`, `setDebitCardNumber`, `setExpMonth`, `setExpYear`, `setCvvNumber`
- Mixing TxnStatus and GetPaymentStatus response shapes in the same assertion block — they have different JSON structures
- `import com.paytm.apphelpers.Reporter` — wrong package; correct is `com.paytm.framework.reporting.Reporter`
- Inventing or assuming helpers: `executePaymentFlow(OrderDTO)`, `validateResponse(Response, MerchantType)`, `User#getCreditCard()`
- Passing a `Map` or `HashMap` to `OrderDTO.setExtendInfo(String)`

## Ticket History
- PG-4027 (2026-05-16)
- PG-4027 (2026-05-15)
- PG-4027 (2026-05-14)
<!-- One line per ticket, most recent first — auto-appended, never edited by LLM -->
- PG-4244 (2026-05-13): OrderSettlementStatus regression checklist added
- PG-4027 (2026-05-12): createTime field validated across all payment modes ✓
- PG-2741 (2026-05-09): Lombok config smoke test added ✓
- PG-1485 (2026-04-30): createTime regression tests for all tx statuses and ages ✓

## Open Observations
<!-- Things observed but not yet confirmed patterns -->
- `resultCode "4004"` seen consistently for non-existent orders in QA env — may be documented in error catalog
- PT/PTC call mid conversion behaviour changed — verify `PGP_37533` test covers the current flow
```
