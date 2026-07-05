---
name: ui-checkoutjs-skill
description: "UI Jira component — CheckoutJS full test suite identity, 30 test classes, 3 architectures, 5 themes; skill_key=UI; suite XML=checkoutjs_revamp.xml; skill files complete 2026-05-24"
metadata: 
  node_type: memory
  type: project
  originSessionId: 71f8a10f-5561-412a-883f-0f51633fb94a
---

## CheckoutJS (UI) Skill — Identity

**Jira component:** `UI`
**skill_key:** `UI`
**services.yaml entry:** `ui` (skill_key: UI, jenkinsmcp_service: checkoutjs)
**Repo:** `git@bitbucket.org:ppslteam/checkoutjs.git` → `~/pgRepos/checkoutjs`
**Base branch:** `revamp_UI`

## Suite XML
`pgp_automation/testsuite/Passed_Suites/checkoutjs_revamp.xml` — 30 test classes

## Architectures (3)
1. **Preact revamp** (`checkoutjs_web_revamp`) — default; `scripts.Native.checkoutjs.*`
2. **Legacy JS on enhanced/redirection** (`checkoutjs_web`) — `scripts.UI.*`, `scripts.JSCheckout.*`
3. **Element JS** (`element_js`) — `scripts.Native.checkoutjs.UiSanityElementJs`, `CheckoutJsMerchantElement`

## Themes (5)
`checkoutjs_web_revamp` | `checkoutjs_web` | `checkoutjs_mobile` | `element_js` | `native`

## Key Test Packages (30 classes)
- `scripts.Native.checkoutjs.*` — 10 classes (CheckoutJsTests, CheckoutJsEMITests, CheckoutJsEMINewFlowTest, CheckoutJsICB, CheckoutJsMerchantElement, CheckoutJsUPIIntent, UISanityCheckoutJS, UISanityJSonRedirection, UiSanityElementJs, MaestroCardCheckout, AllInOneNegativePreference)
- `scripts.Autologin.*` — AutoLogin, AutoLoginCheckoutJS
- `scripts.GuestCheckout.*` — GuestCheckoutNative, GuestCheckoutUI
- `scripts.UI.*` — UITests, EnhancedUITests, RedirectionNewWindow, redirectionalflowP0NewCases
- `scripts.JSCheckout.*` — CheckoutJSonEnhanced
- `scripts.merchantStatus.*` — CheckoutJSmerchantStatusTests
- `scripts.api.PromoAndEmiSubvention.*` — OfferDiscoveryChecksumTest
- `scripts.api.UPI.UPItransactionPG2`
- `scripts.SubscriptionBlinkCheckout`, `scripts.PGOnly`, `scripts.PayViaNotification`
- `scripts.checkoutJSPostpaidAddNPay`, `scripts.BankTransferCheckoutTest`, etc.

## Skill Files (complete 2026-05-24)
- `skills/services/UI/cookbook.md` — 9 compile-safe patterns
- `skills/services/UI/flows.md` — 10 payment flows  
- `skills/services/UI/forbidden-tokens.yaml` — VOID chained wait pattern
- `skills/services/UI/java-api-index.yaml` — all 30 test classes + API/page/helper classes

## Critical Pattern
- CheckoutJS page object: `CheckoutJsCheckoutPage` (NOT `CashierPage`)
- Base class: `CheckoutJsBase extends PGPBaseTest` (has `checkoutPage` field)
- Element JS: requires `driver.switchTo().frame("paytmIframe")` before interacting
- `waitUntilClickable()` and `waitUntilLoads()` return void — CANNOT be chained

## JenkinsMCP note
`jenkinsmcp_service: checkoutjs` in services.yaml — prevents fuzzy match to `merchant-pgpui`

## ES Indexed
2026-05-24: 14 cookbook + 12 flow + 458 java_api + 710 example chunks
