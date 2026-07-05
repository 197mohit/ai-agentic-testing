# Cookbook: PG checkout + merchant-status tests (`pgp_automation`)

**Audience:** Anyone (human or LLM) adding TestNG tests that combine **PG web checkout** with **merchant-status** `GetPaymentStatus`, or similar PG-only flows.

**Read this before writing code.** Ticket text and high-level MD specs are not enough — they often omit classpath, JSON shapes, and base-class APIs.

**Architecture position:** Merchant-status is a READ-ONLY query layer on PG's order state.
It sits AFTER the entire payment pipeline (Theia → Insta/Bank → order update → PGPDB.ORDERS).
A merchant-status test always has 2 phases: (1) setup — create a completed transaction, (2) assert — call GetPaymentStatus and validate the merchant view matches PG's internal TxnStatus.

**Key data rule:** `TxnStatus` root field = `STATUS`. `GetPaymentStatus` field = `body.resultInfo.resultStatus`. NEVER mix these in the same assertion block.

See `flows.md § E2E Transaction Journey` for full step-by-step sequence and Template A/B/C/D.

---

## 1. Where code lives

- Tests: `pgp_automation/src/test/java/...`
- Base: `com.paytm.base.test.PGPBaseTest` (`PGPBaseTest.java`)
- Do **not** assume types from service repos (e.g. `merchant_status` ms-pgp-model) exist on the **`pgp_automation` test classpath** unless you verify `pom.xml` / compile.

---

## 2. What `PGPBaseTest` does **not** provide

Do **not** invent or assume helpers such as:

- `executePaymentFlow(OrderDTO)`
- `validateResponse(Response, MerchantType)`
- `User#getCreditCard()` — `User` is mobile + password + token helpers only.

If the ticket MD mentions these, **translate** them to the real flow below.

---

## 3. Standard PG-only web payment (after order exists)

Typical pattern (already used across the suite):

1. Build order: `new OrderFactory.PGOnly(Constants.MerchantType.PGOnly, theme).setTXN_AMOUNT(...).build()`  
   - Or other `OrderFactory.*` variants as per scenario.
2. UI: `new CheckoutPage().createOrder(orderDTO)`
3. Cashier: `CashierPage cashier = CashierPageFactory.getCashierPage(theme);`
4. Card: build `PaymentDTO` with **known test data** from `PaymentDTO` constants, e.g.  
   `HDFC_GUEST_CHECKOUT_ISSUER_CARD`, `EXP_MONTH`, `EXP_YEAR`, CVV string such as `"123"`.
5. Pay: `cashier.payBy(Constants.PayMode.CC, paymentDTO)` (or NB/UPI/etc. as needed).
6. Wait: `new ResponsePage().waitUntilLoads()`
7. PG txn confirmation: `TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());`  
   `txnStatus.executeUntilNotPending();`  
   Assert via fluent chain: `txnStatus.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll();`
   Or via getters: `txnStatus.getResponse().getSTATUS()` / `.getRESPCODE()` / `.getORDERID()` (returns `TxnStatusResponse`, not a raw RestAssured `Response`).
   For raw jsonPath: store `Response raw = txnStatus.execute();` then use `raw.jsonPath()` — root fields such as **`STATUS`** (not the same shape as GetPaymentStatus `body`).

Reserve test users when needed: `userManager.getForWrite(Label.BASIC)` (even if the step is only UI, pool usage may still apply).

---

## 3a. Net Banking (NB) — MerchantType and cashier flow selection

### MerchantType decision table

| Scenario | MerchantType | OrderFactory | Cashier flow |
|----------|-------------|--------------|--------------|
| Generic NB (any bank, standard) | `MerchantType.PGOnly` | `OrderFactory.PGOnly` | `payBy(PayMode.NB, new PaymentDTO().setBankName("ICICI Bank"))` |
| PCF ICICI NB (tab + dropdown UI) | `MerchantType.PPBL_NB_PCF` | `OrderFactory.Hybrid` | `tabNetBanking().click()` + `dropdownNB().selectByValue("ICICI")` + `buttonPGPayNow().click()` |
| Generic PCF NB | `MerchantType.NETBANK_PCF` | `OrderFactory.PGOnly` | `payBy(PayMode.NB, new PaymentDTO().setBankName(...))` |

### Standard ICICI NB — full flow pattern

```java
User user = userManager.getForWrite(Label.LOGIN);
OrderDTO orderDTO = new OrderFactory.PGOnly(MerchantType.PGOnly, theme)
        .setTXN_AMOUNT("10").build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.payBy(PayMode.NB, new PaymentDTO().setBankName("ICICI Bank"));
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("NB").validateRespCode("01")
        .validateStatus("TXN_SUCCESS").assertAll();
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateGatewayName(Gateway.ICICI.toString())
         .validateBankName(Bank.ICICINB.toString())
         .validatePaymentMode("NB").validateStatus("TXN_SUCCESS").AssertAll();
```

### PCF ICICI NB — full flow pattern

```java
User user = userManager.getForWrite(Label.LOGIN);
OrderDTO orderDTO = new OrderFactory.Hybrid(MerchantType.PPBL_NB_PCF, theme, user)
        .setTXN_AMOUNT("10").build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.tabNetBanking().click();
cashierPage.dropdownNB().selectByValue("ICICI");
cashierPage.buttonPGPayNow().click();
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("NB").validateGatewayName("ICICI")
        .validateStatus("TXN_SUCCESS").assertAll();
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateGatewayName(Gateway.ICICI.toString())
         .validateBankName(Bank.ICICINB.toString())
         .validatePaymentMode("NB").AssertAll();
```

### NB constants and validation reference

| Concern | Constant / value |
|---------|-----------------|
| `setBankName()` arg (standard NB) | `"ICICI Bank"` (with space) — `"ICICI"` also accepted |
| `dropdownNB().selectByValue()` arg (PCF) | `"ICICI"` (no space) |
| TxnStatus gateway | `Constants.Gateway.ICICI.toString()` |
| TxnStatus bank name | `Constants.Bank.ICICINB.toString()` |
| ResponsePage gateway | `"ICICI"` string literal — NOT `Gateway.ICICI.toString()` |
| Payment mode (ResponsePage / TxnStatus) | `"NB"` |
| Payment mode (ProcessTxnV1) | `"NET_BANKING"` |

---

## 4. `PaymentDTO` — correct setter names (CRITICAL)

`PaymentDTO` does **not** have `setCardNumber`, `setExpiryMonth`, `setExpiryYear`, or `setCardCVV`.  
Using these will cause a compile error. Use the table below:

| Purpose | ✅ Correct setter | ❌ Wrong (compile error) |
|---|---|---|
| Credit card number | `setCreditCardNumber(String)` | `setCardNumber`, `setCardNo` |
| Debit card number | `setDebitCardNumber(String)` | `setCardNumber`, `setCardNo` |
| Expiry month | `setExpMonth(String)` | `setExpiryMonth` |
| Expiry year | `setExpYear(String)` | `setExpiryYear` |
| CVV | `setCvvNumber(String)` | `setCardCVV`, `setCardCvv`, `setCvv` |

**Known constants** (use these instead of hardcoding card numbers):

```java
PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD  // "4718650100010336"
PaymentDTO.EXP_MONTH                         // "10"
PaymentDTO.EXP_YEAR                          // "2035"
```

**Full explicit card setup pattern:**

```java
PaymentDTO paymentDTO = new PaymentDTO();
paymentDTO.setCreditCardNumber(PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD);
paymentDTO.setExpMonth(PaymentDTO.EXP_MONTH);
paymentDTO.setExpYear(PaymentDTO.EXP_YEAR);
paymentDTO.setCvvNumber("123");
cashierPage.payBy(Constants.PayMode.CC, paymentDTO);
```

**`OrderDTO` / `OrderFactory` note:**  
- `setExtendInfo(String)` takes a plain `String` — do **not** pass a `Map` or `HashMap`.  
- For merchant-unique reference / invoice number: `.setMERC_UNQ_REF(invoiceNo)` on the builder.  
- There is no `setInvoiceNo()` method.

---

## 5. Merchant-status: `GetPaymentStatus`

- API wrapper: `com.paytm.api.GetPaymentStatus` with `GetPaymentStatusDTO.Builder(...)`.
- Rest Assured `Response` — use **`JsonPath`**, not service DTOs, unless you have proven dependencies.

**Typical JSON paths** (verify against a real response in your env):

- `body.resultInfo.resultStatus`
- `body.resultInfo.resultMsg`
- `body.orderId`, `body.mid`, `body.txnAmount`, `body.txnId`, `body.createTime`, etc.

**Do not** mix this with **TxnStatus** response shape in the same assertions without checking both payloads.

**Error / negative test response patterns:**

For invalid MID, non-existent order, or bad input — `GetPaymentStatus` returns HTTP 200 with a failure body:

```java
// Generate a guaranteed non-existent orderId
String nonExistentOrderId = "NONEXISTENT_" + System.currentTimeMillis();

GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
        nonExistentOrderId, Constants.MerchantType.PGOnly).build();
Response response = new GetPaymentStatus(dto).execute();
JsonPath jsonPath = response.jsonPath();

// Negative assertions
softly.assertThat(jsonPath.getString("body.resultInfo.resultStatus"))
      .as("resultStatus").isEqualToIgnoringCase("F");
softly.assertThat(jsonPath.getString("body.resultInfo.resultCode"))
      .as("resultCode must be non-null").isNotNull();
softly.assertAll();  // MANDATORY — without this no assertion ever throws
```

Common `resultCode` values for failures (verify in your env):
- `"4004"` — transaction / order not found
- `"1000"` — invalid or unauthorized merchant

Do **not** assert a specific resultCode unless you have verified it against a real response — use `isNotNull()` if uncertain.

---

## 5. Assertions and reporting

- Prefer **AssertJ** `SoftAssertions` for multiple checks; call `assertAll()`.
- Logging: `com.paytm.framework.reporting.Reporter.report.info|warn|error(...)` — not a different `SoftAssertion` API.

---

## 6. TestNG: `MerchantType` method parameters

- If the test method takes `Constants.MerchantType merchant`, you **must** supply a **`@DataProvider`** (or suite-level parameters), and the **suite XML** must match.
- If the suite only lists the method name with no provider, use a **fixed** merchant inside the test, e.g. `Constants.MerchantType.PGOnly`, and **no** `merchant` parameter.

---

## 7. Config-driven tests (pending txn, MCC, etc.)

When using `PropertyUtil.getInstance().getValue("some.key")`:

- Document required keys in the test comment or team wiki.
- Use `getValue(key, default)` where a safe default exists, or **AssertJ** `assertThat(value).isNotBlank()` early so failures are clear.

---

## 8. Auto-commit, push, and PR behaviour

When `run --full` (or `scaffold --write`) succeeds the compile gate, the scaffold agent **automatically**:

1. `git add` → `git commit` → `git push origin <ticket>-branch`
2. Creates a Bitbucket PR via the REST API (requires `BITBUCKET_USERNAME` + `BITBUCKET_APP_PASSWORD` in `.env`)

**No manual step is needed** when compile passes.  
If compile fails after all repair attempts, the push and PR are skipped and `pr_error` is set in the scaffold artifact — fix the compile errors and rerun, or run `scaffold --write` directly after fixing.

---

## 9. Definition of done (before calling generation “complete”)

From `pgp_automation` module:

```bash
mvn -q test-compile
```

Must succeed for new/changed test classes. Fix compile errors in the same pass; do not hand off broken Java to humans.

---

## 9. Quick reference classes

| Concern        | Typical types / packages |
|----------------|---------------------------|
| Order          | `com.paytm.dto.OrderDTO`, `com.paytm.dto.OrderFactory` |
| Payment UI     | `com.paytm.pages.CheckoutPage`, `CashierPageFactory`, `CashierPage`, `ResponsePage` |
| Card data      | `com.paytm.dto.PaymentDTO` (constants + setters) |
| PG txn status  | `com.paytm.api.TxnStatus` |
| Merchant status| `com.paytm.api.GetPaymentStatus`, `GetPaymentStatusDTO` |
| Base test      | `com.paytm.base.test.PGPBaseTest`, `Label`, `userManager` |

---

## 10. How QACopilot uses this cookbook

These pieces live under `QACopilot/platform/qacopilot/` — you do not need them to **read** this doc manually every time; the product wires them in.

| Piece | Role |
|-------|------|
| `core/context_loader.py` | Loads **`docs/PG_MerchantStatus_TestCookbook.md` first** in the priority context stack so it survives downstream truncation of the big concatenated blob. |
| `load_cookbook()` | Returns the cookbook text verbatim for prompts that need the **full** file (not truncated). |
| `agents/context_test_agent.py` | Injects the cookbook at the **top** of the context-test prompt; adds **Allowed / Forbidden symbols** fields per test case; appends a fixed **Generation constraints** block at the end of the report template. |
| `agents/test_impl_agent.py` | Injects the cookbook as **highest-priority** rules; rejects obvious hallucinations (`executePaymentFlow`, `validateResponse(`, `.getCreditCard(`, `ms.pgp.model`, etc.); supports a **repair pass** with Maven compiler output when compile fails. |
| `agents/scaffold_agent.py` | After `--write`, runs **`mvn -q test-compile`** in `pgp_automation` (unless `--no-compile-gate`); optional repair loop; blocks PR on compile failure. |
| `core/compile_gate.py` | Thin wrapper around `mvn -q test-compile` (timeout, tail capture for repair prompts). |
| `core/metrics.py` + `commands/metrics_cmd.py` | Appends one CSV row per successful **`scaffold --write`** (CLI or **ScaffoldWorker** after **`run --full`**) to **`QACopilot/outputs/metrics.csv`**; `python main.py metrics show` prints recent rows and aggregates. |
| **`python main.py run …`** + **`POST /workflow`** | With **`serve`** + **`workers start`**, **`--full`** runs scaffold on workers. **`--max-repair-attempts`** / **`--no-compile-gate`** (or JSON **`max_repair_attempts`**, **`compile_gate_enabled`**) propagate through Kafka **`metadata`** into **`ScaffoldAgent`** — same semantics as CLI scaffold. **`run --direct`** does not run scaffold. |

**Human workflow:** skim this file once, then rely on `qa plan --full` + `scaffold` (or **`run --full`** via orchestrator) to carry the same rules into generated MD and Java. With **`python main.py serve`**, open **`http://127.0.0.1:8000/ui`** for the light-theme orchestrator dashboard — **Runs** lists failures with an inline error preview (full text on hover or in the detail panel).

---

*Keep this file short. For full framework narrative, use monorepo `PROJECT_CONTEXT.md` and `CLAUDE.md`.*

---

## VALIDATION CHECKLIST
<!-- QACopilot reads this section verbatim into the generation constraints prompt -->
- [ ] Every test calling `GetPaymentStatus` MUST assert `body.resultInfo.resultStatus` — not root-level `STATUS` (that belongs to TxnStatus)
- [ ] Every test calling `TxnStatus` MUST assert root-level `STATUS` and `ORDERID` — not nested under `body`
- [ ] Never mix `TxnStatus` and `GetPaymentStatus` assertion shapes in the same method
- [ ] `GetPaymentStatusDTO` MUST use 2-param `Builder(orderId, merchant)` — never `getAggrMid()`
- [ ] `SoftAssertions` (plural, AssertJ) — never `SoftAssertion` (singular, compile error)
- [ ] `softly.assertAll()` MUST be called after all `softly.assertThat(...)` calls — omitting it means no assertion ever throws and the test is a fake green (MISSING_ASSERT_ALL validator will block generation)
- [ ] PaymentDTO setters: `setCreditCardNumber` / `setDebitCardNumber` / `setExpMonth` / `setExpYear` / `setCvvNumber` — never `setCardNumber`, `setCardNo`, `setCardCVV`, etc.
- [ ] `Reporter.report.info(...)` at every logical step — never `System.out.println()`
- [ ] `txnStatus.executeUntilNotPending()` before any status assertion — never `Thread.sleep()`
- [ ] **NB standard:** `payBy(PayMode.NB, new PaymentDTO().setBankName("ICICI Bank"))` — full bank name with space
- [ ] **NB PCF:** `tabNetBanking().click()` + `dropdownNB().selectByValue("ICICI")` + `buttonPGPayNow().click()` — never `payBy(PayMode.NB, ...)` with PCF merchant
- [ ] **NB MerchantType:** `PGOnly` for standard NB; `PPBL_NB_PCF` (+ `OrderFactory.Hybrid`) for PCF ICICI NB; `NETBANK_PCF` for generic PCF NB
- [ ] ResponsePage: `validateGatewayName("ICICI")` is a string literal — `Gateway.ICICI.toString()` is for TxnStatus only
