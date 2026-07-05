# MGV (Merchant Gift Voucher) — Flows

## What is MGV

Merchant Gift Voucher is a branded payment instrument issued by a merchant to their users. Users can redeem the voucher balance only on that specific merchant. Response payment mode: `GIFT_VOUCHER`.

---

## Merchant Types

| Constant | Scenario |
|---|---|
| `MGV_HYBRID` | Merchant supports MGV + other paymodes (wallet, CC, etc.) |
| `MGV_ADDNPAY` | AddNPay merchant type with MGV |
| `MGV_AGGREGATOR` | Aggregator — voucher shows parent merchant name, not child name |
| `MGV_AGGREGATOR_CHILD` | Order is created on child; voucher check goes via parent |
| `MGV_WITHOUT_WALLET` | MGV enabled, wallet disabled |

---

## Flow 1 — UI MGV Payment (Hybrid / AddNPay)

### Setup (mandatory before createOrder)
```java
User user = userManager.getForWrite(Label.BASIC);
Constants.MerchantType merchantType = MGV_HYBRID;                           // or MGV_ADDNPAY
com.paytm.utils.merchant.user.User u = new com.paytm.utils.merchant.user.User(user.mobNo(), user.password(), true);
Merchant m = new Merchant(merchantType.getId(), true);
MerchantUserIntersection mu = new MerchantUserIntersection(m, u);
mu.getGiftVouchers().add(new GiftVoucher(5.00));                            // add ₹5 voucher
```

### Order + Pay
```java
OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_HYBRID, theme, user).build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.payBy(Constants.PayMode.MGV);
cashierPage.waitUntilLoads();
```

### Validate Response
```java
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("GIFT_VOUCHER")
            .validateRespCode("01")
            .validateStatus("TXN_SUCCESS")
            .validateTxnAmount(CommonHelpers.stringToDoubleWithTwoDigitAfterDecimalPoint(orderDTO.getTXN_AMOUNT()))
            .validateCheckSum(MGV_HYBRID.getKey())
            .assertAll();
```

### Also validate TxnStatus API
```java
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
         .validatePaymentMode("GIFT_VOUCHER")
         .AssertAll();
```

---

## Flow 2 — Native API MGV Payment

```java
User user = userManager.getForWrite(Label.BASIC);
// Setup voucher (same as UI flow)
com.paytm.utils.merchant.user.User u = new com.paytm.utils.merchant.user.User(user.mobNo(), user.password(), true);
Merchant m = new Merchant(MGV_HYBRID.getId(), true);
MerchantUserIntersection mu = new MerchantUserIntersection(m, u);
mu.getGiftVouchers().add(new GiftVoucher(5.00));

// InitTxn
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.MGV_HYBRID).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// Process order
String tempID = initTxnDTO.orderFromBody();
OrderDTO orderDTO = new OrderFactory.MGV_Native(
    Constants.MerchantType.MGV_HYBRID,
    tempID,          // orderId from InitTxn response
    txnToken,
    "GIFT_VOUCHER",  // payMethodType — always this string
    tempID           // templateId
).build();
```

---

## Flow 3 — Balance / Display Checks (no payment)

### MGV not shown when user has no vouchers
```java
User user = userManager.getForWrite(Label.NOMGV);
// No MerchantUserIntersection setup needed
OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_HYBRID, theme, user).build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
List<String> paymodes = getListOfPayModesOnCashierPage(cashierPage);
Assert.assertFalse(paymodes.contains(cashierPage.MerchantName().getText() + " Voucher"));
```

### MGV disabled when txn > balance
```java
mu.getGiftVouchers().add(new GiftVoucher(1.00));       // only ₹1 voucher
double balance = mu.getGiftVouchers().getBalance();
mu.getGiftVouchers().remove(new GiftVoucher(balance - 1.00));  // drain to ₹0
OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_HYBRID, theme, user).setTXN_AMOUNT("2").build();
// then assert MGVradioButton is NOT enabled
Assert.assertFalse(cashierPage.MGVradioButton().isEnabled());
```

### MGV hidden when zero balance
```java
mu.getGiftVouchers().add(new GiftVoucher(1.00));
double balance = mu.getGiftVouchers().getBalance();
mu.getGiftVouchers().remove(new GiftVoucher(balance));  // full drain
// assert giftVoucherHeader not visible
cashierPage.giftVoucherHeader().assertNotVisible();
```

---

## Flow 4 — Refund

```java
// After successful MGV txn, get txnId
TxnStatus txnStatus = PGPHelpers.getTxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.validateSuccessResponse().AssertAll();

// Full refund
PGPHelpers.initiateRefundRequest(mid, key, orderId, orderId, txnAmount, txnId, postConvFlag);
PGPHelpers.getRefundStatus(mid, key, orderId, true)
          .validateStatus("TXN_SUCCESS", 0)
          .assertAll();

// Partial refund — same but pass partial amount
PGPHelpers.initiateRefundRequest(mid, key, orderId, orderId, "1.00", txnId, postConvFlag);
PGPHelpers.getRefundStatus(mid, key, orderId, true)
          .validateStatus("TXN_SUCCESS", 0)
          .validateTOTALREFUNDAMT("1.00", 0)
          .validateREFUNDAMOUNT("1.00", 0)
          .assertAll();
```

---

## Flow 5 — Retry Scenario

```java
// Fail first txn with bad CC
PaymentDTO incorrectcc = new PaymentDTO();
incorrectcc.setCreditCardNumber(PaymentDTO.CREDIT_CARD_FOR_FAILED_TXN);
cashierPage.payBy(Constants.PayMode.CC, incorrectcc);
cashierPage.waitUntilLoads();
cashierPage.modalRetryPayment().accept();

// MGV must still be visible after retry
cashierPage.giftVoucherHeader().assertVisible();

// Then pay via MGV
cashierPage.payBy(Constants.PayMode.MGV);
```

---

## Flow 6 — Aggregator Merchant

```java
// Voucher is on aggregator parent, order is on child
User user = userManager.getForWrite(Label.MGV);
Merchant m = new Merchant(MGV_AGGREGATOR.getId(), true);
MerchantUserIntersection mu = new MerchantUserIntersection(m, u);
mu.getGiftVouchers().add(new GiftVoucher(1.00));

OrderDTO orderDTO = new OrderFactory.WalletOnly(MGV_AGGREGATOR_CHILD, theme, user).build();
// Voucher header must show PARENT merchant name, not child
Assert.assertFalse(cashierPage.giftVoucherHeader().getText().contains(cashierPage.MerchantName().getText()));
```

---

## Key Page Object Methods (CashierPage)

| Method | Usage |
|---|---|
| `cashierPage.giftVoucherHeader()` | The MGV section header element — assertVisible / assertNotVisible |
| `cashierPage.MGVradioButton()` | MGV radio — isEnabled / isSelected / click |
| `cashierPage.MerchantName()` | Merchant name displayed on cashier |
| `cashierPage.payBy(Constants.PayMode.MGV)` | Selects and submits MGV payment |
| `cashierPage.getGiftVoucherBalance()` | Displayed balance on UI |

---

## User Labels

| Label | Use |
|---|---|
| `Label.BASIC` | Standard user — add voucher programmatically via MerchantUserIntersection |
| `Label.MGV` | User who already has MGV vouchers |
| `Label.NOMGV` | User with no MGV vouchers — for negative tests |
| `Label.PPBL` | User with PPBL wallet — for saved card + MGV combo tests |

---

## Critical Gotchas

1. **Always add GiftVoucher before `createOrder`** — MerchantUserIntersection setup must happen before `checkoutPage.createOrder(orderDTO)`, otherwise the voucher won't be visible on cashier.

2. **`validatePaymentMode("GIFT_VOUCHER")` not `"MGV"`** — PayMode enum is `MGV` but the API response always returns `"GIFT_VOUCHER"`.

3. **`validateCheckSum(merchantType.getKey())`** — Use the merchant type's key, not a hardcoded string.

4. **`OrderFactory.WalletOnly` for UI, `OrderFactory.MGV_Native` for API** — Don't mix them.

5. **Aggregator flow**: Create `MerchantUserIntersection` with `MGV_AGGREGATOR` (parent), but `OrderFactory` with `MGV_AGGREGATOR_CHILD`.

6. **`GiftVoucher` import**: Use `com.paytm.utils.merchant.GiftVoucher`, NOT `scripts.GiftVoucher` (test-scoped one exists but is wrong).
