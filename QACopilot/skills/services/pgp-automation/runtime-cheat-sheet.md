# pgp_automation — Runtime cheat sheet (impl prompts)

Compact compile-safe reference. Full patterns in `cookbook.md`.

---

## Order + checkout

```java
OrderDTO orderDTO = new OrderFactory.PGOnly(MerchantType.PGOnly, theme)
        .setTXN_AMOUNT("10").build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
```

## PaymentDTO — card (NO setCardNumber, NO setExpiryMonth, NO setCardCVV)

```java
PaymentDTO p = new PaymentDTO();
p.setCreditCardNumber(PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD);
p.setExpMonth(PaymentDTO.EXP_MONTH);
p.setExpYear(PaymentDTO.EXP_YEAR);
p.setCvvNumber("123");
cashierPage.payBy(Constants.PayMode.CC, p);
```

## PaymentDTO — NB

```java
cashierPage.payBy(PayMode.NB, new PaymentDTO().setBankName("ICICI Bank"));
```

## PCF NB cashier flow (PPBL_NB_PCF — NO payBy)

```java
cashierPage.tabNetBanking().click();
cashierPage.dropdownNB().selectByValue("ICICI");
cashierPage.buttonPGPayNow().click();
```

## ResponsePage (waitUntilLoads returns void — NEVER chain)

```java
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("NB").validateStatus("TXN_SUCCESS").assertAll();
```

## TxnStatus (executeUntilNotPending before any assert)

```java
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll();
```

## NB constants

| Concern | Value |
|---------|-------|
| `setBankName()` (standard NB) | `"ICICI Bank"` (with space) |
| `dropdownNB().selectByValue()` (PCF) | `"ICICI"` (no space) |
| TxnStatus gateway | `Constants.Gateway.ICICI.toString()` |
| TxnStatus bank | `Constants.Bank.ICICINB.toString()` |
| ResponsePage gateway | `"ICICI"` string literal (NOT `Gateway.ICICI.toString()`) |

## NB MerchantType

| Scenario | MerchantType | Factory |
|----------|-------------|---------|
| Generic NB | `PGOnly` | `OrderFactory.PGOnly(type, theme)` |
| PCF ICICI NB | `PPBL_NB_PCF` | `OrderFactory.Hybrid(type, theme, user)` |
| Generic PCF NB | `NETBANK_PCF` | `OrderFactory.PGOnly(type, theme)` |

## User

```java
User user = userManager.getForWrite(Label.LOGIN);  // E2E
User user = userManager.getForRead(Label.LOGIN);   // API-only
user.ssoToken()  // SSO token
user.mobNo()     // mobile — NOT getLoginId(), NOT getPhoneNumber()
```

## SoftAssertions

```java
softly.assertThat(value).as("desc").isEqualTo("expected");
softly.assertAll();  // MANDATORY — without this nothing throws
```

## Reporter

```java
Reporter.report.info("step description");
```

## Forbidden (quick)

- NO `executePaymentFlow(` / `validateResponse(` / `getCreditCard()` — none exist
- NO `getLoginId()` / `getPhoneNumber()` on `User` — use `user.mobNo()`
- NO chaining `.waitUntilLoads().validate...` — void method, compile error
- NO `Thread.sleep(` — use `executeUntilNotPending()`
- NO `System.out.println(` — use `Reporter.report.info(...)`
- NO `setCardNumber(` / `setExpiryMonth(` / `setCardCVV(` on PaymentDTO
- NO `SoftAssertion` (singular) — use `SoftAssertions` (plural)
- NO `ms.pgp.model` types — not on pgp_automation classpath
