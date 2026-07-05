# UI (CheckoutJS) — Payment Flows

**Service:** `ui` (CheckoutJS revamp)

---

## Architecture Position: Where CheckoutJS Sits

```
User Browser
     │
     ▼
[CheckoutJS UI]  ← UI tests validate THIS layer (page load, element interaction, flow completion)
     │   (internal API calls: showPaymentPage, processTransaction, InitTxn, FetchPayOptions)
     ▼
[Theia APIs] → [Acquiring] → [Payments] → [Router] → [Insta] → Bank
                                                                    │
                                          Bank Callback ────────────┘
     ▲
     └── ResponsePage ← final result shown to user
```

**CheckoutJS is the browser-facing payment UI** that wraps Theia's APIs.
UI tests validate the INTERACTION layer: does checkout load, can the user select a payment mode, are options correctly shown, does the redirect/response page appear after payment.

**Two distinct checkout architectures — use the correct page object for each:**

| Architecture | URL pattern | Page Object | When used |
|---|---|---|---|
| **CheckoutJS (Preact/Revamp)** | `/theia/api/v1/showPaymentPage?txnToken=...` | `CheckoutJsCheckoutPage` | `checkoutjs_web_revamp`, `element_js`, `native` themes |
| **Theia Redirection** | `/theia/api/v1/processTransaction` → redirect | `CashierPage` | `checkoutjs_web`, redirectional suites |

**Critical:** NEVER use `CashierPage` for CheckoutJS revamp tests. NEVER use `CheckoutJsCheckoutPage` for redirection tests. Wrong page object → NoSuchElementException at runtime.

**Test implication:**
- UI tests prove the checkout UI works end-to-end from the USER's perspective
- Backend correctness (TxnStatus, GetPaymentStatus) should be secondary assertions — the primary assertion is what the ResponsePage shows
- iFrame flows require explicit `driver.switchTo().frame("paytmIframe")` before any interaction and `driver.switchTo().defaultContent()` after

<!-- TODO: Replace the placeholder sequence diagram below with exact UI transaction flow once provided.
     Expected: User → CheckoutJS → Theia InitTxn → Payment options → User selects → ProcessTxnV1 → Bank redirect → Bank callback → ResponsePage result -->

---

## E2E Transaction Journey: User Checkout → Payment Result

### Step-by-Step with API + Page Object Mapping

```
STEP 1  Get Authenticated User (SSO token for CheckoutJS)
        Util      : userManager.getForWrite(PGPBaseTest.Label.BASIC)
                    OR Label.PG2POSTPAIDUSER / Label.UPIPUSHPG2USER etc. (match merchant type)
        Output    : User object → user.ssoToken()
        Assert    : user is non-null; ssoToken is non-null

STEP 2  InitiateTransaction (creates txnToken + checkout session)
        API class : com.paytm.api.Theia.InitTxn  (via InitTxnDTO.Builder)
        Method    : InitTxn.executeInitTxn(initTxnDTO).getBody().getTxnToken()
        Input     : user.ssoToken(), Constants.MerchantType.*, txnAmount
        Output    : txnToken  ← used in checkout URL AND TxnStatus poll
        Assert    : txnToken non-null, non-empty
        Note      : expires in 15 min — generate per @Test method, NEVER in @BeforeClass

STEP 3  Open CheckoutJS in Browser (navigate to checkout page)

        PATH A — CheckoutJS Revamp (standard):
          String url = LocalConfig.PGP_HOST + "/theia/api/v1/showPaymentPage?mid=" + mid
                     + "&txnToken=" + txnToken;
          DriverManager.getDriver().get(url);
          new CheckoutJsCheckoutPage().waitForCheckoutToLoad();  ← MANDATORY before any interaction

        PATH B — Element JS (iFrame embedded):
          DriverManager.getDriver().get(merchantPageUrl);
          driver.switchTo().frame("paytmIframe");
          new CheckoutJsCheckoutPage().waitForCheckoutToLoad();
          // After payment:
          driver.switchTo().defaultContent();

        PATH C — Autologin (pre-authenticated, no login screen):
          // CreateToken API first, then:
          DriverManager.getDriver().get(processTransactionUrl + "?token=" + token);

STEP 4  Select Payment Mode + Enter Details

        UPI:    checkoutPage.selectUPI()
                checkoutPage.enterVpa("user@paytm")
                checkoutPage.clickPay()

        Card:   checkoutPage.selectCard()
                checkoutPage.enterCardDetails(cardNumber, expMonth, expYear, cvv)
                checkoutPage.clickPay()

        NB:     checkoutPage.selectNetBanking()
                checkoutPage.selectBank("ICICI")
                checkoutPage.clickPay()

        Wallet: checkoutPage.selectWallet()
                checkoutPage.clickPay()
                // OTP handling if required

STEP 5  Handle Post-Payment Result (two variants)

        VARIANT A — ResponsePage (redirect flow):
          ResponsePage responsePage = new ResponsePage(DriverManager.getDriver());
          assertThat(responsePage.getTransactionStatus()).isEqualTo("TXN_SUCCESS");
          // ResponsePage = final merchant page after bank redirect completes

        VARIANT B — TxnStatus API poll (async UPI / mandate):
          TxnStatus txnStatus = new TxnStatus(mid, orderId);
          txnStatus.executeUntilNotPending();
          txnStatus.validateStatus("TXN_SUCCESS").AssertAll();
```

### Data Flow: What Gets Passed Between Steps

```
user.ssoToken()
    └─► InitTxn(ssoToken, merchantType, txnAmount) → txnToken
                                                          └─► checkout URL (mid + txnToken)
                                                          └─► CheckoutJsCheckoutPage interaction
                                                          └─► TxnStatus(orderId, txnToken) ← poll
```

### What to Assert at Each Layer

| Layer | What to Assert | How |
|-------|---------------|-----|
| Page load | Checkout renders without error | `checkoutPage.waitForCheckoutToLoad()` |
| Payment options | Correct modes visible for merchant | `checkoutPage.isPaymentModeVisible("UPI")` |
| After payment | ResponsePage shows TXN_SUCCESS | `responsePage.getTransactionStatus()` |
| Async confirmation | TxnStatus STATUS == "TXN_SUCCESS" | `TxnStatus.executeUntilNotPending()` |
| iFrame | Frame switches happen in correct order | `driver.switchTo().frame()` / `defaultContent()` |

---

## Test Scenario Templates

### Template A: Standard CheckoutJS — UPI Pay (Revamp)
```java
@Parameters({"theme"})
@Test(description = "UPI success txn via CheckoutJS")
public void upiSuccessTxn(@Optional("checkoutjs_web_revamp") String theme) throws Exception {
    // Step 1: user + txnToken
    User user = userManager.getForWrite(Label.BASIC);
    InitTxnDTO dto = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.PGOnly)
        .setTxnValue("1.00").build();
    String txnToken = InitTxn.executeInitTxn(dto).getBody().getTxnToken();
    String mid = dto.getBody().getMid();

    // Step 2: open checkout
    DriverManager.getDriver().get(
        LocalConfig.PGP_HOST + "/theia/api/v1/showPaymentPage?mid=" + mid + "&txnToken=" + txnToken
    );

    // Step 3: interact
    CheckoutJsCheckoutPage page = new CheckoutJsCheckoutPage();
    page.waitForCheckoutToLoad();
    page.selectUPI();
    page.enterVpa("user@paytm");
    page.clickPay();

    // Step 4: assert
    assertThat(new ResponsePage(DriverManager.getDriver()).getTransactionStatus())
        .isEqualTo("TXN_SUCCESS");
}
```

### Template B: Element JS (iFrame embedded)
```java
@Test
public void elementJsSuccessTxn() throws Exception {
    // open merchant page with embedded CheckoutJS
    DriverManager.getDriver().get(merchantEmbedUrl);

    // switch into iFrame
    WebDriverWait wait = new WebDriverWait(DriverManager.getDriver(), 15);
    wait.until(ExpectedConditions.frameToBeAvailableAndSwitchToIt("paytmIframe"));

    CheckoutJsCheckoutPage page = new CheckoutJsCheckoutPage();
    page.waitForCheckoutToLoad();
    page.selectCard();
    page.enterCardDetails(cardNumber, "12", "25", "123");
    page.clickPay();

    // switch back to merchant page for result
    DriverManager.getDriver().switchTo().defaultContent();
    assertThat(new ResponsePage(DriverManager.getDriver()).getTransactionStatus())
        .isEqualTo("TXN_SUCCESS");
}
```

### Template C: Redirection (CashierPage — NOT CheckoutJsCheckoutPage)
```java
@Test
public void nbSuccessTxnRedirection() throws Exception {
    // initTxn via API
    String txnToken = new InitTxn()
        .buildRequest(mid, orderId, "1.00", custId, callbackUrl)
        .executeAndGetTxnToken();

    // processTransaction → Theia redirects to CashierPage
    new ProcessTransactionV1()
        .setTxnToken(txnToken)
        .setPaymentMode("NET_BANKING")
        .setChannelCode(Constants.Bank.ICICI.toString())
        .execute();

    // CashierPage handles the bank redirect (NOT CheckoutJsCheckoutPage)
    CashierPage cashier = CashierPageFactory.getCashierPage("checkoutjs_web");
    PaymentDTO paymentDTO = new PaymentDTO();
    paymentDTO.setBankName("ICICI");
    cashier.payBy(Constants.PayMode.NB, paymentDTO);
    new ResponsePage(DriverManager.getDriver()).waitUntilLoads();

    TxnStatus txnStatus = new TxnStatus(mid, orderId);
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS").AssertAll();
}
```

### Template D: UPI Intent (deep-link + app callback simulation)
```java
@Test
public void upiIntentSuccess() throws Exception {
    String txnToken = /* initTxn */ ...;

    CheckoutJsCheckoutPage page = new CheckoutJsCheckoutPage();
    page.waitForCheckoutToLoad();
    page.selectUPIIntent();
    // deep-link generated: upi://pay?...

    // simulate app callback (replaces actual UPI app)
    PGPHelpers.generateUpiIntentPayRequest(orderId, mid, "TXN_SUCCESS");

    // poll
    TxnStatus txnStatus = new TxnStatus(mid, orderId);
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS")
             .validatePaymentMode("UPI")
             .AssertAll();
}
```

### Template E: txnToken Anti-Pattern Guard
```java
// WRONG — shared token expires after 15 minutes → last test methods in class will fail
@BeforeClass
public void setup() {
    this.txnToken = InitTxn.executeInitTxn(dto).getBody().getTxnToken();  // ← WRONG
}

// CORRECT — fresh token per @Test method
@Test
public void testPayment() throws Exception {
    String txnToken = InitTxn.executeInitTxn(dto).getBody().getTxnToken();
    // use txnToken only within this method scope
}
```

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
