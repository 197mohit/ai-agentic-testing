# UI (CheckoutJS) — Test Cookbook

**Service:** `ui` (CheckoutJS — Paytm PG checkout frontend)
**Skill key:** `UI`
**Scope:** CheckoutJS UI (revamp/preact), Native JS, Redirection, EMI, UPI Intent,
Autologin, Guest Checkout, Merchant Element, Postpaid, Saved Cards, Subscription.

**Suite XML:** `pgp_automation/testsuite/Passed_Suites/checkoutjs_revamp.xml`
**Themes:** `checkoutjs_web_revamp`, `checkoutjs_web`, `checkoutjs_mobile`, `element_js`, `native`

---

## COMPILE-SAFE API PATTERNS

### CheckoutJS — Standard UI flow (InitTxn → CheckoutJsCheckoutPage)

```java
// STEP 1: Init transaction
User user = userManager.getForWrite(PGPBaseTest.Label.PG2POSTPAIDUSER);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.AddnPay)
    .setTxnValue("2")
    .build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();

// STEP 2: Open CheckoutJS URL in browser
String checkoutUrl = LocalConfig.PGP_HOST + "/theia/api/v1/showPaymentPage?mid="
    + initTxnDTO.getBody().getMid() + "&txnToken=" + txnToken;
DriverManager.getDriver().get(checkoutUrl);

// STEP 3: Interact via CheckoutJsCheckoutPage
CheckoutJsCheckoutPage checkoutPage = new CheckoutJsCheckoutPage();
checkoutPage.waitForCheckoutToLoad();
checkoutPage.selectUPI();
checkoutPage.enterVpa("user@paytm");
checkoutPage.clickPay();

// STEP 4: Handle response page
ResponsePage responsePage = new ResponsePage(DriverManager.getDriver());
Assertions.assertThat(responsePage.getTransactionStatus()).isEqualTo("TXN_SUCCESS");
```

**Base class:** `CheckoutJsBase extends PGPBaseTest` (for checkoutjs tests)
**Page object:** `CheckoutJsCheckoutPage` (NOT `CashierPage` — different for CheckoutJS vs Theia)

---

### CheckoutJS — Parametrized theme via @Parameters

```java
@Parameters({"theme"})
@Test(description = "Successful txn using PPBL")
public void ppbblSuccessTxn(@Optional("checkoutjs_web_revamp") String theme) throws Exception {
    // theme is injected by TestNG XML <parameter name="theme" value="..."/>
    // Use theme to configure MerchantPGPUITheme if needed
}
```

**TestNG XML suites set `theme` parameter per test group.**

---

### CheckoutJS — UPI Intent flow

```java
// After InitTxn, fetch UPI options
FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).build();
FetchPaymentOption fetchPaymentOption = new FetchPaymentOption(mid, orderId, fetchPaymentOptionsDTO);
JsonPath opts = fetchPaymentOption.execute().jsonPath();

// UI flow — select UPI Intent tab
checkoutPage.selectUPIIntent();
checkoutPage.clickPay(); // triggers deep-link/intent flow
```

---

### CheckoutJS — EMI flow

```java
// InitTxn with EMI merchant
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.EMI_MERCHANT)
    .setTxnValue("5000")
    .build();

// On checkout page: select Card → enable EMI → pick plan
CheckoutJsCheckoutPage checkoutPage = new CheckoutJsCheckoutPage();
checkoutPage.selectCardPayment();
checkoutPage.enterCardDetails(cardNumber, expiry, cvv, cardHolder);
checkoutPage.enableEMI();
checkoutPage.selectEMITenure("3");
checkoutPage.clickPay();
```

---

### CheckoutJS — Autologin flow

```java
// Autologin uses CreateToken API to create a pre-authenticated session
CreateToken createToken = new CreateToken(user.ssoToken(), mid, txnAmount);
String token = createToken.execute().jsonPath().getString("token");

// Open autologin URL — user lands directly on payment options
String autologinUrl = LocalConfig.PGP_HOST + "/theia/api/v1/processTransaction?token=" + token;
DriverManager.getDriver().get(autologinUrl);
```

---

### CheckoutJS — Merchant Element / iFrame

```java
// Element JS uses CheckoutJS embedded as an iFrame
// Test configures MerchantConfig + UserDetail
MerchantConfig merchantConfig = new MerchantConfig.Builder(mid, txnAmount).build();
UserDetail userDetail = new UserDetail.Builder(user.ssoToken()).build();

// Driver must switch to iFrame before interacting with checkout elements
DriverManager.getDriver().switchTo().frame("paytmIframe");
CheckoutJsCheckoutPage checkoutPage = new CheckoutJsCheckoutPage();
// ... interact ...
DriverManager.getDriver().switchTo().defaultContent();
```

---

### ProcessTransactionV1 — API-backed UI flow (NB/Card backend)

```java
ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(txnToken)
    .setPaymentMode("NB")
    .setBankCode("HDFC")
    .build();
ProcessTransactionV1 processTxnV1 = new ProcessTransactionV1(processTxnV1Request);
Response response = processTxnV1.execute();
// Response is typically a redirect; follow to CashierPage or ResponsePage
```

---

### MerchantPGPUITheme — Theme API

```java
// Validates that a merchant has a specific CheckoutJS theme configured
MerchantPGPUITheme themeApi = new MerchantPGPUITheme(mid);
JsonPath themeJson = themeApi.execute().jsonPath();
Assertions.assertThat(themeJson.getString("body.theme")).isEqualTo("checkoutjs_web_revamp");
```

---

### Page Objects — CashierPage vs CheckoutJsCheckoutPage

| Scenario | Correct Page Object |
|----------|-------------------|
| CheckoutJS (revamp/preact/element) | `CheckoutJsCheckoutPage` |
| Theia redirection page | `CashierPage` (via `CashierPageFactory`) |
| Bank OTP page | `DirectBankOTPPage` |
| Bank mandate page | `BankMandatePage` / `BankMandateRevampPage` |
| Final result page | `ResponsePage` |

---

### WaitUntilClickable — VOID return, cannot be chained

```java
// WRONG — waitUntilClickable() returns void, chaining fails at compile
checkoutPage.tabUPI().waitUntilClickable().click();

// CORRECT:
checkoutPage.tabUPI().waitUntilClickable();
checkoutPage.tabUPI().click();
```

---

## TxnStatus — polling after UI payment

```java
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
         .validatePaymentMode("UPI")
         .AssertAll();
```

---

## LABEL REFERENCE

| Label | Usage |
|-------|-------|
| `PGPBaseTest.Label.PG2POSTPAIDUSER` | Postpaid / general user for CheckoutJS |
| `PGPBaseTest.Label.SAVEDCARDUSER` | User with saved cards |
| `PGPBaseTest.Label.WALLETUSER` | Wallet user for wallet-backed payments |

---

## VARIANT TABLE

| Variant | Test Class | Theme |
|---------|-----------|-------|
| PPBL success (revamp) | `UISanityCheckoutJS` | `checkoutjs_web_revamp` |
| JS on Enhanced/Redirection | `UISanityJSonRedirection` | `checkoutjs_web` |
| Element JS | `UiSanityElementJs` | `element_js` |
| EMI new flow | `CheckoutJsEMINewFlowTest` | `checkoutjs_web_revamp` |
| EMI standard | `CheckoutJsEMITests` | `checkoutjs_web_revamp` |
| ICB (Instant Credit Block) | `CheckoutJsICB` | `checkoutjs_web_revamp` |
| Merchant element | `CheckoutJsMerchantElement` | `element_js` |
| UPI Intent | `CheckoutJsUPIIntent` | `checkoutjs_web_revamp` |
| Maestro card | `MaestroCardCheckout` | `checkoutjs_web_revamp` |
| Autologin | `scripts.Autologin.AutoLogin` | `checkoutjs_web_revamp` |
| Guest checkout Native | `scripts.GuestCheckout.GuestCheckoutNative` | `native` |
| Guest checkout UI | `scripts.GuestCheckout.GuestCheckoutUI` | `checkoutjs_web_revamp` |
| PG-only merchant | `scripts.PGOnly` | `checkoutjs_web_revamp` |
| Postpaid + AddNPay | `checkoutJSPostpaidAddNPay` | `checkoutjs_web_revamp` |
| Promo + EMI subvention | `scripts.api.PromoAndEmiSubvention.OfferDiscoveryChecksumTest` | API only |
| Merchant status | `scripts.merchantStatus.CheckoutJSmerchantStatusTests` | API only |
