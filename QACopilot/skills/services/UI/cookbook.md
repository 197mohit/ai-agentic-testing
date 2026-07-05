# UI (CheckoutJS) — Test Cookbook

**Service:** `ui` (CheckoutJS — Paytm PG checkout frontend)
**Skill key:** `UI`
**Scope:** CheckoutJS UI (revamp/preact), Native JS, Redirection, EMI, UPI Intent,
Autologin, Guest Checkout, Merchant Element, Postpaid, Saved Cards, Subscription.

**Suite XML:** `pgp_automation/testsuite/Passed_Suites/checkoutjs_revamp.xml`
**Themes:** `checkoutjs_web_revamp`, `checkoutjs_web`, `checkoutjs_mobile`, `element_js`, `native`

**Architecture position:** CheckoutJS is the browser-facing UI layer wrapping Theia APIs.
UI tests validate the INTERACTION layer from the user's perspective: page load, payment mode selection, form submission, ResponsePage result.

**The #1 rule — page object must match checkout architecture:**
- CheckoutJS revamp flow: `checkoutPage.createCheckoutJsOrder(config)` → then `CashierPageFactory.getCashierPage(theme)` for interaction
- `CheckoutJsCheckoutPage` is used ONLY for `loadMerchantConfig` + `createCheckoutJsOrder` setup, NOT for payment interaction
- `CashierPage` (via `CashierPageFactory`) is where you call `payBy()`, `tabUPI()`, `checkBoxPPI()`, etc.
- Element JS (iFrame) → switch with `driver.switchTo().frame("paytmIframe")` before creating `CashierPage`
- Wrong page object = `NoSuchElementException` at runtime, not a compile error

**Other critical rules:**
- `txnToken` expires in 15 min — generate per `@Test` method, NEVER in `@BeforeClass`
- `@Parameters({"theme"})` + `@Optional` — theme injected by TestNG XML, not hardcoded
- iFrame (card details): always `driver.switchTo().defaultContent()` after iFrame interactions
- `cashierPage.waitUntilLoads()` after `createCheckoutJsOrder` and after tab switches
- `PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody())` — call after page loads to assert FPO was triggered
- `NativeHelpers.Validate_InitTxn(initTxnDTO)` — use this helper to execute InitTxn and get txnToken; NOT `InitTxn.executeInitTxn()`
- ResponsePage: `assertAll()` (lowercase) for ResponsePage, `AssertAll()` (uppercase) for TxnStatus

See `flows.md § E2E Transaction Journey` for full step-by-step and Templates A–E.

---

## COMPILE-SAFE API PATTERNS

### CheckoutJS — ACTUAL Standard Flow (the canonical pattern)

All CheckoutJS tests in `CheckoutJsTests`, `CheckoutJsEMITests`, `CheckoutJsUPIIntent` etc. use this pattern:

```java
// STEP 1: InitTxn (null SSO = guest, ssoToken = logged-in user)
Constants.MerchantType merchantType = Constants.MerchantType.NATIVE_HYBRID;
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType)
        .setTxnValue("2")
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO); // ← NOT InitTxn.executeInitTxn()

// STEP 2: Load merchant config and set token
CheckoutJsCheckoutPage checkoutPage = new CheckoutJsCheckoutPage(); // declare in class field
MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setToken(txnToken);                  // always set txnToken
// config.data.setTokenType("TXN_TOKEN");        // optional; for EMI subvention use ACCESS
checkoutPage.createCheckoutJsOrder(config);      // navigates browser to checkout page

// STEP 3: Get CashierPage (NOT CheckoutJsCheckoutPage) for payment interaction
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.waitUntilLoads();
PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody()); // assert FPO called

// STEP 4: Pay (use payBy shortcut or manual tab interactions)
cashierPage.payBy(Constants.PayMode.UPI);        // most common shortcut

// STEP 5: ResponsePage validation
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validateBankTxnId(Constants.ValidationType.NON_EMPTY)
        .validateCurrency("INR")
        .validateMid(initTxnDTO.getBody().getMid())
        .validateOrderId(initTxnDTO.getBody().getOrderId())
        .validatePaymentMode("UPI")
        .validateRespCode("01")
        .validateRespMsg("Txn Success")
        .validateStatus("TXN_SUCCESS")
        .validateTxnAmount(CommonHelpers.stringToDoubleWithTwoDigitAfterDecimalPoint(initTxnDTO.txnAmountFromBody()))
        .validateTxnDate(new Date())
        .validateTxnId(Constants.ValidationType.NON_EMPTY)
        .validateGatewayName(Constants.Gateway.PPBLC.toString())
        .validateCheckSum(merchantType.getKey())  // use merchantType.getKey() NOT mid directly
        .validateResponsePageParameters()
        .assertAll();                             // ← lowercase assertAll() for ResponsePage

// STEP 6: TxnStatus API validation
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
        .validatePaymentMode("UPI")
        .validateGatewayName(Constants.Gateway.PPBLC.toString())
        .validateStatusAPIParameters()
        .AssertAll();                             // ← uppercase AssertAll() for TxnStatus
```

**Field declaration in class** (NOT created in method):
```java
private final CheckoutJsCheckoutPage checkoutPage = new CheckoutJsCheckoutPage();
```

---

### CheckoutJS — Parametrized theme via @Parameters

```java
@Parameters({"theme"})
@Test(description = "Successful txn using UPI")
public void successUpiTxn(@Optional("checkoutjs_web_revamp") String theme) throws Exception {
    // theme is injected by TestNG XML; @Optional provides default
    // Common themes: "checkoutjs_web_revamp", "checkoutjs_wap_revamp", "checkoutjs_web", "checkoutjs_wap"
}
```

---

### UserDetail — Inject mobile number without SSO token

```java
// Used for guest checkout or mobile-number-based tests
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.EMI_DC_CC)
        .setMobile("8006006993")
        .build();
InitTxn initTxn = new InitTxn(initTxnDTO);
String txnToken = initTxn.execute().jsonPath().getString("body.txnToken");
MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
UserDetail userDetail = new UserDetail();            // ← no-arg constructor
userDetail.setMobileNumber("8006006993");           // ← setMobileNumber()
config.data.setToken(txnToken);
config.data.setUserDetail(userDetail);              // ← setUserDetail on config.data
checkoutPage.createCheckoutJsOrder(config);
```

---

### Autologin — loadMerchantConfigwithoutdeletingcookie

```java
// Autologin: user already has a session cookie; don't delete it
MerchantConfig config = checkoutPage.loadMerchantConfigwithoutdeletingcookie(initTxnDTO, theme);
config.data.setToken(txnToken);
checkoutPage.createCheckoutJsOrder(config);
// No login strip needed; user is already logged in
```

---

### EMI Subvention — AccessToken + EmiSubvention config

```java
// EMI subvention uses CreateToken → accessToken flow
User user = userManager.getForRead(Label.BASIC);
String refId = String.valueOf(CommonHelpers.getRandomWithSize(10)) + "10";
CreateToken createToken = new CreateToken(merchantType, user.ssoToken(), refId);
String accesstoken = createToken.execute().jsonPath().getString("body.accessToken");
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(accesstoken, merchantType)
        .setTxnValue("100")
        .build();

// Use checkoutjsEmiPage (EMI variant of CheckoutJsCheckoutPage)
CheckoutJsCheckoutPage checkoutjsEmiPage = new CheckoutJsCheckoutPage("emi");
MerchantConfig config = checkoutjsEmiPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setToken(accesstoken);
config.emiSubvention.setreferenceId(refId);        // ← REQUIRED for subvention
// Optional: config.data.setTokenType("ACCESS");
checkoutjsEmiPage.createCheckoutJsOrder(config);
```

---

### SimplifiedSubvention — Amount-based and Item-based

```java
// Amount-based:
SimplifiedSubvention simplifiedSubvention = new SimplifiedSubvention("1234", null, "10", null);
simplifiedSubvention.setselectPlanOnCashierPage(true);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType)
        .setTxnValue("20")
        .setSimplifiedSubvention(simplifiedSubvention)
        .build();

// Item-based:
List<SimplifiedSubvention.Item> items = new ArrayList<>();
SimplifiedSubvention.Item item = new SimplifiedSubvention.Item(
        "1", "321067334", "124197", null, "1", "20", "51", true, false, null);
items.add(item);
SimplifiedSubvention simplifiedSubvention = new SimplifiedSubvention("1234", null, items);
simplifiedSubvention.setselectPlanOnCashierPage(true);
```

---

### iFrame — Card entry in EMI / CC / DC flows

```java
// Enter card number inside iFrame
DriverManager.getDriver().switchTo().frame(cashierPage.ccdc_emiIframe());
cashierPage.textBoxCardNumber().clearAndType(paymentDTO.VISA_HDFC_EMI_CREDIT_CARD_NUMBER);
cashierPage.pause(2);
cashierPage.emiPlan().click();
DriverManager.getDriver().switchTo().defaultContent();
cashierPage.waitUntilLoads();

// Enter expiry + CVV inside iFrame (separate frame from card number)
DriverManager.getDriver().switchTo().frame(cashierPage.ccdc_expCvv_cardIframe());
cashierPage.textBoxExpiryMonthEMI().clearAndType(paymentDTO.getExpMonth());
cashierPage.textBoxExpiryYearEMI().clearAndType(paymentDTO.getExpYear());
cashierPage.textBoxCVVNumber().clearAndType(paymentDTO.getCvvNumber());
DriverManager.getDriver().switchTo().defaultContent();

// CC/DC card number frame:
DriverManager.getDriver().switchTo().frame(cashierPage.ccdc_cardIframe());
// ... card entry ...
DriverManager.getDriver().switchTo().defaultContent();
```

---

### loginStrip — Login from cashier page

```java
cashierPage.loginStrip().click();
cashierPage.signin(user.mobNo(), user.mobNo()); // or cashierPage.login(user)
cashierPage.loginStrip().assertNotVisible();     // after login, strip disappears
cashierPage.loginStrip().assertVisible();        // when user not logged in
```

---

### AddNPay / checkBoxPPI — Wallet add to payment

```java
// AddNPay: wallet is checked, then pay with CC
cashierPage.waitUntilLoads();
if (!cashierPage.checkBoxPPI().isChecked()) {
    cashierPage.checkBoxPPI().check();
}
cashierPage.tabCreditCard().click();
cashierPage.checkBoxPPI().check();
cashierPage.payBy(Constants.PayMode.CC);
// ResponsePage: validatePaymentMode("PPI") — NOT "CC" for AddNPay split
// validateGatewayName("WALLET")
```

---

### Page Objects — CashierPage vs CheckoutJsCheckoutPage

| Scenario | Correct Page Object |
|----------|-------------------|
| Setup (loadMerchantConfig, createCheckoutJsOrder) | `CheckoutJsCheckoutPage` |
| Payment interaction (payBy, tabs, fill) | `CashierPage` via `CashierPageFactory.getCashierPage(theme)` |
| Result page | `ResponsePage` |
| Bank OTP page | `DirectBankOTPPage` |
| Bank mandate page | `BankMandatePage` / `BankMandateRevampPage` |

---

### WaitUntilClickable — VOID return, cannot be chained

```java
// WRONG — waitUntilClickable() returns void, chaining fails at compile
cashierPage.tabUPI().waitUntilClickable().click();

// CORRECT:
cashierPage.tabUPI().waitUntilClickable();
cashierPage.tabUPI().click();
```

---

### PaymentMode strings vs Gateway names (ResponsePage validation)

| payBy() / cashierPage | validatePaymentMode() | validateGatewayName() |
|----------------------|----------------------|----------------------|
| `PayMode.CC` | `"CC"` | `Constants.Gateway.HDFC.toString()` |
| `PayMode.DC` | `"DC"` | `Constants.Gateway.HDFC.toString()` |
| `PayMode.UPI` | `"UPI"` | `Constants.Gateway.PPBLC.toString()` |
| `PayMode.NB` | `"NB"` | e.g. `"ICIC"` |
| `PayMode.WALLET` | `"PPI"` | `"WALLET"` |
| `PayMode.EMI` | `"EMI"` | `Constants.Gateway.HDFC.toString()` |
| AddNPay (wallet+CC) | `"PPI"` | `"WALLET"` |
| EMI DC | `"EMI_DC"` | `"ICIE"` |
| UPI Intent | `"UPI"` | `Constants.Gateway.PPBLC.toString()` |

---

### MerchantPGPUITheme — Theme API

```java
MerchantPGPUITheme themeApi = new MerchantPGPUITheme(mid);
JsonPath themeJson = themeApi.execute().jsonPath();
Assertions.assertThat(themeJson.getString("body.theme")).isEqualTo("checkoutjs_web_revamp");
```

---

## TxnStatus — polling after UI payment

```java
// ALWAYS use executeUntilNotPending() before validating
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus.validateTxnId(Constants.ValidationType.NON_EMPTY)
        .validateBankTxnId(Constants.ValidationType.NON_EMPTY)
        .validateOrderid(initTxnDTO.getBody().getOrderId())
        .validateTxnAmount(initTxnDTO.txnAmountFromBody())
        .validateStatus("TXN_SUCCESS")
        .validateTxnType("SALE")
        .validateGatewayName(Constants.Gateway.PPBLC.toString())
        .validateRespCode("01")
        .validateRespMsg("Txn Success")
        .validateMid(initTxnDTO.getBody().getMid())
        .validatePaymentMode("UPI")
        .validateRefundAmnt("0.00")
        .validateTxnDate(new Date())
        .validateStatusAPIParameters()
        .AssertAll();          // ← capital A for TxnStatus; lowercase assertAll() for ResponsePage
```

---

## LABEL REFERENCE

| Label | Usage |
|-------|-------|
| `Label.LOGIN` | Standard logged-in user (most common for wallet/UPI tests) |
| `Label.BASIC` | Basic user for EMI subvention (has saved card state) |
| `Label.PG2POSTPAIDUSER` | Postpaid user (deprecated form — use Label.LOGIN for new tests) |
| `Label.SAVEDCARDUSER` | User with pre-saved cards for tokenized card tests |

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
