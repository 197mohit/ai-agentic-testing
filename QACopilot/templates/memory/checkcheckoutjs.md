---
service: ui
last_updated: 2026-05-24
version: 1.0
---

## Known Good Patterns
<!-- Things that work and should be reused -->

- **CheckoutJsBase pattern**: All CheckoutJS test classes extend `CheckoutJsBase extends PGPBaseTest`. The base class has `public final CheckoutJsCheckoutPage checkoutPage = new CheckoutJsCheckoutPage()` — use `checkoutPage` field directly, no need to instantiate.

- **Theme via @Parameters**: Use `@Parameters({"theme"}) @Test public void testName(@Optional("checkoutjs_web_revamp") String theme)` — theme is injected by TestNG XML suite. Default is `checkoutjs_web_revamp`.

- **InitTxn → CheckoutJS flow**: `InitTxnDTO.Builder(user.ssoToken(), merchantType).setTxnValue(amount).build()` → `InitTxn.executeInitTxn(dto)` → open `/theia/api/v1/showPaymentPage?mid=...&txnToken=...` in driver.

- **Autologin flow**: `CreateToken(user.ssoToken(), mid, amount).execute()` → open `/theia/api/v1/processTransaction?token=...` — user lands directly on payment options.

- **Element JS iFrame**: `driver.switchTo().frame("paytmIframe")` before any `checkoutPage` interaction; `driver.switchTo().defaultContent()` after.

- **waitUntilClickable() usage**: ALWAYS call as standalone statement, then call action in separate statement:
  ```java
  checkoutPage.tabUPI().waitUntilClickable();
  checkoutPage.tabUPI().click();
  ```

## Known Bad Patterns
<!-- Things that fail at compile or runtime — learned from actual runs -->

- **Wrong page object**: Using `CashierPage` for CheckoutJS tests will fail — CheckoutJS uses `CheckoutJsCheckoutPage`. `CashierPage` is for Theia redirection pages only.

- **Chaining void methods**: `checkoutPage.tabUPI().waitUntilClickable().click()` — COMPILE ERROR. `waitUntilClickable()` and `waitUntilLoads()` return `void`; they cannot be chained. Always 2 statements.

- **Missing iFrame switch for Element JS**: Forgetting `driver.switchTo().frame("paytmIframe")` before interacting with Element JS checkout causes `NoSuchElementException`.

- **localhost in Vite proxy**: Vite proxy targets must use `127.0.0.1`, not `localhost` — macOS resolves `localhost` to `::1` (IPv6) while FastAPI binds IPv4, causing `ECONNREFUSED`.

## Themes
- `checkoutjs_web_revamp` — default (Preact revamp, most tests)
- `checkoutjs_web` — legacy JS on enhanced/redirection
- `checkoutjs_mobile` — mobile-optimized
- `element_js` — merchant-embedded iFrame
- `native` — native SDK (no browser UI)

## Suite XML
`pgp_automation/testsuite/Passed_Suites/checkoutjs_revamp.xml` (30 test classes)

## Ticket History
(New service — no ticket history yet)
