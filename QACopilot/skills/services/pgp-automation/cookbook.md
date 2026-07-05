# Cookbook: pgp_automation — core test patterns

**Audience:** Anyone (human or LLM) adding TestNG tests to `pgp_automation`.

**Read this before writing code.** Ticket text and high-level specs are not enough —
they often omit classpath details, setter signatures, and base-class APIs.

---

## 1. Where code lives

- Tests: `pgp_automation/src/test/java/scripts/`
- Base: `com.paytm.base.test.PGPBaseTest` (extends `BaseTest` from `autumn`)
- APIs: `com.paytm.api.*`
- DTOs: `com.paytm.dto.*`
- Pages: `com.paytm.pages.*` (Page Object Model)
- Constants: `com.paytm.appconstants.Constants`

Do **not** assume types from service repos (e.g. `ms-pgp-model`) exist on the `pgp_automation`
classpath unless you verify `pom.xml` / compile.

---

## 2. What `PGPBaseTest` provides — and does NOT provide

**Provides:**
- `userManager` — `ResourceManager<User, Label>` for test user reservation
- `checkoutPage` — `CheckoutPage` instance (call `.createOrder(orderDTO)` to open cashier)
- `theme` — suite-level `@Optional` parameter (e.g. `"enhancedweb_revamp"`, `"checkoutjs_web_revamp"`)
- `softly` — `SoftAssertions` instance; call `softly.assertAll()` to flush
- `Reporter.report` for step logging

**Does NOT provide (never invent these):**
- `executePaymentFlow(OrderDTO)` — does not exist
- `validateResponse(Response, MerchantType)` — does not exist
- `User#getCreditCard()` — `User` holds mobile number + SSO token only

---

## 3. Standard PG checkout flow

Full working pattern for a UI E2E test:

```java
// 1. Reserve user
User user = userManager.getForWrite(Label.LOGIN);

// 2. Build order
OrderDTO orderDTO = new OrderFactory.PGOnly(MerchantType.PGOnly, theme)
        .setTXN_AMOUNT("10").build();

// 3. Open cashier UI
checkoutPage.createOrder(orderDTO);

// 4. Pay
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
PaymentDTO paymentDTO = new PaymentDTO();
paymentDTO.setCreditCardNumber(PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD);
paymentDTO.setExpMonth(PaymentDTO.EXP_MONTH);
paymentDTO.setExpYear(PaymentDTO.EXP_YEAR);
paymentDTO.setCvvNumber("123");
cashierPage.payBy(Constants.PayMode.CC, paymentDTO);

// 5. Validate ResponsePage (waitUntilLoads returns void — NEVER chain)
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validateStatus("TXN_SUCCESS").assertAll();

// 6. Validate PG txn status
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();    // polls until resolved — NEVER Thread.sleep()
txnStatus.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll();
```

---

## 3a. Net Banking (NB) — MerchantType selection

| Scenario | MerchantType | OrderFactory | Cashier flow |
|----------|-------------|--------------|--------------|
| Generic NB (any bank) | `MerchantType.PGOnly` | `OrderFactory.PGOnly` | `payBy(PayMode.NB, new PaymentDTO().setBankName("ICICI Bank"))` |
| PCF ICICI NB | `MerchantType.PPBL_NB_PCF` | `OrderFactory.Hybrid` | `tabNetBanking().click()` + `dropdownNB().selectByValue("ICICI")` + `buttonPGPayNow().click()` |
| Generic PCF NB | `MerchantType.NETBANK_PCF` | `OrderFactory.PGOnly` | `payBy(PayMode.NB, new PaymentDTO().setBankName(...))` |

Full NB code patterns and constants: `skills/providers/netbanking/icici_nb.yaml`.

---

## 3b. Credit Card / Debit Card / EMI — variant selection

| Scenario | PayMode | MerchantType | Notes |
|----------|---------|-------------|-------|
| Standard CC (guest) | `PayMode.CC` | `MerchantType.PGOnly` | No PaymentDTO needed for default HDFC card |
| Standard DC | `PayMode.DC` | `MerchantType.PGOnly` | Same structure as CC |
| CC failure (bank decline) | `PayMode.CC` | `MerchantType.PGOnly` | `setTXN_AMOUNT("99.98")` → respCode `"227"`, `TXN_FAILURE` |
| EMI CC | `PayMode.EMI` | `MerchantType.EMIOnly` | `setBankName("HDFC Bank")` + `setCreditCardNumber(...)` |
| EMI DC (ICICI) | `PayMode.EMI_DC` | `MerchantType.EMIOnly_DC` | `setEmiCard(...)` + `Label.EMIDC` user |
| Saved card | `PayMode.SAVED_CARD` | `MerchantType.PGOnly` | `SavedCardHelpers.deleteSavedCard` → `addCard` first |

Full patterns, all card constants, gateway/bank names, EMI, saved card, CC Bill Payment:
see `skills/providers/cards/cc.yaml`.

---

## 4. `PaymentDTO` — correct setter names (CRITICAL)

| Purpose | ✅ Correct | ❌ Wrong (compile error) |
|---------|------------|--------------------------|
| Credit card number | `setCreditCardNumber(String)` | `setCardNumber`, `setCardNo` |
| Debit card number | `setDebitCardNumber(String)` | `setCardNumber`, `setCardNo` |
| Expiry month | `setExpMonth(String)` | `setExpiryMonth` |
| Expiry year | `setExpYear(String)` | `setExpiryYear` |
| CVV | `setCvvNumber(String)` | `setCardCVV`, `setCvv` |
| Bank name (NB) | `setBankName(String)` | `setBankCode`, `setBank` |

Known constants:
```java
PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD  // "4718650100010336"
PaymentDTO.EXP_MONTH                         // "10"
PaymentDTO.EXP_YEAR                          // "2035"
```

`OrderDTO` / `OrderFactory` notes:
- `setExtendInfo(String)` takes a plain `String` — not a `Map`.
- For merchant-unique reference: `.setMERC_UNQ_REF(invoiceNo)` — no `setInvoiceNo()`.

---

## 5. `UserManager` and `User`

```java
// Write user — for E2E tests that create order state
User user = userManager.getForWrite(Label.LOGIN);

// Read-only user — for API-only tests
User user = userManager.getForRead(Label.LOGIN);

// Available User methods
user.ssoToken()   // SSO token string
user.mobNo()      // mobile number — NOT getLoginId(), NOT getPhoneNumber()
```

Common Labels: `Label.LOGIN`, `Label.BASIC`, `Label.UPIPG2FF4JCONFIGUSER`

---

## 6. `TxnStatus` vs `GetPaymentStatus` — different response shapes

| | `TxnStatus` | `GetPaymentStatus` |
|--|-------------|-------------------|
| Status field | root-level `STATUS` | `body.resultInfo.resultStatus` |
| Order ID field | root-level `ORDERID` | `body.orderId` |
| Assertion style | `.validateStatus(...)` + `.AssertAll()` | `jsonPath.getString("body.resultInfo.resultStatus")` |

Never mix these shapes in the same assertion block.

### `GetPaymentStatusDTO` — 2-param vs 4-param Builder (CRITICAL)

```java
// ✅ PGOnly merchant — ALWAYS use 2-param Builder (aggrMid is null for PGOnly)
GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
        orderDTO.getORDER_ID(), Constants.MerchantType.PGOnly)
        .build();

// ✅ Aggregator merchant — use explicit mid + key
GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
        orderDTO.getORDER_ID(), orderDTO.getMID(), merchant.getKey())
        .build();

// ❌ NEVER for PGOnly — getAggrMid() returns null → NullPointerException at runtime
GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
        orderDTO.getORDER_ID(), orderDTO.getMID(), merchant.getKey(), orderDTO.getAggrMid())
        .build();
```

---

## 7. Assertions and reporting

```java
// SoftAssertions (AssertJ) — assertAll() is MANDATORY or assertions never throw
softly.assertThat(value).as("description").isEqualTo("expected");
softly.assertAll();

// Reporter — always use instead of System.out.println
// CRITICAL: correct import is com.paytm.framework.reporting.Reporter
//           NOT com.paytm.apphelpers.Reporter (different class — Reporter.report.* missing there)
import com.paytm.framework.reporting.Reporter;
Reporter.report.info("Step description");
Reporter.report.warn("Potential issue");
Reporter.report.error("Failure detail");
```

---

## 8. TestNG rules

- If the test method takes `Constants.MerchantType merchant`, supply a `@DataProvider`.
- If the suite XML lists the method without a provider, use a **fixed** merchant inside the test.
- `@Test` method names must exactly match suite XML entries — case and spelling count.

---

## 9. Auto-commit, push, and PR (scaffold agent)

When scaffold compile gate passes:
1. `git add` → `git commit` → `git push origin <ticket>-branch`
2. Creates Bitbucket PR via REST API (requires `BITBUCKET_USERNAME` + `BITBUCKET_APP_PASSWORD` in `.env`)

If compile fails after all repair attempts, push is skipped and `pr_error` is set in artifact.

---

## 10. Quick reference

| Concern | Typical types / packages |
|---------|--------------------------|
| Base test | `com.paytm.base.test.PGPBaseTest`, `Label`, `userManager` |
| Order | `com.paytm.dto.OrderDTO`, `com.paytm.dto.OrderFactory` |
| Card / payment data | `com.paytm.dto.PaymentDTO` (constants + setters) |
| PG txn status | `com.paytm.api.TxnStatus` |
| Merchant status API | `com.paytm.api.GetPaymentStatus`, `GetPaymentStatusDTO` |
| Payment UI | `com.paytm.pages.CheckoutPage`, `CashierPageFactory`, `CashierPage`, `ResponsePage` |
| Constants | `com.paytm.appconstants.Constants` (PayMode, MerchantType, Bank, Gateway, TXNSTATUS) |

---

## 11. How to add a new payment mode (provider skill maintenance)

When a new provider skill is created under `skills/providers/<family>/<name>.yaml`,
update **this cookbook** with exactly two things — nothing more:

1. **Add a subsection** (3c, 3d, … continuing the sequence) containing:
   - A variant selection table: PayMode | MerchantType | Notes
   - Any Label or OrderFactory variant that differs from the default
2. **Add a pointer line** at the bottom of that subsection:
   `Full patterns: see skills/providers/<family>/<name>.yaml`

Do **not** update `forbidden-tokens.yaml` or `flows.md` unless the new mode introduces
a universal compile trap or a new core flow that applies to all pgp_automation tests.

**Current provider skills and their cookbook sections:**

| Section | Provider yaml | Payment modes |
|---------|--------------|---------------|
| 3a | `skills/providers/netbanking/icici_nb.yaml` | NB, PCF NB |
| 3b | `skills/providers/cards/cc.yaml` | CC, DC, EMI, EMI_DC, Saved Card |

---

## VALIDATION CHECKLIST
<!-- QACopilot reads this section verbatim into the generation constraints prompt -->
- [ ] `ResponsePage.waitUntilLoads()` called on a variable — NEVER chained: `new ResponsePage().waitUntilLoads().validate...` is a compile error
- [ ] `txnStatus.executeUntilNotPending()` before any status assertion — NEVER `Thread.sleep()`
- [ ] PaymentDTO setters: `setCreditCardNumber` / `setDebitCardNumber` / `setExpMonth` / `setExpYear` / `setCvvNumber` — never `setCardNumber`, `setCardNo`, `setCardCVV`, etc.
- [ ] `SoftAssertions` (plural, AssertJ) — never `SoftAssertion` (singular, compile error)
- [ ] `softly.assertAll()` MUST be called after all `softly.assertThat(...)` calls — omitting it means the test is a fake green
- [ ] `user.mobNo()` — never `user.getLoginId()` or `user.getPhoneNumber()`
- [ ] `Reporter.report.info(...)` at every logical step — never `System.out.println()`
- [ ] TxnStatus: assert root-level `STATUS` — never `body.resultInfo.resultStatus`
- [ ] GetPaymentStatus: assert `body.resultInfo.resultStatus` — never root-level `STATUS`
- [ ] Never use `executePaymentFlow(`, `validateResponse(`, or `getCreditCard()` — none exist
- [ ] **NB standard:** `payBy(PayMode.NB, new PaymentDTO().setBankName("ICICI Bank"))` — full name with space
- [ ] **NB PCF:** `tabNetBanking().click()` + `dropdownNB().selectByValue("ICICI")` + `buttonPGPayNow().click()` — never `payBy(PayMode.NB, ...)` with PCF merchant
- [ ] **NB MerchantType:** `PGOnly` for standard NB; `PPBL_NB_PCF` (+ `OrderFactory.Hybrid`) for PCF ICICI NB
