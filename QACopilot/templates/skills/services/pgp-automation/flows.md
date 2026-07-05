# Business Flows: pgp_automation

**Purpose:** Core end-to-end payment gateway flows implemented in `pgp_automation`.
These validate the full Paytm PG checkout cycle across UI, API, and DB layers.

---

## Core Flows

### Flow 1: Standard PG Web Checkout — Card (Happy Path)

**Preconditions:**
- User available in `Label.LOGIN` pool
- HDFC test card (`PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD`) active in env

**Steps:**
1. `userManager.getForWrite(Label.LOGIN)`
2. `new OrderFactory.PGOnly(MerchantType.PGOnly, theme).setTXN_AMOUNT("10").build()`
3. `checkoutPage.createOrder(orderDTO)` → cashier UI opens
4. Build `PaymentDTO` with `setCreditCardNumber` / `setExpMonth` / `setExpYear` / `setCvvNumber`
5. `cashierPage.payBy(Constants.PayMode.CC, paymentDTO)`
6. `new ResponsePage()` → `waitUntilLoads()` → validate status + respCode → `assertAll()`
7. `new TxnStatus(mid, orderId)` → `executeUntilNotPending()` → validate → `AssertAll()`

**Test type:** E2E (UI + API)
**Priority:** P0

---

### Flow 2: Standard PG Web Checkout — ICICI NB (Happy Path)

**Preconditions:**
- User available in `Label.LOGIN` pool

**Steps:**
1. Build order with `OrderFactory.PGOnly(MerchantType.PGOnly, theme)`
2. `cashierPage.payBy(PayMode.NB, new PaymentDTO().setBankName("ICICI Bank"))`
3. `ResponsePage` → `validatePaymentMode("NB")` + `validateRespCode("01")` + `assertAll()`
4. `TxnStatus` → `validateGatewayName(Gateway.ICICI.toString())` + `validateBankName(Bank.ICICINB.toString())` + `AssertAll()`

**Test type:** E2E (UI + API)
**Priority:** P0

---

### Flow 3: PCF ICICI NB Checkout (Happy Path)

**Preconditions:**
- User with PCF entitlement in `Label.LOGIN`
- `MerchantType.PPBL_NB_PCF` merchant configured in env

**Steps:**
1. `new OrderFactory.Hybrid(MerchantType.PPBL_NB_PCF, theme, user).setTXN_AMOUNT("10").build()`
2. `cashierPage.tabNetBanking().click()` → `dropdownNB().selectByValue("ICICI")` → `buttonPGPayNow().click()`
3. `ResponsePage` → `validatePaymentMode("NB")` + `validateGatewayName("ICICI")` + `assertAll()`
4. `TxnStatus` → `validateGatewayName(Gateway.ICICI.toString())` + `validateBankName(Bank.ICICINB.toString())` + `AssertAll()`

**Test type:** E2E (UI + API)
**Priority:** P0

---

### Flow 4: PG Checkout — Negative Path

**Preconditions:** None special

**Steps:**
1. Build order with invalid input (e.g. zero amount, bad MID)
2. Attempt checkout
3. Assert failure status/respCode from `ResponsePage` or `TxnStatus`

**Expected outcome:** Transaction fails with appropriate error code
**Test type:** E2E or API
**Priority:** P1

---

### Flow 5: API-only — GetPaymentStatus

**Preconditions:** Order exists in system (from prior E2E or fixture)

**Steps:**
1. `new GetPaymentStatusDTO.Builder(orderId, Constants.MerchantType.PGOnly).build()`
2. `new GetPaymentStatus(dto).execute()` → `jsonPath()`
3. Assert `body.resultInfo.resultStatus` (NOT root-level `STATUS`)

**Test type:** API
**Priority:** P1

---

## State Machine: PG Payment

```
[User acquires SSO token]
       │
       ▼
[Order created — OrderFactory → checkoutPage.createOrder]
       │
       ▼
[Cashier UI opened — CashierPageFactory.getCashierPage(theme)]
       │
       ├──[CC]──► [payBy(CC, PaymentDTO)] ──► [ResponsePage TXN_SUCCESS] ──► [TxnStatus TXN_SUCCESS]
       │
       ├──[NB]──► [payBy(NB, setBankName("ICICI Bank"))] ──► [ResponsePage] ──► [TxnStatus TXN_SUCCESS]
       │
       └──[PCF NB]──► [tabNetBanking → dropdownNB → buttonPGPayNow]
                           │
                           ├──[success]──► [ResponsePage TXN_SUCCESS] ──► [TxnStatus TXN_SUCCESS]
                           └──[failure]──► [ResponsePage TXN_FAILURE] ──► [TxnStatus TXN_FAILURE]
```

---

## Config Dependencies

- `localconfig.properties`: `pgp.host`, env-specific MID/key values
- `Constants.MerchantType.*` — all merchant type constants (never hardcode MID strings)
- `LocalConfig.ENV_NAME` — environment prefix for unique order IDs

---

## Key Test Classes (reference)

| Suite area | Class |
|------------|-------|
| Generic PG checkout | `scripts.PGOnly` |
| CheckoutJS sanity | `scripts.Native.checkoutjs.UISanityCheckoutJS` |
| PCF ICICI NB redirect | `scripts.UI.redirectionalflowP0NewCases` |
| NB PG2 smoke | `scripts.api.NetBanking.NBPG2` |

---

## Regression Risk Areas

- `scripts.PGOnly` — generic PG checkout; many suite XMLs reference it
- `scripts.Native.checkoutjs.UISanityCheckoutJS` — CheckoutJS NB sanity
- `scripts.UI.redirectionalflowP0NewCases` — PCF ICICI NB redirect flow
