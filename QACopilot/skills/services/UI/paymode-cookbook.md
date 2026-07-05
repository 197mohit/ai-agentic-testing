# UI (CheckoutJS) — Paymode-Specific Patterns

Exact compilable code for each payment mode in CheckoutJS UI tests.
All patterns extend `CheckoutJsBase extends PGPBaseTest` with class-level field:
```java
private final CheckoutJsCheckoutPage checkoutPage = new CheckoutJsCheckoutPage();
```

---

## 1. UPI (Standard Collect Flow)

```java
@Parameters({"theme"})
@Test(description = "Successful UPI txn via CheckoutJS")
public void successUpiTxn(@Optional("checkoutjs_web_revamp") String theme) throws Exception {
    Constants.MerchantType merchantType = Constants.MerchantType.NATIVE_HYBRID;
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType)
            .setTxnValue("2")
            .build();
    String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
    MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
    config.data.setToken(txnToken);
    checkoutPage.createCheckoutJsOrder(config);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    cashierPage.waitUntilLoads();
    PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
    cashierPage.payBy(Constants.PayMode.UPI);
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
            .validateCheckSum(merchantType.getKey())
            .validateResponsePageParameters()
            .assertAll();
    TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS")
            .validatePaymentMode("UPI")
            .validateGatewayName(Constants.Gateway.PPBLC.toString())
            .validateStatusAPIParameters()
            .AssertAll();
}
```

**Critical traps:**
- `validatePaymentMode("UPI")` — NOT "PPBL" or "COLLECT"
- `validateGatewayName(Constants.Gateway.PPBLC.toString())` — PPBLC (not PPBL) for collect

---

## 2. UPI Intent (App-based Deep Link)

```java
@Parameters({"theme"})
@Test(description = "Successful UPI Collect txn with Intent enabled for WAP")
public void successUpiIntentFlow(@Optional("checkoutjs_wap_revamp") String theme) throws IOException {
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.UPI_INTENT)
            .build();
    String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
    MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
    config.data.setToken(txnToken);
    checkoutPage.createCheckoutJsOrder(config);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    cashierPage.payBy(Constants.PayMode.UPI);
    ResponsePage responsePage = new ResponsePage();
    responsePage.waitUntilLoads();
    responsePage.validatePaymentMode("UPI")
            .validateGatewayName(Constants.Gateway.PPBLC.toString())
            .validateCheckSum(Constants.MerchantType.UPI_INTENT.getKey())
            .validateResponsePageParameters()
            .assertAll();
    TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS").validatePaymentMode("UPI").validateStatusAPIParameters().AssertAll();
}

// UPI Intent UI element assertions:
cashierPage.tabUPI().waitUntilClickable();
cashierPage.tabUPI().click();
Assertions.assertThat(cashierPage.tabUPIIntent().isSelected()).isEqualTo(true);
cashierPage.tabUPICollect().assertNotVisible(); // when intent-only merchant
cashierPage.upiIntentPayButton().click();
cashierPage.paytm().assertVisible();
cashierPage.phonepe().assertVisible();
cashierPage.googlepay().assertVisible();

// FPO field check:
FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).build();
fetchPaymentOptionsDTO.getHead().setWorkFlow("checkout");
FetchPaymentOption fetchPaymentOption = new FetchPaymentOption(mid, initTxnDTO.orderFromBody(), fetchPaymentOptionsDTO);
JsonPath fetchPaymentOptionsJson = fetchPaymentOption.execute().jsonPath();
Assertions.assertThat(fetchPaymentOptionsJson.getBoolean("body.upiAppsPayModeEnabled")).isTrue();
```

**Critical traps:**
- UPI Intent only visible for `checkoutjs_wap` / `checkoutjs_wap_revamp` themes
- `tabUPIIntent()` vs `tabUPICollect()` — separate element assertions
- `MerchantType.UPI_INTENTONLY` for intent-only merchant (no collect tab)

---

## 3. CC (Credit Card)

```java
@Parameters({"theme"})
@Test(description = "Successful CC txn via CheckoutJS")
public void successCcTxn(@Optional("checkoutjs_web_revamp") String theme) throws Exception {
    Constants.MerchantType merchantType = Constants.MerchantType.NATIVE_HYBRID;
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType).build();
    String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
    MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
    config.data.setToken(txnToken);
    checkoutPage.createCheckoutJsOrder(config);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
    cashierPage.payBy(Constants.PayMode.CC);
    ResponsePage responsePage = new ResponsePage();
    responsePage.waitUntilLoads();
    responsePage.validateBankTxnId(Constants.ValidationType.NON_EMPTY)
            .validatePaymentMode("CC")
            .validateStatus("TXN_SUCCESS")
            .validateGatewayName(Constants.Gateway.HDFC.toString())
            .validateCheckSum(merchantType.getKey())
            .validateResponsePageParameters()
            .assertAll();
    // TxnStatus dual validation:
    TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS").validatePaymentMode("CC")
            .validateGatewayName(Constants.Gateway.HDFC.toString())
            .validateStatusAPIParameters().AssertAll();
}

// Card iFrame interaction (when payBy shortcut not sufficient):
DriverManager.getDriver().switchTo().frame(cashierPage.ccdc_cardIframe());
// ... card number entry ...
DriverManager.getDriver().switchTo().defaultContent();
```

---

## 4. DC (Debit Card)

Same pattern as CC, with:
```java
cashierPage.payBy(Constants.PayMode.DC);
// ResponsePage:
responsePage.validatePaymentMode("DC")
        .validateGatewayName(Constants.Gateway.HDFC.toString())
        .validateCheckSum(Constants.MerchantType.EMI.getKey()) // uses EMI mid for DC tests
        .validateResponsePageParameters()
        .assertAll();
// TxnStatus:
txnStatus.validatePaymentMode("DC").validateGatewayName(Constants.Gateway.HDFC.toString())
        .validateStatusAPIParameters().AssertAll();
```

---

## 5. NB (Net Banking)

```java
@Parameters({"theme"})
@Test(description = "Successful NB txn via CheckoutJS")
public void successNbTxn(@Optional("checkoutjs_web_revamp") String theme) throws Exception {
    Constants.MerchantType merchantType = Constants.MerchantType.NATIVE_HYBRID;
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType).build();
    String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
    MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
    config.data.setToken(txnToken);
    checkoutPage.createCheckoutJsOrder(config);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
    PaymentDTO paymentDTO = new PaymentDTO();
    cashierPage.payBy(Constants.PayMode.NB, paymentDTO.setBankName("ICICI"));
    ResponsePage responsePage = new ResponsePage();
    responsePage.waitUntilLoads();
    responsePage.validatePaymentMode("NB")
            .validateStatus("TXN_SUCCESS")
            .validateCheckSum(Constants.MerchantType.NATIVE_HYBRID.getKey())
            .validateResponsePageParameters()
            .assertAll();
    TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
    txnStatus.executeUntilNotPending();
    txnStatus.validatePaymentMode("NB").validateStatusAPIParameters().AssertAll();
}

// Manual NB tab interaction:
cashierPage.tabNetBanking().click();
cashierPage.waitUntilLoads();
Assertions.assertThat(cashierPage.getRupeeSymbol().getText()).isEqualTo("₹");
```

---

## 6. WALLET (Paytm Wallet / PPI)

```java
@Parameters({"theme"})
@Test(description = "Successful Wallet txn via CheckoutJS")
public void successWalletTxn(@Optional("checkoutjs_web_revamp") String theme) throws Exception {
    User user = userManager.getForRead(Label.LOGIN);
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.NATIVE_HYBRID)
            .setTxnValue("2")
            .build();
    String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
    WalletHelpers.modifyBalance(user, 10.0);         // ensure wallet balance
    MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
    config.data.setToken(txnToken);
    checkoutPage.createCheckoutJsOrder(config);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
    cashierPage.payBy(Constants.PayMode.WALLET);
    ResponsePage responsePage = new ResponsePage();
    responsePage.waitUntilLoads();
    responsePage.validatePaymentMode("PPI")          // ← "PPI" not "WALLET"
            .validateGatewayName("WALLET")           // ← "WALLET" string
            .validateStatus("TXN_SUCCESS")
            .validateCheckSum(merchantType.getKey())
            .validateResponsePageParameters()
            .assertAll();
    TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
    txnStatus.executeUntilNotPending();
    txnStatus.validatePaymentMode("PPI").validateGatewayName("WALLET")
            .validateStatusAPIParameters().AssertAll();
}
```

**Critical traps:**
- `validatePaymentMode("PPI")` — NOT "WALLET" — Wallet txns return "PPI" as payment mode
- `validateGatewayName("WALLET")` — literal string, not a `Constants.Gateway` enum

---

## 7. POSTPAID (Paytm Digital Card / BNPL)

```java
// Postpaid: user must have postpaid enabled
User user = userManager.getForWrite(Label.PG2POSTPAIDUSER);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.NATIVE_ADDNPAY)
        .setTxnValue("2")
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setToken(txnToken);
checkoutPage.createCheckoutJsOrder(config);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.waitUntilLoads();
PostpaidHelpers.updateBalance("10");                 // ensure postpaid limit available
cashierPage.checkBoxPPI().click();                   // uncheck wallet if checked
cashierPage.payBy(Constants.PayMode.PAYTM_DIGITAL_CARD);
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("PAYTM_DIGITAL_CARD").validateStatus("TXN_SUCCESS").assertAll();
```

---

## 8. ADDNPAY (Wallet + Card Split Payment)

```java
// AddNPay: wallet + CC, wallet is subtracted, CC pays remainder
User user = userManager.getForRead(Label.LOGIN);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.NATIVE_ADDNPAY)
        .setTxnValue("2")
        .build();
WalletHelpers.modifyBalance(user, 1.0);              // partial wallet balance intentionally
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setToken(txnToken);
checkoutPage.createCheckoutJsOrder(config);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.waitUntilLoads();
PGPHelpers.isCheckoutJsV5FPOCalled(initTxnDTO.orderFromBody());
if (!cashierPage.checkBoxPPI().isChecked()) {
    cashierPage.checkBoxPPI().check();               // wallet checkbox
}
cashierPage.tabCreditCard().click();
cashierPage.checkBoxPPI().check();
cashierPage.payBy(Constants.PayMode.CC);
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("PPI")              // ← "PPI" for AddNPay wallet split
        .validateGatewayName("WALLET")
        .validateStatus("TXN_SUCCESS")
        // .validateCheckSum(...)                   // ← often commented out for ADDNPAY mid
        .assertAll();
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus.validatePaymentMode("PPI").validateGatewayName("WALLET")
        .validateBankName("WALLET")
        .validateStatusAPIParameters().AssertAll();
```

**Critical traps:**
- Even though CC is used to pay, `validatePaymentMode("PPI")` — wallet takes priority in reporting
- `checkBoxPPI()` must be checked AFTER `tabCreditCard().click()`
- `checkBoxPPI().assertVisible()` — check visibility before interacting

---

## 9. EMI (Standard — Non-Subvention)

### Path A: payBy shortcut (simplest)

```java
Constants.MerchantType merchantType = Constants.MerchantType.EMI;
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setToken(txnToken);
checkoutPage.createCheckoutJsOrder(config);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
PaymentDTO paymentDTO = new PaymentDTO();
paymentDTO.setBankName("HDFC");
cashierPage.payBy(Constants.PayMode.EMI, paymentDTO);
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("EMI")
        .validateGatewayName(Constants.Gateway.HDFC.toString())
        .validateStatus("TXN_SUCCESS")
        .validateCheckSum(merchantType.getKey())
        .validateResponsePageParameters()
        .assertAll();
TxnStatus txnStatus = new TxnStatus(merchantType.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validatePaymentMode("EMI").validateGatewayName(Constants.Gateway.HDFC.toString())
        .validateStatusAPIParameters().AssertAll();
```

### Path B: Manual card entry via iFrame

```java
cashierPage.tabEMI().click();
cashierPage.dropdownEmiBanks().click();
cashierPage.dropdownEmiBanks().selectByVisibleText("HDFC");
DriverManager.getDriver().switchTo().frame(cashierPage.ccdc_emiIframe());
cashierPage.textBoxCardNumber().clearAndType(paymentDTO.VISA_HDFC_EMI_CREDIT_CARD_NUMBER);
cashierPage.pause(2);
cashierPage.emiPlan().click();
DriverManager.getDriver().switchTo().defaultContent();
cashierPage.waitUntilLoads();
// ... verify NoCostEMI text if applicable ...
cashierPage.proceedBtn().click();
DriverManager.getDriver().switchTo().frame(cashierPage.ccdc_expCvv_cardIframe());
cashierPage.textBoxExpiryMonthEMI().clearAndType(paymentDTO.getExpMonth());
cashierPage.textBoxExpiryYearEMI().clearAndType(paymentDTO.getExpYear());
cashierPage.textBoxCVVNumber().clearAndType(paymentDTO.getCvvNumber());
DriverManager.getDriver().switchTo().defaultContent();
cashierPage.buttonPGPayNow().click();
```

### ICICI EMI:
```java
paymentDTO.setBankName("ICICI");
cashierPage.payBy(Constants.PayMode.EMI, paymentDTO);
responsePage.validatePaymentMode("EMI").validateGatewayName(Constants.Gateway.ICICI.toString());
```

### AMEX EMI:
```java
responsePage.validatePaymentMode("EMI").validateGatewayName(Constants.Gateway.AMEX.toString());
```

### EMI DC (Debit Card EMI):
```java
// Uses mobile number to enable EMI_DC
String mobNo = "8006006993";
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.EMI_DC_CC)
        .setMobile(mobNo)
        .build();
InitTxn initTxn = new InitTxn(initTxnDTO);
String txnToken = initTxn.execute().jsonPath().getString("body.txnToken");
MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
UserDetail userDetail = new UserDetail();
userDetail.setMobileNumber(mobNo);
config.data.setToken(txnToken);
config.data.setUserDetail(userDetail);
checkoutPage.createCheckoutJsOrder(config);
PaymentDTO paymentDTO = new PaymentDTO();
paymentDTO.setEmiCard(PaymentDTO.ICICI_DEBIT_CARD_NUMBER_EMI);
paymentDTO.setBankName("ICICI");
cashierPage.payBy(Constants.PayMode.EMI, paymentDTO);
// ResponsePage:
responsePage.validatePaymentMode("EMI_DC").validateGatewayName("ICIE");
```

**Critical traps:**
- `validatePaymentMode("EMI")` — NOT "CREDIT_CARD"
- `validatePaymentMode("EMI_DC")` for debit card EMI
- `cashierPage.checkBoxPPI()` often clicked first to uncheck wallet before EMI
- `fillEMICardDetails(paymentDTO)` helper available as shortcut for iFrame interaction
- `DriverManager.getDriver().switchTo().parentFrame()` — alternative to defaultContent() in EMI subvention flow

---

## 10. EMI Subvention (Zero/Low-Cost EMI)

```java
// Pattern: CreateToken → accessToken → EmiSubvention config
User user = userManager.getForRead(Label.BASIC);
Constants.MerchantType merchantType = Constants.MerchantType.EMISubvention;
String refId = String.valueOf(CommonHelpers.getRandomWithSize(10)) + "10";
CreateToken createToken = new CreateToken(merchantType, user.ssoToken(), refId);
String accesstoken = createToken.execute().jsonPath().getString("body.accessToken");
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(accesstoken, merchantType)
        .setTxnValue("100")
        .build();

// EMI-specific page (renders subvention template)
CheckoutJsCheckoutPage checkoutjsEmiPage = new CheckoutJsCheckoutPage("emi");
MerchantConfig config = checkoutjsEmiPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setToken(accesstoken);
config.emiSubvention.setreferenceId(refId);        // ← REQUIRED for subvention
checkoutjsEmiPage.createCheckoutJsOrder(config);

CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.checkBoxPPI().click();                 // uncheck wallet for EMI
PaymentDTO paymentDTO = new PaymentDTO();
paymentDTO.setCreditCardNumber(PaymentDTO.VISA_HDFC_EMI_CREDIT_CARD_NUMBER);
cashierPage.payBy(Constants.PayMode.EMI, paymentDTO);

String orderId = responsePage.getResponseUIFieldValue(ResponsePage.ResponseUIField.ORDER_ID);
String expectedTxnAmt = responsePage.getResponseUIFieldValue(ResponsePage.ResponseUIField.TXN_AMOUNT);
Assert.assertNotEquals(txnAmount, expectedTxnAmt); // ← subvention changes amount

TxnStatus txnStatus = new TxnStatus(merchantType.getId(), orderId);
// use orderId from responsePage, NOT initTxnDTO.getBody().getOrderId()
txnStatus.validateTxnAmount(expectedTxnAmt).validateStatusAPIParameters().AssertAll();
```

**Amount-based SimplifiedSubvention in InitTxn:**
```java
SimplifiedSubvention simplifiedSubvention = new SimplifiedSubvention("1234", null, "10", null);
simplifiedSubvention.setselectPlanOnCashierPage(true);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType)
        .setTxnValue("20")
        .setSimplifiedSubvention(simplifiedSubvention)
        .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
MerchantConfig config = checkoutPage.loadMerchantConfig(initTxnDTO, theme);
config.data.setTokenType("TXN_TOKEN");
config.data.setToken(txnToken);
checkoutPage.createCheckoutJsOrder(config);
```

**Item-based SimplifiedSubvention:**
```java
List<SimplifiedSubvention.Item> items = new ArrayList<>();
SimplifiedSubvention.Item item = new SimplifiedSubvention.Item(
        "1", "321067334", "124197", null, "1", "20", "51", true, false, null);
items.add(item);
SimplifiedSubvention simplifiedSubvention = new SimplifiedSubvention("1234", null, items);
simplifiedSubvention.setselectPlanOnCashierPage(true);
```

**UI assertions for subvention:**
```java
cashierPage.getEMIStrip().getText().equals("Zero/Low Cost EMI Available")
cashierPage.getNoCostEmiDiscountText().getText()  // "No Cost EMI available. Get ₹1 Discount"
cashierPage.verifyNoCostEmiAppliedText().getText()// "EMI offer of ₹1 Discount successfully applied"
cashierPage.SubventionDetails().assertVisible();
cashierPage.PromoDetails().assertVisible();
cashierPage.EMIDetails().assertVisible();
cashierPage.proceedToSelectEmiPlan().click();
cashierPage.proceedToConvertEMI().click();
cashierPage.crossButtonOnConvertToEMIPage().click();
cashierPage.CrossButtonOnEntercardpage().click();
```

**Amount calculation:**
```java
// Item-based: subventiondiscount = 1.0
// Amount-based: subventiondiscount = 2.0
Double finalTxnAmount = Double.valueOf(initTxnDTO.txnAmountFromBody()) - subventiondiscount;
// With promo:
Double discountedAmount = Double.valueOf(initTxnDTO.txnAmountFromBody()) * 5 / 100;
Double finalTxnAmount = Double.valueOf(initTxnDTO.txnAmountFromBody()) - subventiondiscount - discountedAmount;
```

**FPO check for subvention strip:**
```java
FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).setVersion("v5").build();
FetchPaymentOptionV5 fetchPaymentOption = new FetchPaymentOptionV5(mid, initTxnDTO.getBody().getOrderId(), fetchPaymentOptionsDTO);
JsonPath fetchPaymentOptionsJson = fetchPaymentOption.execute().jsonPath();
Assertions.assertThat(fetchPaymentOptionsJson.getString("body.emiSubventionBanks.emiTypes.type")).contains("SUBVENTION");
Assertions.assertThat(cashierPage.getEMIStrip().getText()).isEqualTo("Zero/Low Cost EMI Available");
```

**Critical traps:**
- `validatePaymentMode("EMI")` — same for both standard and subvention
- Subvention changes txn amount — get orderId from `responsePage.getResponseUIFieldValue()`, NOT `initTxnDTO`
- `checkBoxPPI().click()` to uncheck wallet BEFORE selecting EMI tab
- `cardNotSupported()` — when non-EMI card used: `"EMI not available on this card. Please choose another card"`
- EMI wallet conflict: `walletEmiErrorMsgPopUp().isDisplayed()` — "Paytm Balance and EMI cannot be used together"

---

## 11. SAVED CARD (Tokenized)

Saved card tests use `Label.SAVEDCARDUSER` and `SavedCardHelpers`:
```java
User user = userManager.getForRead(Label.SAVEDCARDUSER);
SavedCardHelpers.deleteSavedCard(user);  // clean state before test
// ... initTxn + createCheckoutJsOrder ...
cashierPage.payBy(Constants.PayMode.SAVED_CARD);
```

---

## 12. Promo + SimplifiedPaymentOffers

```java
Merchant merchant = new Merchant(merchantType.getId(), true);
Promo promocode = new Promo(false);       // false = discount; true = cashback
merchant.getPromos().add(promocode);
SimplifiedPaymentOffers simplifiedPaymentOffers = new SimplifiedPaymentOffers();
simplifiedPaymentOffers.setPromoCode("discount")
        .setApplyAvailablePromo("true")
        .setValidatePromo("true");
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchantType, simplifiedPaymentOffers)
        .setTxnValue("20")
        .build();
// Cashier page:
cashierPage.promoOffersList().assertVisible();
cashierPage.login(user);
cashierPage.promoOffersList().assertNotVisible();  // after login, bank offers hidden for logged-in user
```

---

## 13. MERCHANT REFERENCE

| MerchantType constant | Usage |
|----------------------|-------|
| `NATIVE_HYBRID` | Most UI tests (UPI, CC, NB, Wallet) |
| `NATIVE_ADDNPAY` | AddNPay / wallet split |
| `NATIVE_WALLET_ONLY` | Wallet-only merchant |
| `EMI` | Standard EMI |
| `EMISubvention` | EMI subvention (zero/low cost) |
| `NOCHECKSUM_DCSUBVENTION` | EMI DC subvention (no checksum verification) |
| `EMI_DC_CC` | Debit card EMI (mobile number required) |
| `EMI_DebitCard` | DC EMI visibility tests |
| `NATIVE_HYBRID` | Standard all-modes merchant |
| `NETBANK_PCF` | NB with PCF (rupee symbol test) |
| `PPBL_NB_PCF` | PPBL + NB PCF flow |
| `UPI_INTENT` | UPI Intent enabled (WAP) |
| `UPI_INTENTONLY` | Intent-only, no collect tab |
| `PWP_DEFAULT` | Pay-With-Paytm default (promo tests) |
| `MASKED_MID` | Masked mobile number tests |
| `PG2_IOS_UPI_INTENT` | iOS mweb UPI intent |

---

## 14. CRITICAL TRAPS — CHECKLIST

| Trap | Correct |
|------|---------|
| Using `InitTxn.executeInitTxn()` | Use `NativeHelpers.Validate_InitTxn(initTxnDTO)` |
| `ResponsePage responsePage = new ResponsePage(driver)` | `new ResponsePage()` — no arg constructor |
| `responsePage.assertAll()` → `responsePage.AssertAll()` | `assertAll()` lowercase for ResponsePage |
| `txnStatus.assertAll()` → `txnStatus.AssertAll()` | `AssertAll()` uppercase for TxnStatus |
| Wallet payBy → `validatePaymentMode("WALLET")` | Must be `validatePaymentMode("PPI")` |
| Calling `payBy()` before `waitUntilLoads()` | Always `cashierPage.waitUntilLoads()` first |
| `checkoutPage.selectUPI()` or `checkoutPage.clickPay()` | Not valid — use `cashierPage` (CashierPage) |
| `checkoutPage.waitForCheckoutToLoad()` | Not needed — just `cashierPage.waitUntilLoads()` |
| Hardcoding theme string | Use `@Parameters({"theme"}) @Optional("checkoutjs_web_revamp")` |
| InitTxn with SSO for guest tests | Use `null` SSO: `new InitTxnDTO.Builder(null, merchantType)` |
| Wrong iFrame for card vs EMI | `ccdc_cardIframe()` (CC/DC), `ccdc_emiIframe()` (EMI number), `ccdc_expCvv_cardIframe()` (expiry+CVV) |
| Forgetting `switchTo().defaultContent()` | Always call after every iFrame block |
| EMI subvention orderId | Get from `responsePage.getResponseUIFieldValue(ResponsePage.ResponseUIField.ORDER_ID)` |
