# UI (CheckoutJS) — Payment Flows

**Service:** `ui` (CheckoutJS revamp)

---

## Flow 1: Standard CheckoutJS Authenticated Flow

```
Test → InitTxn(user.ssoToken(), merchant, amount)
     → Open /theia/api/v1/showPaymentPage?mid=...&txnToken=...
     → CheckoutJsCheckoutPage.waitForCheckoutToLoad()
     → Select payment method (UPI / Card / NB / Wallet)
     → Enter payment details
     → Click Pay
     → ResponsePage / TxnStatus poll
     → Assert: TXN_SUCCESS
```

**Page objects:** `CheckoutJsCheckoutPage`, `ResponsePage`
**Suite:** `checkoutjs_revamp.xml`

---

## Flow 2: Autologin Flow (pre-authenticated token)

```
Test → CreateToken API (user.ssoToken(), mid, txnAmount)
     → Open /theia/api/v1/processTransaction?token=...
     → User lands directly on payment options (no login required)
     → Select payment → Pay
     → ResponsePage / TxnStatus
```

**Test classes:** `scripts.Autologin.AutoLogin`, `AutoLoginCheckoutJS`

---

## Flow 3: Guest Checkout (no login)

```
Test → Open checkout URL without ssoToken (guest session)
     → GuestCheckout page: enter mobile + OTP
     → Select payment → Pay
     → ResponsePage / TxnStatus
```

**Variants:**
- `GuestCheckoutNative` — native JS SDK flow
- `GuestCheckoutUI` — full CheckoutJS UI flow

---

## Flow 4: Element JS / Merchant-Embedded iFrame

```
Test → MerchantConfig + UserDetail built
     → Merchant page with embedded CheckoutJS iFrame
     → driver.switchTo().frame("paytmIframe")
     → Interact with CheckoutJsCheckoutPage inside iFrame
     → driver.switchTo().defaultContent()
     → Validate result on merchant's response page
```

**Test classes:** `CheckoutJsMerchantElement`, `UiSanityElementJs`

---

## Flow 5: Redirection / JS on Enhanced

```
Test → InitTxn → processTransaction (API)
     → Response is a redirect (302 or HTML form)
     → CashierPage (Theia redirection page) handles bank redirect
     → DirectBankOTPPage (for NB OTP)
     → ResponsePage / TxnStatus
```

**Test classes:** `UISanityJSonRedirection`, `scripts.UI.RedirectionNewWindow`, `scripts.UI.redirectionalflowP0NewCases`

---

## Flow 6: EMI Flow

```
Test → InitTxn (amount ≥ EMI threshold)
     → CheckoutJsCheckoutPage.selectCardPayment()
     → Enter card details
     → Enable EMI toggle
     → Select EMI tenure (3/6/9/12 months)
     → Click Pay → CashierPage (bank redirect)
     → DirectBankOTPPage → ResponsePage
     → Assert: TXN_SUCCESS, txnType=EMI
```

**Test classes:** `CheckoutJsEMITests`, `CheckoutJsEMINewFlowTest`
**Related:** `scripts.DisplayNameOnCheckout.CorrectingEmiAndBankMandate`

---

## Flow 7: UPI Intent (deep-link)

```
Test → InitTxn
     → CheckoutJsCheckoutPage.selectUPIIntent()
     → Intent deep-link generated (upi://pay?...)
     → Simulate app callback (via PGPHelpers.generateUpiIntentPayRequest)
     → TxnStatus.executeUntilNotPending()
     → Assert: TXN_SUCCESS, paymentMode=UPI
```

**Test classes:** `CheckoutJsUPIIntent`, `scripts.Native.checkoutjs.CheckoutJsUPIIntent`

---

## Flow 8: Postpaid + AddNPay

```
Test → userManager.getForWrite(Label.PG2POSTPAIDUSER)
     → InitTxn (AddnPay merchant)
     → CheckoutJS → Select Postpaid
     → Complete Postpaid payment
     → TxnStatus → Assert TXN_SUCCESS, paymentMode=BALANCE
```

**Test classes:** `checkoutJSPostpaidAddNPay`, `UISanityCheckoutJS.ppbblSuccessTxn`

---

## Flow 9: Bank Mandate (Subscription)

```
Test → InitTxn (subscription merchant)
     → CheckoutJS → Select bank mandate option
     → BankMandatePage / BankMandateRevampPage
     → Authorize mandate
     → SubsMandateCallback simulates bank callback
     → TxnStatus → Assert: mandate active
```

**Test classes:** `scripts.SubscriptionBlinkCheckout`

---

## Flow 10: CheckoutJS Merchant Status

```
Test → API call: GET merchant status endpoint
     → Assert merchant feature flags (enabled/disabled)
     → No UI interaction required
```

**Test classes:** `scripts.merchantStatus.CheckoutJSmerchantStatusTests`

---

## Theme → URL Mapping

| Theme | CheckoutJS mode |
|-------|----------------|
| `checkoutjs_web_revamp` | Preact revamp UI (default) |
| `checkoutjs_web` | Legacy JS on enhanced/redirection |
| `checkoutjs_mobile` | Mobile-optimized CheckoutJS |
| `element_js` | Merchant-embedded Element JS |
| `native` | Native SDK (no browser UI) |

---

## Test Class → Flow Mapping

| Test Class | Flow |
|-----------|------|
| `UISanityCheckoutJS` | Flow 1 (PPBL success) + Flow 7 (UPI Intent) |
| `CheckoutJsTests` | Flow 1, 6, 8 (multi-payment-mode) |
| `AutoLoginCheckoutJS` | Flow 2 (Autologin) |
| `GuestCheckoutNative/UI` | Flow 3 (Guest) |
| `CheckoutJsMerchantElement`, `UiSanityElementJs` | Flow 4 (Element JS) |
| `UISanityJSonRedirection` | Flow 5 (Redirection) |
| `CheckoutJsEMITests`, `CheckoutJsEMINewFlowTest` | Flow 6 (EMI) |
| `CheckoutJsUPIIntent` | Flow 7 (UPI Intent) |
| `checkoutJSPostpaidAddNPay` | Flow 8 (Postpaid) |
| `scripts.SubscriptionBlinkCheckout` | Flow 9 (Subscription/Mandate) |
| `CheckoutJSmerchantStatusTests` | Flow 10 (Merchant status API) |
