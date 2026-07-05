# MGV (Merchant Gift Voucher) — Test Cookbook

## 1. Standard UI MGV Transaction

**Pattern**: Setup voucher → create order → pay via MGV → validate response + TxnStatus

```java
@Parameters({"theme"})
@Test(description = "Successful MGV-only transaction for Hybrid merchant")
public void successfulMgvOnlyTxn(@Optional("enhancedweb") String theme) throws Exception {
    User user = userManager.getForWrite(Label.BASIC);
    com.paytm.utils.merchant.user.User u = new com.paytm.utils.merchant.user.User(user.mobNo(), user.password(), true);
    Merchant m = new Merchant(MGV_HYBRID.getId(), true);
    MerchantUserIntersection mu = new MerchantUserIntersection(m, u);
    mu.getGiftVouchers().add(new GiftVoucher(5.00));

    OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_HYBRID, theme, user).build();
    checkoutPage.createOrder(orderDTO);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    cashierPage.payBy(Constants.PayMode.MGV);
    cashierPage.waitUntilLoads();

    ResponsePage responsePage = new ResponsePage();
    responsePage.waitUntilLoads();
    responsePage.validatePaymentMode("GIFT_VOUCHER")
                .validateRespCode("01")
                .validateStatus("TXN_SUCCESS")
                .validateTxnAmount(CommonHelpers.stringToDoubleWithTwoDigitAfterDecimalPoint(orderDTO.getTXN_AMOUNT()))
                .validateCheckSum(MGV_HYBRID.getKey())
                .assertAll();

    TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS")
             .validatePaymentMode("GIFT_VOUCHER")
             .AssertAll();
}
```

---

## 2. Native API MGV Transaction

**Pattern**: Setup voucher → InitTxn → MGV_Native order → validate TxnStatus

```java
@Test(description = "Successful Native MGV transaction for Hybrid merchant")
public void successNativeMgvHybrid() throws Exception {
    User user = userManager.getForWrite(Label.BASIC);
    com.paytm.utils.merchant.user.User u = new com.paytm.utils.merchant.user.User(user.mobNo(), user.password(), true);
    Merchant m = new Merchant(MGV_HYBRID.getId(), true);
    MerchantUserIntersection mu = new MerchantUserIntersection(m, u);
    mu.getGiftVouchers().add(new GiftVoucher(5.00));

    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.MGV_HYBRID).build();
    String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
    String tempID = initTxnDTO.orderFromBody();

    OrderDTO orderDTO = new OrderFactory.MGV_Native(
        Constants.MerchantType.MGV_HYBRID, tempID, txnToken, "GIFT_VOUCHER", tempID
    ).build();
    // process via API, then validate TxnStatus
}
```

---

## 3. Negative — MGV Disabled When TxnAmount > Balance

```java
mu.getGiftVouchers().add(new GiftVoucher(1.00));
double balance = mu.getGiftVouchers().getBalance();
mu.getGiftVouchers().remove(new GiftVoucher(balance - 0.01));  // leave tiny balance
OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_HYBRID, theme, user).setTXN_AMOUNT("2").build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.waitUntilLoads();
Assert.assertFalse(cashierPage.MGVradioButton().isEnabled(),
    "MGV radio must be disabled when txn amount > voucher balance");
```

---

## 4. Negative — MGV Hidden for User with No Vouchers

```java
// Use Label.NOMGV — no MerchantUserIntersection setup needed
User user = userManager.getForRead(Label.NOMGV);
OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_HYBRID, theme, user).build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
List<String> paymodes = getListOfPayModesOnCashierPage(cashierPage);
Assert.assertFalse(paymodes.contains(cashierPage.MerchantName().getText() + " Voucher"));
```

---

## 5. Negative — Merchant Has No MGV, User Does

```java
// Use PGOnly merchant — MGV not configured on it
User user = userManager.getForWrite(Label.BASIC);
OrderDTO orderDTO = new OrderFactory.WalletOnly(Constants.MerchantType.PGOnly, theme, user).build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
List<String> paymodes = getListOfPayModesOnCashierPage(cashierPage);
Assert.assertFalse(paymodes.contains(cashierPage.MerchantName().getText() + " Voucher"));
```

---

## 6. Refund — Full and Partial

```java
// After successful txn:
TxnStatus txnStatus = PGPHelpers.getTxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());

// Full refund
PGPHelpers.initiateRefundRequest(
    orderDTO.getMID(), orderDTO.getMerchantKey(),
    orderDTO.getORDER_ID(), orderDTO.getORDER_ID(),
    orderDTO.getTXN_AMOUNT(), txnStatus.getResponse().getTXNID(), postConvFlag);
PGPHelpers.getRefundStatus(orderDTO.getMID(), orderDTO.getMerchantKey(), orderDTO.getORDER_ID(), true)
          .validateStatus("TXN_SUCCESS", 0)
          .assertAll();

// Partial refund — only amount changes
PGPHelpers.initiateRefundRequest(..., "1.00", ...);
PGPHelpers.getRefundStatus(...)
          .validateTOTALREFUNDAMT("1.00", 0)
          .validateREFUNDAMOUNT("1.00", 0)
          .assertAll();
```

---

## 7. Retry Flow — MGV Visible After Failed CC

```java
// Fail CC first
PaymentDTO incorrectcc = new PaymentDTO();
incorrectcc.setCreditCardNumber(PaymentDTO.CREDIT_CARD_FOR_FAILED_TXN);
cashierPage.payBy(Constants.PayMode.CC, incorrectcc);
cashierPage.waitUntilLoads();
cashierPage.modalRetryPayment().accept();

// MGV header must still be present
cashierPage.giftVoucherHeader().assertVisible();

// Now pay via MGV
cashierPage.payBy(Constants.PayMode.MGV);
```

---

## 8. Aggregator Merchant — Voucher Shows Parent Name

```java
User user = userManager.getForWrite(Label.MGV);
Merchant m = new Merchant(MGV_AGGREGATOR.getId(), true);       // parent
MerchantUserIntersection mu = new MerchantUserIntersection(m, u);
mu.getGiftVouchers().add(new GiftVoucher(1.00));

// Order on CHILD, but voucher belongs to PARENT
OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_AGGREGATOR_CHILD, theme, user).build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);

// Header must NOT contain child merchant name — it shows parent name
Assert.assertFalse(cashierPage.giftVoucherHeader().getText().contains(cashierPage.MerchantName().getText()));
```

---

## Assertion Checklist

| What to assert | How |
|---|---|
| Payment mode in response | `validatePaymentMode("GIFT_VOUCHER")` — NOT `"MGV"` |
| Checksum | `validateCheckSum(merchantType.getKey())` |
| TxnStatus after UI txn | `TxnStatus.executeUntilNotPending()` then `AssertAll()` |
| MGV visible on cashier | `cashierPage.giftVoucherHeader().assertVisible()` |
| MGV hidden (zero balance) | `cashierPage.giftVoucherHeader().assertNotVisible()` |
| MGV disabled (insufficient) | `Assert.assertFalse(cashierPage.MGVradioButton().isEnabled())` |
| MGV deselected | `Assert.assertFalse(cashierPage.MGVradioButton().isSelected())` |
| Voucher name = merchant name | `giftVoucherHeader().getText().contains(MerchantName().getText())` |
| Refund status | `PGPHelpers.getRefundStatus(...).validateStatus("TXN_SUCCESS", 0)` |

---

## Static Imports to Add

```java
import static com.paytm.appconstants.Constants.MerchantType.*;
```

This enables `MGV_HYBRID`, `MGV_ADDNPAY`, `MGV_AGGREGATOR`, `MGV_AGGREGATOR_CHILD` without the class prefix.
