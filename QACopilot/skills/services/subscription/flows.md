# Business Flows: Subscription Service (pgp_automation)

**Purpose:** Defines all subscription-related flows tested in `pgp_automation` — first request creation, renewal, native API flows, bank mandates (E-mandate, P-mandate), postpaid subscriptions, blink checkout, double OTP, and field-level negative validations. Use this before generating test specs for any subscription scenario.

---

## Service Overview

The Subscription service lets merchants create recurring payment contracts with customers. A two-phase flow is used: **First Request** (customer pays and card/wallet is stored, subscription contract created) followed by merchant-initiated **Renewal** calls (charged against the stored instrument without customer interaction). The service supports CC/DC, PPI (Paytm Wallet hybrid), Wallet-Only, Bank Mandate (E-mandate and P-mandate), UPI-based mandates, and Postpaid as payment modes.

---

## Key Concepts

| Term | Meaning |
|------|---------|
| `subsId` | Unique subscription contract ID returned in `body.subscriptionId` (InitTxn) or `SUBS_ID` (TxnStatus) |
| `txnToken` | Short-lived token from InitTxn used to open the cashier session |
| `AMOUNT_TYPE` | `FIX` (fixed deduction) or `VARIABLE` (up-to max amount) |
| `FREQUENCY_UNIT` | `DAY`, `WEEK`, `MONTH`, `YEAR`, `ONDEMAND` |
| `requestType` | `NATIVE_SUBSCRIPTION` (general) or `NATIVE_MF_SIP` (mutual fund SIP — bank mandate only) |
| `payment_type` | DB column in `subs_payment_detail`: `FIRST_REQUEST` or `RENEWAL` |
| PreNotify | Merchant API call to notify Paytm of upcoming renewal (required for enhanced/wallet-only flows before renew) |
| SI Hub | Standing Instruction Hub — CC/DC native flows are deprecated post-SI Hub release; PPI and Bank Mandate flows remain active |

---

## Merchant Types Used

| MerchantType Constant | Subscription Mode | Notes |
|----------------------|-------------------|-------|
| `Subscription_PGOnly` | CC / DC | Standard PG merchant, gateway = HDFC |
| `SUBSCRIPTION_PPI` | PPI (Wallet + Card hybrid) | AddnPay type |
| `SUBSCRIPTION_ADDNPAY` | PPI native | Used in native PPI flows |
| `SUBSCRIPTION_WALLET_ONLY` | Wallet-Only | Customer pays via wallet first; fallback to CC/DC/UPI/NB if insufficient |
| `SUBSCRIPTION_WALLET_LIMIT` | PPI with OTP double-auth | `subs_wallet_limit=Y` preference |
| `BANK_MANDATE` | P-Mandate | Paper mandate, KOTAK bank in tests |
| `UPI_MUTUAL_MF` | E-Mandate | Electronic mandate, HDFC bank in tests |
| `MF_SIP_NEW_MID` | NATIVE_MF_SIP | Mutual fund SIP mandates |
| `SUBSCRIPTION_POSTPAID` | Paytm Postpaid (PAYTM_DIGITAL_CREDIT) | `ENABLE_POSTPAID_ON_SUBSCRIPTIONS` preference required |
| `Subscription_Pg2_MID1` | Wallet-Only (enhanced) | Used in wallet-only renewal edge cases |
| `PG2_SUBS_NATIVE` | PPI native (default flow) | Used in default PPI first request |
| `SUBSCRIPTION_PG2_LATEST_ALL` | PPI enhanced with all modes | Used in revamp theme tests |

---

## Flow 1: Subscription First Request — CC/DC (Default Flow)

**Classes:** `scripts.subscription.subscriptionFirstRequest.defaultFlows.SubscriptionViaCcDc`
**Merchant:** `MerchantType.Subscription_PGOnly`
**Gateway:** HDFC

**Preconditions:**
- User in `Label.BASIC` pool
- `SavedCardHelpers.deleteSavedCard(user)` called to clear stale cards
- `payMode` parameter set to `"CC"` or `"DC"` (via `@BeforeClass`)

**Steps:**
1. `userManager.getForWrite(Label.BASIC)`
2. `SavedCardHelpers.deleteSavedCard(user)`
3. `new OrderFactory.SubscriptionCC_DC(MerchantType.Subscription_PGOnly, theme, user).build()`
4. `checkoutPage.createOrder(orderDTO)` — opens Paytm cashier
5. `CashierPageFactory.getCashierPage(theme).payBy(PayMode.valueOf(payMode))`
6. `new ResponsePage().waitUntilLoads()`
7. `new TxnStatus(mid, orderId).executeUntilNotPending()`
8. Assert TxnStatus fields (see assertion pattern below)
9. `subsId = txnStatus.getResponse().getSUBS_ID()`
10. `PGPHelpers.executeUntilAcquirementIdNotFound(subsId, orderId)` — assert non-null/non-empty
11. `PGPHelpers.getSavedCardId(subsId)` — assert non-null/non-empty

**TxnStatus Assertion Pattern (CC/DC):**
```
validateStatus("TXN_SUCCESS")
validateTxnType("SALE")
validateGatewayName("HDFC")        // Gateway.HDFC.toString()
validateRespCode("01")
validateRespMsg("Txn Successful.")
validateBankName("HDFC Bank")      // Bank.HDFC.toString()
validatePaymentMode(payMode)       // "CC" or "DC"
validateRefundAmnt("0.00")
validateSubsid(ValidationType.NON_EMPTY)
```

**Proof of subscription creation:**
- `SUBS_ID` is non-empty in TxnStatus response
- `acquirement_id` non-null/non-empty (from `subs_payment_detail` table via `executeUntilAcquirementIdNotFound`)
- `saved_card_id` non-null/non-empty (confirms card was stored for future renewals)

**Test type:** E2E (UI + API + DB)
**Priority:** P0

---

## Flow 2: Subscription First Request — CC/DC (Enhanced Flow)

**Class:** `scripts.subscription.subscriptionFirstRequest.enhancedFlows.SubscriptionViaCcDc`
**Merchant:** `MerchantType.Subscription_PGOnly`
**Theme default:** `enhancedweb`

**Difference from default flow:**
- Uses `Label.BASIC` (same) but default theme is `enhancedweb` instead of `merchant4`
- Has additional native API helper layer: `validateSuccessInitiateSubscription(InitTxnDTO)` wrapping `NativeHelpers.initiateNativeSubscription()`
- Adds `execute_validateFetchPaymentOption()` helper to verify pay-mode isDisabled status in FetchPaymentOptions API
- Includes `MandateAccountDetails` for bank mandate flows within the same class
- Validates `body.otpAuthorised` flag for wallet-limit merchants
- Explicit `NativeHelpers.assertRedisKeysNotPresent(txnToken)` cleanup assertion after payment

**Saved card negative case:**
- `cardNotSupportedMsg = "This card is not supported for subscription payments"` — verified when unsupported BIN is used

**Steps:** Same as Flow 1 but with `theme = "enhancedweb"` / `"enhancedwap"`.

**Test type:** E2E (UI + API + DB)
**Priority:** P0

---

## Flow 3: Subscription First Request — PPI/Wallet Hybrid (Default Flow)

**Class:** `scripts.subscription.subscriptionFirstRequest.defaultFlows.SubscriptionViaPpi`
**Merchant:** `MerchantType.PG2_SUBS_NATIVE` (w/o saved card) or `MerchantType.SUBSCRIPTION_PPI` (with saved card)
**Gateway:** WALLET

**Preconditions:**
- User in `Label.BASIC` pool with login capability
- `WalletHelpers.modifyBalance(user, txnAmount - 1.00)` — set wallet balance 1 rupee below order amount so the remaining ₹1 comes from card (AddnPay behavior)

**Steps:**
1. `SavedCardHelpers.deleteSavedCard(user)`
2. `WalletHelpers.modifyBalance(user, Double.valueOf(orderDTO.getTXN_AMOUNT()) - 1.00)`
3. `checkoutPage.createOrder(orderDTO)` → `cashierPage.login(user)` (login required for PPI)
4. `cashierPage.payBy(PayMode.PPI)` or `PayMode.SAVED_CARD` with PaymentDTO
5. Assert TxnStatus + `validatePaymentMode("PPI")` + `validateGatewayName("WALLET")`

**TxnStatus assertion (PPI):**
```
validateStatus("TXN_SUCCESS")
validateGatewayName("WALLET")
validateRespCode("01")
validateRespMsg("Txn Successful.")
validateBankName("WALLET")
validatePaymentMode("PPI")
validateRefundAmnt("0.00")
validateSubsid(ValidationType.NON_EMPTY)
```

**Proof of subscription:** `acquirement_id` non-null + `saved_card_id` non-null

**Test type:** E2E (UI + API + DB)
**Priority:** P0

---

## Flow 4: Subscription First Request — Wallet-Only (Default Flow)

**Class:** `scripts.subscription.subscriptionFirstRequest.defaultFlows.SubscriptionViaWalletOnly`
**Merchant:** `MerchantType.SUBSCRIPTION_WALLET_ONLY`
**Gateway:** WALLET

**Key behavior:** Customer pays via wallet. If wallet balance is insufficient, the deficit can be topped up via CC, DC, UPI, or NB at the time of first request. The subscription mode is still recorded as `PPI` in TxnStatus regardless of which backup instrument is used.

**Sub-cases:**
| Test | Setup | Behavior |
|------|-------|----------|
| `PGP_180` | Sufficient wallet balance | Pay via `PayMode.WALLET` directly |
| `PGP_181` | Insufficient balance | Fall back to `PayMode.CC` |
| `PGP_182` | Insufficient balance | Fall back to `PayMode.DC` |
| `PGP_183` | Insufficient balance | Fall back to `PayMode.UPI` |
| `PGP_184` | Insufficient balance | Fall back to `PayMode.NB` (ICICI bank) |

**Note (enhanced flow difference):** In enhanced flow, `PGPHelpers.getSavedCardId(subsId)` is asserted to be **null** for wallet-only — no card is stored. In default flow this assertion is also present.

**Test type:** E2E (UI + API + DB)
**Priority:** P1

---

## Flow 5: Subscription Renewal — CC/DC (Enhanced Flow)

**Class:** `scripts.subscription.subscriptionRenewal.enhancedFlows.SubscriptionRenewalViaCcDc`
**Merchant:** `MerchantType.Subscription_PGOnly`

**Preconditions:**
- A valid subscription must exist (`subsId` from first request)
- User in `Label.LOGIN` pool (login required during first request step)

**Steps (full end-to-end):**
1. Execute first request (identical to Flow 2) → capture `subsId`
2. Assert `acquirement_id` non-null + `saved_card_id` non-null post first request
3. Capture initial subscription date: `String initialDate = PGPHelpers.getSubsDate(subsId)`
4. Build renewal DTO:
   ```java
   RenewSubscriptionDTO renewSubscriptionDTO = new RenewSubscriptionDTO.Builder(merchantType.getId(), subsId, txnAmount)
       .setMerchantKey(merchantType.getKey())
       .build();
   ```
5. `new RenewSubscription(renewSubscriptionDTO).execute()` — server-to-server API call (no UI)
6. Assert `body.resultInfo.resultMsg` equals `"Subscription Txn accepted."`
7. Assert `PGPHelpers.executeUntilAcquirementIdNotFound(subsId, orderId)` non-null
8. Assert `PGPHelpers.executeToFetchStatusInPaymentDetails(subsId, orderId)` equals `"ACTIVE"`
9. Capture new subscription date: `String renewalDate = PGPHelpers.getSubsDate(subsId)`
10. `compareSubdatesafterRenewal(initialDate, renewalDate)` — renewal date must be later (PGP-17952)

**Renewal failure case (PGP-18487 — BUG group):**
- Delete saved card post first request: `SavedCardHelpers.deleteSavedCard(user)`
- Build `OrderFactory.SubscriptionRenew` and call `PGPHelpers.executeProcessTransaction(renewOrderDto)`
- Assert `RESPMSG` equals `"Invalid stored card id."`

**Multiple renewal within grace period (PGP_203):**
- After first successful renewal, a second renewal attempt in the same grace period must return error message `"New Subs renewal order id is already created for this date."` or similar (see `successMessage` vs second attempt failure).

**Test type:** API (server-to-server renewal) + DB
**Priority:** P0

---

## Flow 6: Subscription Renewal — CC/DC (Default Flow)

**Class:** `scripts.subscription.subscriptionRenewal.defaultFlows.SubscriptionRenewalViaCcDc`

**Difference from enhanced flow:**
- Uses `OrderFactory.SubscriptionRenew` + `PGPHelpers.executeProcessTransaction()` for renewal (S2S HTTP call) instead of `RenewSubscription` native API
- Validates `RESPMSG` equals `"Subscription Txn accepted."` in JSON response
- No subscription date comparison (no `PGP-17952` assertion)
- DC renewal disabled (commented out — DC paymode not configured on test merchant)

**Renewal API used:** `PGPHelpers.executeProcessTransaction(renewOrderDto)` → checks `jsonPath.get("RESPMSG")`

**Test type:** E2E + API
**Priority:** P1

---

## Flow 7: Subscription Renewal — PPI (Enhanced Flow)

**Class:** `scripts.subscription.subscriptionRenewal.enhancedFlows.SubscriptionRenewalViaPpi`
**Merchant:** `MerchantType.SUBSCRIPTION_PPI`

**Preconditions:**
- User in `Label.BASIC` + `Label.LOGIN` pool
- `WalletHelpers.modifyBalance(user, ...)` called before renewal

**Renewal edge cases:**

| Test | Setup | Expected RESPMSG |
|------|-------|-----------------|
| `PGP_220` | Subscription end date modified to yesterday | `"The subscription has already expired"` |
| `PGP_214` | Start date moved back > (grace days + 2) months | `"Payment Request date is not as per the subscription contract"` |
| `PGP_212` | Start date moved back 1 month + 2 days | `"Subscription Txn accepted."` (success within grace) |
| `PGP_210` | Multiple renewals in same grace period | Second attempt returns existing orderId with failure |

**DB manipulation helpers used:**
- `PGPHelpers.modifySubscriptionEndDate(Long subsId, LocalDateTime newDate)`
- `PGPHelpers.modifySubscriptionStartDate(Long subsId, LocalDateTime newDate)`

**Proof of renewal:** `PGPHelpers.executeToFetchStatusInPaymentDetails(subsId, orderId)` equals `"ACTIVE"`

**Test type:** API + DB
**Priority:** P1

---

## Flow 8: Subscription Renewal — Wallet-Only (Enhanced Flow)

**Class:** `scripts.subscription.subscriptionRenewal.enhancedFlows.SubscriptionRenewalViaWalletOnly`
**Merchants:** `MerchantType.SUBSCRIPTION_WALLET_ONLY` (retry cases), `MerchantType.Subscription_Pg2_MID1` (expiry/grace cases)

**Retry count behavior (PGP_217 and PGP_215):**
- Order built with `setSUBS_RETRY_COUNT("1")`
- First renewal with insufficient wallet → payment status `"FAIL"` in DB
- Second renewal attempt: `"Subscription Renewal Rejected."` (retry count exhausted) or `"Retry count for payment request in this cycle has been exhausted"`

**Wallet-only renewal PreNotify dependency (PGP_213):**
- After grace period expiry with `Subscription_Pg2_MID1`, renewal returns: `"Prenotify not found for subscriptionId of this transaction date and amount"`
- This means **PreNotify API must be called before renewal** for wallet-only enhanced merchants

**Renewal edge cases:**

| Test | Expected RESPMSG |
|------|-----------------|
| After contract expiry | `"The subscription has already expired"` |
| After grace period without PreNotify | `"Prenotify not found for subscriptionId of this transaction date and amount"` |
| Within grace period | `"Subscription Txn accepted."` |
| Retry count exhausted | `"Subscription Renewal Rejected."` |

**Test type:** API + DB
**Priority:** P1

---

## Flow 9: Native Subscription — ProcessSubscription API (NativeProcessSubscription)

**Class:** `scripts.Native.subscription.NativeProcessSubscription`
**Author:** Tarun / Ankur QA

This class implements the **full native API flow** replacing the old UI-first approach. CC/DC native flows are deprecated after SI Hub release — only PPI and Bank Mandate native flows remain active.

### Sub-flow 9a: Native PPI Subscription (TC_NPS005)

**Merchant:** `MerchantType.SUBSCRIPTION_ADDNPAY`

**Steps:**
1. `InitTxnDTO.Builder(user.ssoToken(), merchant)` with:
   - `setSubscriptionPaymentMode("PPI")`
   - `setSubsPPIOnly("Y")`
   - `setSubscriptionAmountType("VARIABLE")`
   - `setSubscriptionFrequency("1")`
   - `setSubscriptionFrequencyUnit("MONTH")`
   - `setSubscriptionGraceDays("5")`
   - `setRequestType("NATIVE_SUBSCRIPTION")`
2. `NativeHelpers.initiateNativeSubscription(initTxnDTO)` → assert `resultStatus="S"`, `resultCode="0000"`, `resultMsg="Success"`
3. Extract `txnToken` and `subscriptionId` from response
4. `WalletHelpers.modifyBalance(user, txnAmount)`
5. `NativeHelpers.fetchPaymentOptionResponse(txnToken, mid, orderId)` → assert `PayMethodType.BALANCE` is not disabled
6. `new OrderFactory.SubscriptionNative(merchant, orderId, txnToken, PayMethodType.BALANCE, subsId).setAUTH_MODE("USRPWD").build()`
7. `checkoutPage.createNativeOrder(orderDTO, isNativePlus)`
8. `PGPHelpers.getTxnStatus(mid, orderId)` → assert success assertions
9. DB assertions:
   - `executeUntilSubsContractNotFound("subcription_start_date", subsId, orderId)` contains today's date
   - `executeUntilSubsPaymentInfoNotFound("acquirement_id", subsId, orderId)` non-null
   - `executeUntilSubsPaymentInfoNotFound("status", subsId, orderId)` equals `"ACTIVE"`
10. `NativeHelpers.assertRedisKeysNotPresent(txnToken)` — confirms txnToken evicted from Redis

### Sub-flow 9b: Zero Amount PPI-Y (wallet < ₹1)

**Merchant:** `MerchantType.SUBSCRIPTION_WALLET_ONLY`
**Tests:** `VerifyZeroAmtPaymentWithWalletBalanceLessThanOneNativePPIY`, `VerifyZeroAmtPaymentWithWalletBalanceLessThanOneNativePPIN`

- `setTxnValue("0")` with `setSubsPPIOnly("Y")` or `"N"`
- Wallet set to `0.50` (below ₹1 threshold)
- Cashier shows wallet checkbox **disabled** + pay button text `"ADD Rs 0.50 TO PAY"`
- User falls back to DC → TxnStatus shows `txnAmount="1.00"` (minimum top-up), `paymentMode="PPI"`, `gatewayName="WALLET"`

### Sub-flow 9c: Zero Amount PPI-Y with SubsOnWallet Preference

**Merchant:** `MerchantType.SUBSCRIPTION_WALLET_LIMIT`
- Same as 9b but `setSubsPPIOnly("Y")` — wallet limit preference enabled on merchant
- Verifies the same top-up behavior

**BIN constants used:**
- CC BIN: `471865`
- DC BIN: `444433`

**Test type:** API + UI + DB + Redis
**Priority:** P0

---

## Flow 10: Native Renewal (ProcessRenewSubscription)

**Class:** `scripts.Native.subscription.ProcessRenewSubscription`

CC/DC renewal native flows are deprecated post-SI Hub. Only PPI renewal remains enabled.

### Sub-flow 10a: Native PPI Renewal (TC_NRS001_ProcessRenewSubs_VAR_PPI_MONTH)

**Merchant:** `MerchantType.Subscription_PGOnly`

**Steps:**
1. Create subscription via `CreateSubscription(initTxnDTO, merchant).paymethodType(PayMethodType.PPI).pay()`
2. Capture `subscription.getSubsId()`
3. `new RenewSubscriptionDTO.Builder(merchant.getId(), subsId, txnAmount).setMerchantKey(merchant.getKey()).build()`
4. `new RenewSubscription(renewSubscriptionDTO).execute()`
5. Assert `body.resultInfo.resultStatus` equals `"S"`
6. DB assertions via `PGPHelpers.executeUntilSubsPaymentInfoNotFound(...)`:
   - `payment_type` equals `"RENEWAL"`
   - `status` equals `"ACTIVE"`
   - `acquirement_id` non-null

**Test type:** API + DB
**Priority:** P0

---

## Flow 11: Bank Mandate — Subscription Mandate (SubsMandate)

**Class:** `scripts.Native.bankmandate.SubsMandate`

Bank mandates are used for mutual fund SIP (MF_SIP) and standard subscription where payment mode is `BANK_MANDATE`.

### Sub-flow 11a: Token and SubsId Generation — NATIVE_MF_SIP

**Merchant:** `MerchantType.MF_SIP_NEW_MID`

**Steps:**
1. `InitTxnDTO.Builder(null, merchant)` (no SSO token — anonymous user)
   - `setSubscriptionPaymentMode("BANK_MANDATE")`
   - `setSubscriptionFrequencyUnit("ONDEMAND")`
   - `setRequestType("NATIVE_MF_SIP")`
2. `NativeHelpers.initiateNativeSubscription(initTxnDTO)` → assert `resultStatus="S"`, `resultCode="0000"`

### Sub-flow 11b: Token and SubsId Generation — NATIVE_SUBSCRIPTION with ExtendInfo

**Merchant:** `MerchantType.Subscription_PGOnly`

- Same as 11a but `requestType = "NATIVE_SUBSCRIPTION"`
- Includes `ExtendInfo` with `OrderAdditionalInfo` (MName, MID, Mcc, MLogo) — used for merchant display on checkout

### Sub-flow 11c: Negative — Null Amount

**Merchant:** `MerchantType.BANK_MANDATE`

- `setTxnValue(null)` → `resultStatus="F"`, `resultCode="1007"`

**Test type:** API
**Priority:** P1

---

## Flow 12: Bank Mandate — E-Mandate (Emandate)

**Class:** `scripts.Native.bankmandate.Emandate`
**Author:** Gagandeep / Ankur QA
**Merchant:** `MerchantType.UPI_MUTUAL_MF`
**Request Type:** `NATIVE_MF_SIP`
**Bank (test):** HDFC (channelCode)

E-Mandate = electronic mandate registration via bank's net banking / debit card. Mandate is registered online; NPCI processing is asynchronous.

### E-Mandate Lifecycle:

```
InitTxn → createNativeOrder (mandate form) → AUTHORIZED / NPCI_PENDING
         → SubsMandateCallback("ACTIVE") → ACTIVE / ACTIVE
         → RenewSubscription → renewal billed
```

### Sub-flow 12a: Status after InitTxn (TC_EM001)

- After `initiateNativeSubscription` only (no payment yet)
- `subs_contract_v2.status` = `INIT`
- `subs_payment_detail.status` = `INIT`
- `subs_payment_detail.payment_type` = `FIRST_REQUEST`

### Sub-flow 12b: Status after Mandate Registration (TC_EM002)

- After `createNativeOrder` with HDFC channelCode
- `ResponsePage.validateStatus("TXN_SUCCESS").validateRespMsg("SUCCESS").validateRespCode("3006")`
- `subs_contract_v2.status` = `AUTHORIZED`
- `subs_contract_v2.sub_status` = `NPCI_PENDING` — awaiting NPCI confirmation

### Sub-flow 12c: Status after ACTIVE Callback (TC_EM003)

- `new SubsMandateCallback(subsId, "ACTIVE").execute()` → assert `resultInfo.code` = `"3006"`
- `subs_contract_v2.status` = `ACTIVE`
- `subs_contract_v2.sub_status` = `ACTIVE`
- `subs_payment_detail.status` = `ACTIVE`

### Sub-flow 12d: E-Mandate Renewal (TC_EM004)

- After callback activation, build `RenewSubscriptionDTO` with:
  - `setTxnAmount("2")`
  - `setRequestType("SUBS_RENEWAL_MF_SIP")` — specific renewal request type for MF SIP
- `new RenewSubscription(renewSubscriptionDTO).execute()` → assert `body.resultInfo.resultStatus` = `"S"`

**E-Mandate bank display name assertion:**
- `VerifyBankNameinFPOEMandateForNATIVE_MF_SIP` — FetchPaymentOptions response channelName must match `display_name` from DB (not raw bank name). Used for UI display correctness.

**Test type:** API + DB
**Priority:** P0

---

## Flow 13: Bank Mandate — P-Mandate (Pmandate)

**Class:** `scripts.Native.bankmandate.Pmandate`
**Author:** Gagandeep / Ankur QA
**Merchant:** `MerchantType.BANK_MANDATE`
**Bank (test):** KOTAK (channelCode)

P-Mandate = paper/physical mandate. Customer submits a signed paper form. Status is initially `IN_AUTHORIZATION` / `PPBL_PENDING` until the bank processes it.

### P-Mandate Lifecycle:

```
InitTxn → createNativeOrder (mandate form) → IN_AUTHORIZATION / PPBL_PENDING (subs_contract_v2)
                                           → INIT (subs_payment_detail)
         → SubsMandateCallback("ACTIVE") → ACTIVE / ACTIVE (both tables)
         → PMandateDownload → PMandateUpload (physical upload flow)
         → RenewSubscription → renewal billed
```

### Sub-flow 13a: Status after Registration (TC_PM001)

- `createNativeOrder` with `setChannelCode("KOTAK")`
- `ResponsePage.validateStatus("TXN_SUCCESS").validateRespCode("3006")`
- `subs_contract_v2.status` = `IN_AUTHORIZATION`
- `subs_contract_v2.sub_status` = `PPBL_PENDING`
- `subs_payment_detail.status` = `INIT` (payment not yet authorized)

### Sub-flow 13b: Status after ACTIVE Callback (TC_PM002)

- `SubsMandateCallback(subsId, "ACTIVE").execute()` → `resultInfo.code` = `"3006"`
- `subs_contract_v2.status` = `ACTIVE`
- `subs_contract_v2.sub_status` = `ACTIVE`
- `subs_payment_detail.status` = `ACTIVE`

### Sub-flow 13c: P-Mandate Renewal (TC_PM003)

- `RenewSubscriptionDTO.Builder(merchant.getId(), subsId, txnAmount)` with `setRequestType("SUBS_RENEWAL_MF_SIP")`
- Assert `body.resultInfo.resultStatus` = `"S"`

### Sub-flow 13d: Upload/Download Flow (TC_PM004)

- After registration: `new PMandateDownload(subsId, merchantId).execute()` → `body.resultInfo.code` = `"3006"`, `body.resultInfo.status` = `"SUCCESS"`
- Then: `new PMandateUpload(subsId, merchantId).execute()` → same assertions
- This simulates the bank processing the physical mandate form

**P-Mandate bank display name assertions:**
- `VerifyBankNameinFPOPMandateForNATIVE_MF_SIP` — PAPER_MANDATE mode; queries DB for `display_name` where `bank_type='PHYSICAL'`; compares against FetchPaymentOptions `channelName`
- `VerifyBankNameinFPOPMandateForNATIVE_SUBSCRIPTION` — same check for `NATIVE_SUBSCRIPTION` request type

**Difference between E-Mandate and P-Mandate:**

| Attribute | E-Mandate | P-Mandate |
|-----------|-----------|-----------|
| Bank (test) | HDFC | KOTAK |
| Post-registration contract status | `AUTHORIZED` | `IN_AUTHORIZATION` |
| Post-registration sub_status | `NPCI_PENDING` | `PPBL_PENDING` |
| Payment detail status (pre-callback) | `INIT` (implied from TC_EM001) | `INIT` |
| Mandate type in InitTxn | (default E_MANDATE) | `setmandateType("PAPER_MANDATE")` |
| Upload/Download step | Not applicable | `PMandateDownload` + `PMandateUpload` |

**Test type:** API + DB
**Priority:** P0

---

## Flow 14: Subscription Field Validations (Negative Cases)

**Class:** `scripts.subscription.subscriptionFirstRequest.defaultFlows.SubscriptionFieldValidations`
**Applies to:** All transaction types — `PGOnly`, `AddnPay` (PPI), `WalletOnly` (controlled via `transactionType` parameter)

| Test ID | Field | Value | Expected |
|---------|-------|-------|----------|
| PGP_10 | REQUEST_TYPE | blank | Cashier page opens (fallback graceful) |
| PGP_38 | REQUEST_TYPE | `"abcd"` | LostInSpace (Oops) page shown |
| PGP_39 | ORDER_ID | blank | `STATUS=TXN_FAILURE`, `RESPMSG=Invalid order id.`, `RESPCODE=309` |
| PGP_40 | ORDER_ID | duplicate | TXN_FAILURE, `RESPMSG=Duplicate order id`, `RESPCODE=325` |
| PGP_41 | MID | blank | Oops page shown |
| PGP_42 | MID | expired licensed MID | LostInSpace page |
| PGP_43 | INDUSTRY_TYPE_ID | `"abcd"` | Cashier page shown (soft-validation, Payment Schedule visible) |
| PGP_45 | CUST_ID | blank | Response contains `"Invalid CustID"` |
| PGP_46 | WEBSITE | blank | LostInSpace page |
| PGP_47 | WEBSITE | `"abcd"` | LostInSpace page |
| PGP_463 | CHANNEL_ID | blank | Response contains `"Something went wrong"` |
| PGP_462 / PGP_48 | TXN_AMOUNT | blank / `"abcd"` | LostInSpace page |
| PGP_51 | TXN_AMOUNT | `"abcd"` | LostInSpace page |
| PGP_52 | TXN_AMOUNT | `"FIX"` | LostInSpace page |
| PGP_14 | SUBS_FREQUENCY | blank | LostInSpace page |
| PGP_53 | SUBS_FREQUENCY | `"abcd"` | LostInSpace page |
| PGP_54 | SUBS_FREQUENCY_UNIT | `"abcd"` | OopsPage shown |
| PGP_15 | SUBS_FREQUENCY_UNIT | blank | OopsPage shown |
| PGP_55 | SUBS_ENABLE_RETRY | blank | LostInSpace page |
| PGP_16 | SUBS_START_DATE | blank | LostInSpace page |
| PGP_56 | SUBS_START_DATE > SUBS_EXPIRY_DATE | start after end | LostInSpace page |
| PGP_57 | SUBS_START_DATE = SUBS_EXPIRY_DATE | same date | Response contains `"Something went wrong"` |
| PGP_58 | SUBS_START_DATE < current date | yesterday | Response contains `"Invalid Subs Start date"` |
| PGP_59 | SUBS_EXPIRY_DATE = SUBS_START_DATE | today | Response contains `"Something went wrong"` |
| PGP_61 | STORE_CARD="" + CONNECTION_TYPE="" | both blank | Cashier page shows (fallback) |
| PGP_64 | SSO_TOKEN | blank | Cashier page shows (anonymous allowed) |
| PGP_65 | SSO_TOKEN | `"abcd"` (invalid) | TXN_FAILURE response |

**Page types:**
- `LostInSpacePage` — `imgLostInSpace().assertVisible()` — serious config errors
- `OopsPage` — `imgOops().assertVisible()` — field validation errors
- Cashier page — `"Paytm Secure Online Payment Gateway"` in response — non-fatal, recoverable

**Note:** Screenshot capture is disabled via `DriverManager.setCaptureScreenShot(false)` in `@BeforeMethod` for this class to avoid noise from intentional failures.

**Test type:** E2E (UI validation)
**Priority:** P2

---

## Flow 15: Double OTP Subscription (SubscriptionDoubleOTP)

**Class:** `scripts.SubscriptionDoubleOTP`
**Feature:** PGP-28989
**Sprint:** SPRINT37_0
**Author:** vidhi.gupta
**Merchant:** `MerchantType.SUBSCRIPTION_WALLET_LIMIT`

This flow handles the case where a merchant has `subs_wallet_limit=Y` preference, requiring wallet-limit OTP authorization before payment options are shown.

### API sequence:
1. `InitTxnDTO` with `setSubscriptionPaymentMode("PPI")` (or blank) and `setRequestType("NATIVE_SUBSCRIPTION")`
2. `NativeHelpers.initiateNativeSubscription(initTxnDTO)` → capture `txnToken`
3. First `FetchPaymentOption.execute()` → `body.otpAuthorised` = `"false"` (before OTP)
4. `new SendOTP(txnToken, user.mobNo(), merchantId, orderId).execute()`
5. `new ValidateOTP(txnToken, "123456", merchantId, orderId).execute()` — mock OTP `123456` used in test env
6. Second `FetchPaymentOption.execute()` → `body.otpAuthorised` = `"true"` (after OTP validated)

### Test cases:

| Test | Setup | `otpAuthorised` before | `otpAuthorised` after |
|------|-------|----------------------|----------------------|
| TC_SDO001 | wallet has balance | `false` | (no second call) |
| TC_SDO002 | `WalletHelpers.setZeroBalance(user)` | `false` | `true` |
| TC_SDO003 | `WalletHelpers.modifyBalance(user, 20.0)` — sufficient | `false` | `true` |

**Gotcha:** OTP value is hardcoded as `"123456"` — works only in sandbox where mock OTP is accepted. The comment in code notes: `"Validating OTP by Mock now and not retrieving from logs any 6 digit otp will work"`.

**Test type:** API
**Priority:** P1

---

## Flow 16: Blink Checkout Subscription (SubscriptionBlinkCheckout)

**Class:** `scripts.SubscriptionBlinkCheckout`
**Author:** Rohit
**UI Framework:** CheckoutJS (`CheckoutJsCheckoutPage`)

Blink Checkout = Paytm's JS-SDK based checkout embedded in merchant pages. Subscription creation goes through the same InitTxn → CheckoutJS session → payment flow.

### Sub-flow 16a: PPI via CheckoutJS (sC_VIA_PPI — active)

**Merchant:** `MerchantType.SUBSCRIPTION_PPI`
**Theme:** `checkoutjs_web_revamp`

**Steps:**
1. Generate `order_id = CommonHelpers.generateOrderId()`
2. `InitTxnDTO.Builder(user.ssoToken(), merchant)` with `setSubscriptionPaymentMode("PPI")`, `setSubscriptionAmountType("FIX")`, `setRequestType("NATIVE_SUBSCRIPTION")`, `setOrderId(order_id)`
3. `NativeHelpers.initiateNativeSubscription(initTxnDTO)` → capture `txnToken`
4. `WalletHelpers.modifyBalance(user, 10.00)`
5. `checkoutPage.loadMerchantConfig(initTxnDTO, theme)` → `config.data.setToken(txnToken)` → `config.data.setOrderId(order_id)`
6. `checkoutPage.createCheckoutJsOrder(config)` — opens CheckoutJS session
7. `cashierPage.checkBoxPPI().check()` — enable PPI payment option
8. `cashierPage.payBy(Constants.PayMode.WALLET)`
9. `ResponsePage.validateStatus("TXN_SUCCESS").validateSubsId(NON_EMPTY).validateRespCode("01").validatePaymentMode("PPI").assertAll()`

### Sub-flow 16b: CC via CheckoutJS (sC_VIA_CC01 — deprecated)

- Disabled after SI Hub release: `enabled = false`
- Was: `setSubscriptionPaymentMode("CC")`, `setSubscriptionAmountType("FIX")`, `setSubscriptionFrequencyUnit("DAY")`

### Sub-flow 16c: DC via CheckoutJS (sC_VIA_DC — deprecated)

- Same deprecation as CC

**Test type:** E2E (CheckoutJS UI + API)
**Priority:** P1

---

## Flow 17: Postpaid Subscription

**Classes:**
- `scripts.subscription.postpaid.subscriptionOnPostpaid`
- `scripts.PostpaidSubscription.PostpaidRenewSubs` (helper utility)

**Merchant:** `MerchantType.SUBSCRIPTION_POSTPAID`
**Payment Mode:** `PAYTM_DIGITAL_CREDIT` (Paytm Postpaid)
**Gateway:** `PAYTMCC`
**User pool:** `Label.POSTPAID`
**Hardcoded test number:** `9871142201` / password `888888`

**Merchant preference required:** `ENABLE_POSTPAID_ON_SUBSCRIPTIONS = Y`

### Sub-flow 17a: Basic Postpaid Subscription Creation

**Steps:**
1. `new OrderFactory.PospaidSubs(merchant, theme)` with:
   - `setSUBS_FREQUENCY_UNIT("ONDEMAND")`
   - `setTXN_AMOUNT("2")`
   - `setSUBS_MAX_AMOUNT("100")`
   - `setSUBS_AMOUNT_TYPE("VARIABLE")`
   - `setSUBS_GRACE_DAYS("0")`
2. `checkoutPage.createOrder(orderDTO)`
3. `cashierPage.signin("9871142201", "888888")` — explicit login (postpaid requires auth)
4. `cashierPage.payBy(Constants.PayMode.PAYTM_DIGITAL_CARD)`
5. `ResponsePage.validatePaymentMode("PAYTM_DIGITAL_CREDIT").validateGatewayName("PAYTMCC").validateSubsId(NON_EMPTY).assertAll()`
6. `TxnStatus.validateGatewayName("PAYTMCC").validatePaymentMode("PAYTM_DIGITAL_CREDIT").validateSubsid(NON_EMPTY).AssertAll()`

### Sub-flow 17b: PreNotify for Postpaid Subscription

- After subscription creation, capture `subsId` from ResponsePage
- `new PreNotify(MerchantType.SUBSCRIPTION_POSTPAID, "11", subsId).execute()`
- Assert `body.resultInfo.status` = `"SUCCESS"`

### Sub-flow 17c: Postpaid in FetchPaymentOptions

- Verify `ENABLE_POSTPAID_ON_SUBSCRIPTIONS` preference: `PGPHelpers.validate_MerchantPreference(mid, "ENABLE_POSTPAID_ON_SUBSCRIPTIONS", "Y")`
- `cashierPage.paymentContainer().getText()` must contain `"Paytm Postpaid"`

### Sub-flow 17d: TXN Amount > ₹15,000 Blocked

- `setTXN_AMOUNT("15001")`
- `ResponsePage.validateRespMsg("Amount exceeds maximum allowed amount for postpaid subscription, please try with another payment instrument.")`

### Sub-flow 17e: Postpaid Subscription with MONTH Frequency

- `setSUBS_FREQUENCY_UNIT("MONTH")` — same flow as ONDEMAND; validates frequency unit flexibility

### Sub-flow 17f: Kafka Notification (payloadPushedToKafkaTopicForPostpaidSubs)

- After creation, checks pod logs: `verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.subscription, orderId)`
- Log must contain `"Subscription payload pushed to kafka topic : POSTPAID_STATUS_NOTIFY_TOPIC"` and `"ACTIVATE"`

### Sub-flow 17g: OTP Validation Required

- `setPAYMENT_MODE_ONLY("PAYTM_DIGITAL_CREDIT")` in order
- `cashierPage.textBoxPhoneNumber().assertVisible()` — confirms OTP input field appears

### PostpaidRenewSubs utility (helper class, not a test itself):

```java
// Manipulate pre-notify dates in DB before renewal
PostpaidRenewSubs.modifyNotifyDatesInDB(paytmRefId)
// sets pre_notify_status='1', pre_notify_date=now-2days, pre_notify_txn_date=midnight today

// Execute renewal with request type
PostpaidRenewSubs.executeRenewalAndFetchOrderId(merchantType, subsId, txnAmount, "POSTPAID_RENEWAL")
// asserts body.resultInfo.resultMsg = "Subscription Txn accepted."
```

**Test type:** E2E (UI + API + Kafka)
**Priority:** P1

---

## Flow 18: Cashier Page Subscription Details Display

**Class:** `scripts.subscription.subscriptionFirstRequest.defaultFlows.SubscriptionViaCcDc` (PGP_2, PGP_22)
**Class:** `scripts.subscription.subscriptionFirstRequest.defaultFlows.SubscriptionViaPpi` (PGP_27)

These tests verify the subscription contract summary shown to users on the Cashier page before payment.

**Expected elements in `txnDetailsContainer`:**
- `"Payment Schedule"`
- `"Payment Interval"`
- `orderDTO.getSUBS_FREQUENCY() + " " + orderDTO.getSUBS_FREQUENCY_UNIT()` (e.g., `"1 MONTH"`)
- `"Recurring Amount"`
- `"Amount Type"`
- `": " + orderDTO.getSUBS_AMOUNT_TYPE()` (e.g., `": VARIABLE"`)
- `"Maximum Amount"`

**Applies to:** Both saved-card-present and no-saved-card scenarios.

**Test type:** UI
**Priority:** P2

---

## Subscription State Machine

```
InitTxn called
     │
     ▼
  [INIT] ──────────────────────────────────────────────────────────────────┐
  (subs_contract_v2 & subs_payment_detail)                                  │
     │                                                                       │
     │  createNativeOrder (Bank Mandate)                                     │
     ▼                                                                       │
[AUTHORIZED / NPCI_PENDING] (E-Mandate)                                     │
[IN_AUTHORIZATION / PPBL_PENDING] (P-Mandate)                               │
     │                                                                       │
     │  SubsMandateCallback("ACTIVE")                                        │
     ▼                                                                       │
  [ACTIVE / ACTIVE] ─────────────────────────────────────────────────────►  │
     │         ▲                                                             │
     │  RenewSubscription  (payment_type=RENEWAL)                           │
     ▼         │                                                             │
  [RENEWAL ACTIVE] ─────────────────────► [FAIL] (insufficient balance)     │
     │                                         │  retry exhausted           │
     ▼                                         ▼                            │
  [EXPIRED] (end date passed)          [SUBSCRIPTION RENEWAL REJECTED]      │
     │                                                                       │
     └───────────────────────────────────────────────────────────────────────┘
                                       (subsId no longer usable)
```

**For CC/DC standard flow:**
```
processTransaction (first request) → [ACTIVE] (saved card stored, acquirement_id set)
     → processTransaction (renewal) → [RENEWAL ACTIVE] → acquirement_id for renewal order set
```

---

## DB Tables Relevant to Subscriptions

| Table | Purpose | Key Columns | When to Query |
|-------|---------|-------------|---------------|
| `subs_contract_v2` | Main subscription contract | `status`, `sub_status`, `subcription_start_date`, `saved_card_id` | After first request creation; after callbacks |
| `subs_payment_detail` | Per-payment records (first + renewals) | `status`, `payment_type`, `acquirement_id` | After each payment attempt |
| `subs_pre_notify` | PreNotify records for upcoming renewals | `pre_notify_status`, `pre_notify_date`, `pre_notify_txn_date` | Before wallet-only renewal |

**PGPHelpers DB methods used in subscription tests:**

| Method | DB Query Target | Returns |
|--------|----------------|---------|
| `PGPHelpers.executeUntilSubsContractNotFound(field, subsId, orderId)` | `subs_contract_v2` | Field value string |
| `PGPHelpers.executeUntilSubsPaymentInfoNotFound(field, subsId, orderId)` | `subs_payment_detail` | Field value string |
| `PGPHelpers.executeUntilAcquirementIdNotFound(subsId, orderId)` | `subs_payment_detail.acquirement_id` | Non-null string |
| `PGPHelpers.getSavedCardId(subsId)` | `subs_contract_v2.saved_card_id` | String (null for wallet-only) |
| `PGPHelpers.executeToFetchStatusInPaymentDetails(subsId, orderId)` | `subs_payment_detail.status` | `"ACTIVE"` or `"FAIL"` |
| `PGPHelpers.getSubsDate(subsId)` | Subscription date in contract | Date string |
| `PGPHelpers.modifySubscriptionStartDate(Long subsId, LocalDateTime)` | Updates start date for renewal testing | — |
| `PGPHelpers.modifySubscriptionEndDate(Long subsId, LocalDateTime)` | Updates end date for expiry testing | — |
| `PGPHelpers.modifySubscriptionPreNotifyStatus(Long, String)` | Sets pre_notify_status | — |
| `PGPHelpers.modifySubscriptionPreNotifyDate(Long, LocalDateTime)` | Sets pre_notify_date | — |
| `PGPHelpers.modifySubscriptionPreNotifyTxnDate(Long, LocalDateTime)` | Sets pre_notify_txn_date | — |

---

## Enhanced Flow vs Default Flow Distinction

| Dimension | Default Flow | Enhanced Flow |
|-----------|-------------|---------------|
| Theme parameter default | `merchant4` | `enhancedweb` / `enhancedwap` |
| User pool (renewal) | `Label.BASIC` | `Label.LOGIN` |
| Renewal API | `PGPHelpers.executeProcessTransaction(renewOrderDto)` → checks `RESPMSG` string | `RenewSubscription(renewSubscriptionDTO).execute()` → checks `body.resultInfo.resultMsg` |
| Subscription date assertion | Not present | `compareSubdatesafterRenewal()` — ensures date advances (PGP-17952) |
| Error messages (renewal expired) | `"Validation failed"` | `"The subscription has already expired"` |
| After-grace error | `"Validation failed"` | `"Payment Request date is not as per the subscription contract"` |
| savedCardId (wallet-only) | Asserted non-null (default allows card) | Asserted **null** (wallet-only stores no card) |
| NativeHelpers usage | Minimal | Full: `fetchPaymentOptionResponse`, `isFetchPaymentOptionStatusMatched`, `assertRedisKeysNotPresent` |

---

## Feature Flags and Merchant Preferences

| Flag / Preference | Effect | How Tested |
|------------------|--------|------------|
| `ENABLE_POSTPAID_ON_SUBSCRIPTIONS = Y` | Paytm Postpaid shown in FetchPaymentOptions | `PGPHelpers.validate_MerchantPreference(mid, "ENABLE_POSTPAID_ON_SUBSCRIPTIONS", "Y")` |
| `subs_wallet_limit = Y` | Triggers Double OTP flow before payment options revealed | `MerchantType.SUBSCRIPTION_WALLET_LIMIT` |
| `SUBS_PPI_ONLY = Y` | Wallet-only mode (PPIY) — no card fallback allowed during registration | `setSubsPPIOnly("Y")` in InitTxnDTO |
| `SUBS_PPI_ONLY = N` | PPI hybrid mode (PPIN) — card fallback available | `setSubsPPIOnly("N")` |
| `SUBS_RETRY_COUNT` | Controls how many retries are allowed if renewal payment fails | `setSUBS_RETRY_COUNT("1")` in OrderFactory |

---

## Known Gotchas

1. **CC/DC native flows deprecated after SI Hub**: All tests using `PayMethodType.CREDIT_CARD` or `PayMethodType.DEBIT_CARD` in `NativeProcessSubscription` are commented out / disabled. Do not add new CC/DC native subscription tests.

2. **Mandate registration is not payment**: The first `createNativeOrder` for bank mandates returns `TXN_SUCCESS` with `respCode=3006` — this is mandate registration success, not a payment. `subs_payment_detail.status = INIT` confirms no money moved yet.

3. **Renewal requires PreNotify for wallet-only enhanced merchants**: With `Subscription_Pg2_MID1`, renewal after grace period without PreNotify returns `"Prenotify not found for subscriptionId..."`. Always call `PreNotify` before renewal in wallet-only enhanced flows.

4. **savedCardId is NULL for wallet-only subscriptions**: `PGPHelpers.getSavedCardId(subsId)` returns null in enhanced wallet-only tests. Asserting non-null here will fail — this is intentional and expected behavior.

5. **Double OTP uses mock OTP `123456`**: Real OTP retrieval from logs is commented out. In sandbox, any 6-digit OTP passes validation.

6. **Postpaid capped at ₹15,000**: TXN_AMOUNT > 15000 for postpaid subscription returns `"Amount exceeds maximum allowed amount..."` — validated in test `PostpaidNotAvailableForTXNAmtGreaterThan15000`.

7. **Subscription date must advance after renewal**: After a successful renewal, `PGPHelpers.getSubsDate(subsId)` must return a date later than the pre-renewal date (`compareSubdatesafterRenewal` assertion, PGP-17952). This catches regressions where renewal doesn't advance the cycle.

8. **Redis cleanup after native payment**: `NativeHelpers.assertRedisKeysNotPresent(txnToken)` must pass after native payment completion — confirms session tokens are evicted and not reusable.

9. **Duplicate ORDER_ID in subscriptions**: Returns `STATUS=TXN_FAILURE`, `RESPMSG=Duplicate order id`, `RESPCODE=325` — handled by `PGP_40` validation test.

10. **SUBS_START_DATE < current date**: Returns `"Invalid Subs Start date"` error, not an Oops page — subscription contracts cannot start in the past.

11. **E-Mandate sub_status flow**: After mandate registration, sub_status is `NPCI_PENDING` — it waits for NPCI async confirmation. Only after `SubsMandateCallback("ACTIVE")` does it become `ACTIVE`. P-Mandate equivalent is `PPBL_PENDING` before callback.

12. **MF SIP renewal request type**: For `NATIVE_MF_SIP` subscriptions, the renewal `RenewSubscriptionDTO` must use `setRequestType("SUBS_RENEWAL_MF_SIP")` — not the default renewal request type.

---

## Regression Risk Areas

- Any change to `InitTxn` API contract (fields, response shape) will break all subscription first-request tests
- Changes to `RenewSubscription` API response structure break renewal assertions
- `subs_contract_v2` schema changes break DB assertion helpers (`PGPHelpers.executeUntilSubsContractNotFound`)
- `subs_payment_detail` changes break `executeToFetchStatusInPaymentDetails` and `executeUntilAcquirementIdNotFound`
- `SubsMandateCallback` API changes break E-mandate and P-mandate lifecycle tests
- Merchant preference changes (`ENABLE_POSTPAID_ON_SUBSCRIPTIONS`) can silently break postpaid tests if preference is missing in test env
- Redis eviction policy changes will break `NativeHelpers.assertRedisKeysNotPresent` assertions
- SI Hub CC/DC deprecation: any re-enabling of CC/DC native flows requires updating test annotations and confirming SI Hub integration
