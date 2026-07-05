# Business Flows: EMI Service

**Service coverage:** EMI (Credit Card, Debit Card, Zero-Cost/Subvention, Bajaj Finserv, Brand-specific ROI)
**Test owners:** Deepak, Tarun, Gagandeep, Mayuri, Mehul Gupta, Lokesh Saxena, Ronika, Shwetank, Srinivas
**Primary Jira features:** PGP-16623, PGP-38226, PGP-46204, PGP-57665, PGP-58214, PGP-60033, PGP-60383, PAPR-5456

---

## Architecture Position

```
Merchant/App
     │
     ▼
[THEIA] ← InitTxn + offerApply/emiSubvention APIs
     │
     ├── [EMI Subvention Engine] (ads/v2/offer/apply)
     │       └── Applies brand-level offers, subvention plans
     ├── [Affordability Platform] (ats/v2/order/checkout)
     │       └── Locks in plan, validates tenure, creates checkout
     ├── [ProcessTxnV1 → Router → Insta]
     │       └── Bajaj Finserv OTP flow (InstaOTP + InstaAUTH)
     └── [Notification / Refund Facade]
             └── Item-level partial refunds for EMI new flow
```

**EMI types supported:**
- `STANDARD` — bank-charged interest, shown on card statement
- `SUBVENTION` (Zero Cost EMI) — merchant subsidizes interest; `emiType=SUBVENTION, subventionType=ZERO_COST, roi=0.0`
- `DEBIT_CARD` EMI — eligibility check required before offer display
- Bajaj Finserv — proprietary card/loan product, dedicated OTP + AUTH steps

---

## Merchant Types

| Constant | Purpose |
|---|---|
| `EMI` | Standard EMI-enabled merchant (CC + DC) |
| `EMI_DC` | EMI DC-only disabled merchant (used for negative cases) |
| `EMI_SUBVENTION` / `EMI_SUBVENTION_OFFERS` | Zero-cost EMI subvention |
| `EMI_DISCOVERY` | Used for OfferApply (TxnToken) tests |
| `EMI_NEW_FLOW` | New item-level checkout + refund flow |
| `EMI_OLD_FLOW` | Legacy EMI checkout path |
| `EMI_REG_CUSTOM_DISABLE` | CustomCheckout — PAR config disabled |
| `EMI_REG_CUSTOM_ENABLE` | CustomCheckout — PAR config enabled |
| `EMI_REG_RESTRICT_OFFER` | Restrict offer discovery (deviceIMEI + source tests) |
| `EMI_REG_FPO_UPI_CC_LITE` | FPO enablePaymentMode sub-type filtering |
| `EMI_EDC_LINK_MID_NEW` | Offline EDC merchant (modelID override tests) |
| `PG2_AMEX_EMI` | CheckEMIEligibility tests (ICICI + HDFC debit card) |
| `DIFFERENT_ROI_EMI` | Brand-specific ROI per bank |
| `NATIVE_EMI` | Native hybrid EMI path |
| `EMI_V1_CHECKOUT` | V1 Checkout path |
| `EMI_ON_TOKEN` | EMI payment using tokenized card |

---

## Test Card Data

| Card | Number | Notes |
|---|---|---|
| VISA HDFC EMI Credit Card | `4718650100010336` | Primary EMI card for most tests |
| AlternateID VISA | `4895380115392363` | CVV 545, Expiry 12/2029 — used in new flow |
| AlternateID RUPAY | `6080410000000001` | CVV 123, Expiry 12/2028 — CheckoutJS tests |
| MASTER ICICI Debit Card | `5166400031031058` | DC EMI eligibility |
| DINERS CC | `3612153445238802` | Expiry 02/2030 |
| Bajaj Finserv CC | `2030400200341578` | 6-month tenure, dedicated OTP flow |
| Bajaj Finserv CC alt | `2030400291909002` | Second Bajaj card |
| COFT VISA Token | `4718650100000195` | Tokenized VISA for saved-card EMI |

**Valid OTP for mock bank:** `123456` (Bajaj Finserv: `111111` for AUTH)

---

## EMI API Endpoints

| Endpoint | Class | Description |
|---|---|---|
| `POST /theia/api/v1/getEmiDetails` | `GetEMIDetails` | Fetch EMI plan details for a MID |
| `POST /theia/api/v1/checkEMIEligibility` | `CheckEMIEligibility` | Check DC EMI eligibility for a user |
| `POST /theia/api/v1/fetchEMIDetail` | Contract: `FetchEmiAPI.groovy` | Fetch EMI channels for txnToken |
| `POST /theia/api/v1/fetchEMIPaymentChannels` | `FetchPaymentChannels` | Fetch available EMI channels |
| `POST /theia/api/v1/emiSubvention/banks` | `ApiV1Bank` | List banks + EMI types (STANDARD/SUBVENTION) |
| `POST /theia/api/v1/emiSubvention/tenures` | `ApiV1Tenure` | Tenure plan details for a bank+cardType |
| `POST /theia/api/v1/emiSubvention/validateEmi` | `ApiV1Validate` | Validate chosen plan, get emiSubventionToken |
| `POST /theia/api/v1/OfferApply` (ads) | `OfferApply` | Apply EMI + bank offers, get unifiedOffersToken |

---

## Flow 1 — GetEMI Details API (`/theia/api/v1/getEmiDetails`)

**Source:** `EMISubvention.java`, `TestEmiDetails.java`, `RoiForEmiTransaction.java`

### JWT Authentication

The API uses a JWT signed with `LocalConfig.JWT_EMI_KEY`. The issuer **must** be `subvention` (not `ts`). Wrong issuer → `Token validation failed` (resultCode `2006` style).

```java
Map<String, String> tokenMap = new HashMap<>();
tokenMap.put("mid", mid);
String signature = PGPHelpers.createJsonWebToken(tokenMap, PGPHelpers.ISSUER.subvention, LocalConfig.JWT_EMI_KEY);
GetEMIDetailsRequest getEMIDetailsRequest = new GetEMIDetailsRequest(signature, mid);
```

### Happy Path — EMI Enabled Merchant

```
Input:  mid=MerchantType.EMI.getId(), JWT with issuer=subvention
Output: body.emiDetails[].channelCode ∈ [HDFC, ICICI, AMEX, BAJAJFN]
        body.emiDetails[].emiChannelInfos[].emiId (matches DB EMI_BRAND_MASTER)
        body.emiDetails[].emiChannelInfos[].interestRate
        body.emiDetails[].emiChannelInfos[].ofMonths
        body.emiDetails[].emiChannelInfos[].minAmount.value
        body.emiDetails[].emiChannelInfos[].maxAmount.value
        body.emiDetails[].multiItemEmiSupported = true
        body.resultInfo.resultStatus = "S", resultCode = "0000"
```

DB cross-check: Values are validated against `PAYTMPGDB.EMI_BRAND_MASTER INNER JOIN BANK_MASTER` using `PGPUtil.getEMIDetailsFromDB(mid, bankCode, column)`.

### Error Cases

| Scenario | resultStatus | resultCode | resultMsg |
|---|---|---|---|
| EMI not configured on MID | F | 3004 | "EMI not configured on merchant" |
| Invalid MID (non-existent) | F | 2006 | "Mid is invalid" |
| Wrong JWT issuer | F | — | "Token validation failed" |
| EMI DC merchant (no CC EMI) | F | 3004 | "EMI not configured on merchant" |

### Brand-Specific ROI Request

```java
// Request with brandCode for brand-specific interest rates
GetEMIDetailsRequest request = new GetEMIDetailsRequest(signature, mid)
    .setHead(new Head(signature))
    .setBody(new Body(mid, List.of("1703", "DEFAULT")));
request.setContext("head.clientId", "subvention");
request.setContext("head.requestId", "1234_111224344");
```

**brandCode variants:**

| brandCode | Behavior |
|---|---|
| `["1703", "DEFAULT"]` | Returns brand 1703 ROI + DEFAULT fallback |
| `["DEFAULT"]` only | Returns DEFAULT ROI (ICICI 5.5%/3m, HDFC 5.5%/3m, 15%/6m, 15%/9m) |
| `["1707"]` | Brand 1707: AMEX (12.5%/6m, 18%/3m), HDFC (14%/6m, 16%/12m, 5.5%/3m, 15%/9m), BAJAJFN (12.5%/3m, 13%/9m), ICICI (5.5%/3m) |
| `["1707","1708","DEFAULT"]` | Multiple brands in one request; brand 1708 has AMEX 19%/6m |
| Empty list | Falls back to DEFAULT |

---

## Flow 2 — EMI Subvention Banks API (`/theia/api/v1/emiSubvention/banks`)

**Source:** `EmiSubventionApiTests.java` (t1–t5)

### Auth Variants

| tokenType | Requirement |
|---|---|
| `SSO` | Valid SSO token in `head.token` |
| `CHECKSUM` | Merchant key used to generate checksum token |

### Happy Path Response Structure

```
body.emiTypes[]:
  - type: STANDARD
    label: "Standard EMI"
    cardTypes[]:
      - cardType: DEBIT_CARD
        bankDetails[]: [{bankName, bankCode, bankLogoUrl}]
      - cardType: CREDIT_CARD
        bankDetails[]: [{bankName, bankCode, bankLogoUrl}]
  - type: SUBVENTION
    label: "Zero Cost EMI"
    cardTypes[]:
      - cardType: CREDIT_CARD   ← only credit cards for subvention
        bankDetails[]: [{bankName, bankCode, bankLogoUrl}]
```

### Error Cases

| Scenario | HTTP | resultCode | resultMsg |
|---|---|---|---|
| SSO token missing | 200 | 1001 | "Request parameters are not valid" |
| Wrong SSO token | 401 | 2004 | "SSO Token is invalid" |
| Wrong CHECKSUM token | 200 | 1001 | "Checksum provided is invalid" |

---

## Flow 3 — EMI Subvention Tenure API (`/theia/api/v1/emiSubvention/tenures`)

**Source:** `EmiSubventionApiTests.java` (t6–t11)

```java
ApiV1TenureRequest req = new ApiV1TenureRequest.Builder()
    .setMid(m.getId())
    .setTokenType("SSO")              // or "CHECKSUM"
    .setToken(user.ssoToken())
    .setFilters(new Filters()
        .setBankCode("HDFC")
        .setCardType("CREDIT_CARD"))
    .build();
```

### Happy Path Response Structure

```
body.bankCode: HDFC
body.bankName: "HDFC Bank Credit Card"
body.cardType: CREDIT_CARD
body.planDetails[]:
  - emiType: SUBVENTION
    effectivePrice, emi, emiLabel, finalTransactionAmount,
    interest, interval, pgPlanId, planId, rate
    gratifications[]: [{label, type, value}]
    itemBreakUp[]: [{emi, id, interest, offerId, subventionType}]
```

### Error Cases

| Scenario | Expected |
|---|---|
| SSO token missing | 1001 "Request parameters are not valid" |
| tokenType not passed | "REQUEST_PARAMS_VALIDATION_EXCEPTION" / "token type not supported" |
| Wrong SSO token | 401 / 2004 "SSO Token is invalid" |
| Wrong CHECKSUM token | 1001 "Checksum provided is invalid" |

---

## Flow 4 — EMI Subvention ValidateEmi API (`/theia/api/v1/emiSubvention/validateEmi`)

**Source:** `EmiSubventionApiTests.java` (t12–t15)

This is a two-step flow: first call `/tenures` to get a `planId`, then call `/validateEmi` with it.

```java
// Step 1: Get planId from tenure API
String planId = tenureResp.getString(
    "body.planDetails.find{it.emiType == 'SUBVENTION'}.planId");

// Step 2: Validate with that planId
ApiV1ValidateRequest req2 = new ApiV1ValidateRequest.Builder(user.ssoToken(), "SSO", m.getId())
    .setMerchantKey(m.getKey())
    .setPlanId(new BigInteger(planId))
    .setPaymentDetails(
        new PaymentDetails()
            .setTotalTransactionAmount("5")
            .setCardNumber("|" + PGPHelpers.getFormattedPaymentDetails("EMI", new PaymentDTO())))
    .setGenerateTokenForIntent(true)
    .build();
```

### Happy Path Response

```
body.bankId, bankName, bankCode, cardType, bankLogoUrl
body.planId (matches input), pgPlanId
body.rate, interval, emi, interest, emiType, emiLabel
body.gratifications[]: [{label, type, value}]
body.itemBreakUpList
body.emiSubventionToken  ← CRITICAL: carry this into InitTxn
body.finalTransactionAmount
```

### Error Cases

| Scenario | Expected |
|---|---|
| Invalid SSO token | 401 / 2004 "SSO Token is invalid" |
| Empty SSO token | 1001 "Request parameters are not valid" |
| CHECKSUM token | Works same as SSO happy path |

---

## Flow 5 — OfferApply API (Promo + EMI Subvention)

**Source:** `OfferApplyTxnTokenTest.java`, `OfferApplySSOTokenTest.java`, `CustomCheckoutNewFlowTest.java`
**Endpoint:** `/theia/api/v1/OfferApply` (internal: `ads/v2/offer/apply`)

### Auth Variants Supported

| tokenType | Field | Notes |
|---|---|---|
| `TXN_TOKEN` | `head.token` or `head.txnToken` | Both field names accepted |
| `SSO` | `head.token` | `paytmUserId` must match |
| `CHECKSUM` | `head.token` (computed) | Merchant-side signing |
| `ACCESS_TOKEN` | — | Also referenced in framework constants |

### Item-Based Request (TXN_TOKEN)

```json
{
  "head": {
    "channelId": "WEB",
    "tokenType": "TXN_TOKEN",
    "token": "<txnToken>"
  },
  "body": {
    "mid": "<mid>",
    "custId": "<custId>",
    "amountBasedBankOffer": "false",
    "amountBasedSubvention": "false",
    "items": [
      {
        "id": "123",
        "productId": "8903287020011",
        "brandId": "327",
        "categoryId": "3271",
        "price": 2000.25,
        "quantity": 1,
        "offerDetails": {
          "emiOfferDetails": {"offerId": "2164614"},
          "bankOfferDetails": [{"offerId": "2155512"}]
        }
      }
    ],
    "paymentDetails": {
      "orderAmount": 2000.25,
      "paymentOptions": [
        {
          "payMethod": "EMI",
          "issuingBank": "HDFC",
          "issuingNetworkCode": "VISA",
          "cardNo": "4718650100010336",
          "tenure": [{"value": 3, "unit": "MONTH"}]
        }
      ]
    }
  }
}
```

### Amount-Based Request (TXN_TOKEN)

```json
{
  "body": {
    "amountBasedBankOffer": "true",
    "amountBasedSubvention": "true",
    "offerDetails": {
      "emiOfferDetails": {"offerId": "2141488"},
      "bankOfferDetails": [{"offerId": "2151610"}]
    },
    "paymentDetails": {
      "orderAmount": 2000.25,
      "paymentOptions": [{"payMethod": "EMI", "issuingBank": "HDFC", "cardNo": "4718650100010336"}]
    }
  }
}
```

### With cardTokenInfo (COFT)

```json
{
  "paymentOptions": [
    {
      "payMethod": "EMI",
      "issuingBank": "HDFC",
      "issuingNetworkCode": "VISA",
      "cardTokenInfo": {
        "cardToken": "4610151810000195",
        "panUniqueReference": "V0010013021361288827541720480"
      },
      "tenure": [{"value": 3, "unit": "MONTH"}]
    }
  ]
}
```

### Happy Path Assertions

```java
Assertions.assertThat(jsonPath.getString("body.resultInfo.resultStatus")).isEqualTo("S");
Assertions.assertThat(jsonPath.getString("body.resultInfo.resultCode")).isEqualTo("0000");
Assertions.assertThat(jsonPath.getString("body.resultInfo.resultMsg")).isEqualTo("Success");
// Key response fields:
Assertions.assertThat(jsonPath.getString("body.paymentDetails.issuingBank")).isEqualTo("[HDFC]");
Assertions.assertThat(jsonPath.getString("body.paymentDetails.payMethod")).isEqualTo("[EMI]");
// Tenure details (non-null):
// body.paymentDetails.tenureDetails.tenure.value
// body.paymentDetails.tenureDetails.effectiveAmount
// body.paymentDetails.tenureDetails.loanAmount
// body.paymentDetails.tenureDetails.originalAmount
// body.paymentDetails.tenureDetails.payableAmount
// body.paymentDetails.tenureDetails.totalPayableAmount
// body.paymentDetails.tenureDetails.planId
// body.paymentDetails.tenureDetails.items.emiOfferDetails
// body.paymentDetails.tenureDetails.items.bankOfferDetails
// Item-based:
Assertions.assertThat(jsonPath.getString(
    "body.paymentDetails[0].tenureDetails[0].items[0].offerDetails.emiOfferDetails[0].emiType"))
    .isEqualTo("SUBVENTION");
```

### Output: unifiedOffersToken

The response body contains `body.unifiedOffersToken` — carry this into `InitTxnDTO` builder:

```java
String unifiedOffersToken = jsonPath.getString("body.unifiedOffersToken");
String originalAmount = jsonPath.getString("body.paymentDetails[0].tenureDetails[0].originalAmount");
String payableAmount  = jsonPath.getString("body.paymentDetails[0].tenureDetails[0].payableAmount");
String pgPlanId       = jsonPath.getString("body.paymentDetails[0].tenureDetails[0].planId");
```

---

## Flow 6 — EMI New Flow (Full API E2E)

**Source:** `EMIDependentServiceTest.java`
**MID:** `EMI_NEW_FLOW`

This is the primary multi-step API payment flow used in new checkout.

```
OfferApply (SSO) → get unifiedOffersToken + planId
        ↓
InitTxn (with unifiedOffersToken, originalAmount, payableAmount)
        ↓
ProcessTxnV1 (paymentMode=EMI, planId=pgPlanId, channelCode=HDFC, emiType=CREDIT_CARD)
        ↓
NativePlusHoldpayPage.fillAndSubmitJsonForm() [mock bank submission]
        ↓
TxnStatus.executeUntilNotPending()
        ↓
Validate TXN_SUCCESS + emiSubventionInfo contains planId
```

### OfferApply Builder Pattern

```java
OfferApplyDTO offerApply = new OfferApplyDTO.Builder(ssoToken, mid.getId())
    .setCustId(custId)
    .setItems(items)  // List<Item>(id, brandId, categoryId, productId, price)
    .setPaymentDetails(new PaymentDetails(orderAmount,
        Collections.singletonList(new PaymentOption(
            true,           // applySubvention
            true,           // applyBankOffer
            "HDFC",         // issuingBank
            0.0,            // discount
            "HDFC",         // channelCode
            "EMI",          // payMethod
            0.0,            // interest
            "2200.0",       // orderAmount string
            null, null, null, null,
            AlternateID_VISA_CARD,
            Collections.singletonList(new Tenure(3, "MONTH"))
        ))))
    .build();
Response response = NativeHelpers.Validate_OfferApply(offerApply);
```

### InitTxn with Offers Applied

```java
TxnAmount txnAmount = new TxnAmount(payableAmount);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(ssoToken, mid, unifiedOffersToken)
    .setTxnValue(originalAmount)
    .setPayableAmount(txnAmount)
    .setCustId(custId)
    .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
```

### ProcessTxnV1 for EMI

```java
ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
        mid.getId(), txnToken, initTxnDTO.orderFromBody())
    .setPaymentMode("EMI")
    .setCardInfo("|" + AlternateID_VISA_CARD + "|111|122025")
    .setAuthMode("otp")
    .setChannelCode("HDFC")
    .setEmiType("CREDIT_CARD")
    .setPlanId(pgPlanId)
    .build();
String jsonForm = QRHelper.executeProcessTransactionV1(processTxnV1Request);
```

### Final Assertions

```java
txnStatus.validateStatus("TXN_SUCCESS")
    .validateTxnType("SALE")
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validatePaymentMode("EMI")
    .validateRefundAmnt("0.00")
    .validateTxnAmount(payableAmount)
    .AssertAll();
Assertions.assertThat(txnStatus.getResponse().getEmiSubventionInfo()).contains(pgPlanId);
Assertions.assertThat(txnStatus.getResponse().getPaymentPromoCheckoutData()).contains("savings");
```

---

## Flow 7 — Bajaj Finserv EMI (UI Path)

**Source:** `EMI.java`
**Constants:**
- `BAJAJ_FINSERV_BANK_NAME` = `"Bajaj Finserv Ltd."`
- `BAJAJ_FINSERV_GATEWAY_NAME` = `"BAJAJFN"`
- `BAJAJ_FINSERV_DROPDOWN_BANK_NAME` = `"BAJAJ FINSERV EMI CARD"`
- `BAJAJ_FINSERV_EMI_DURATION` = `6` months
- Card number: `2030400200341578`

### Bajaj Finserv OTP Request Validation

```java
// Logs inspected on Theia pod
validateInstaOTPRequest(instalogs, amount, CARDNO) validates:
  ASSETID, PRODDESC, RequestID, "TncACCEPT":"Y", DEALERID,
  VALIDATIONKEY, OTPNO, IPADDR, SCHEMEID, Tenure, PIN,
  "CARDNUMBER":"<cardNo>", ORDERNO, REQUESTTEXT2, Manufacturer,
  "LOANAMT":"<amount>", NAMEONCARD, REQUESTTEXT1, SALETYPE,
  REQUESTDATE1, REQUESTDATE2
```

### Bajaj Finserv OTP Response Validation

```java
validateInstaOTPResponse(instalogs) validates:
  "RESPDESC": "Success", "RSPCODE": "0", "MobileNo": "6618", Key, RequestID
```

### Bajaj Finserv AUTH Request Validation

```java
validateInstaAUTHRequest(instalogs, amount, CARDNO) validates:
  ASSETID, PRODDESC, REQUESTID, "TncACCEPT":"Y", DEALERID,
  VALIDATIONKEY, "OTPNO":"111111",  ← AUTH uses fixed OTP 111111
  PIN, "CARDNUMBER":"<cardNo>", ORDERNO, Manufacturer,
  "LOANAMT":"<amount>", NAMEONCARD, SALETYPE
```

### V2 Order Checkout Request Validation (Bajaj Finserv Subvention)

```java
validatev2ordercheckoutrequest(MID, theialogs, OrderId, amount, month):
  "merchantInfo":{"mid":"<MID>","oldPgMid":"<MID>"}
  "orderId":"<OrderId>"
  "orderType":"RETAIL_EMI_ORDER"
  "productCode":"51051000100000000001"
  "billAmount":{"currency":"INR","value":"<amountInPaise>"}
  "isOfferCheckoutRequired":false
  "payMode":"EMI"
  "paymentDetails":{"bin":"203040"  ← Bajaj Finserv BIN prefix
  "interest":0.0,"emiType":"SUBVENTION","emiSubType":"STANDARD","subventionType":"ZERO_COST"
  "roi":0.0
  "emiPlanDetails":{"planId":"BAJAJFN&<month>","emiId":...}
  "tenure":{"value":<month>,"unit":"MONTH"}

validatev2ordercheckoutresponse(MID, theialogs, OrderId, amount):
  "status":"S","message":"Success"
  "checkoutExtendInfo":{"affordabilityInfo":{"affordabilityAcquirementId":...}}
```

---

## Flow 8 — CheckoutJS EMI (UI Path)

**Source:** `EMICheckoutJsNewFlowTest.java`
**Page Objects:** `CheckoutJsCheckoutPage`, `CheckoutJsCheckoutMerchantElementPage`, `CheckoutPage`

### JsType Parameter

Tests are parameterized with `@Parameters({"JsType"})` and `@Optional("checkoutjs")`.

| JsType | Behavior |
|---|---|
| `checkoutjs` | Loads `checkoutjs_web_revamp` theme |
| `elementjs` | Loads `checkoutjse_web_revamp`, invokes paymode |
| `jsonredirection` | AppInvokeOrder → redirect-based checkout |

### InitTxnDTO with SimplifiedUnifiedOffers

```java
SimplifiedUnifiedOffers.Items item1 = new SimplifiedUnifiedOffers.Items(
    "Item001_" + orderId, "123047", "18084", 1100.00, "6226");
SimplifiedUnifiedOffers.PromoDetails promoDetails = new SimplifiedUnifiedOffers.PromoDetails(
    promoCode, "true", "false", "false", null);
SimplifiedUnifiedOffers.SubventionDetails subventionDetails = new SimplifiedUnifiedOffers.SubventionDetails(
    "false", null, null, null);
SimplifiedUnifiedOffers simplifiedUnifiedOffers = new SimplifiedUnifiedOffers(subventionDetails, promoDetails);
simplifiedUnifiedOffers.setItem(items);

InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), mid)
    .setTxnValue(txnAmount)
    .setCallbackUrl("https://automation-pg-ext.paytm.in/mockbank/MerchantSite/bankResponse")
    .setSimplifiedUnifiedOffers(simplifiedUnifiedOffers)
    .build();
```

### PAR Config Variants

| MID constant | PAR config | User label |
|---|---|---|
| `EMI_REG_CUSTOM_DISABLE` | disabled | `BASIC` |
| `EMI_REG_CUSTOM_ENABLE` | enabled | `EMIDCELIGIBLE` |

### UI Payment Execution

```java
cashierPage.payByEMI(cashierPage, paymentDTO, false);
```

### UI Response Assertions

```java
responsePage.waitUntilLoads();
responsePage.validateBankTxnId(Constants.ValidationType.NON_EMPTY)
    .validateCurrency("INR")
    .validateMid(initTxnDTO.getBody().getMid())
    .validateOrderId(initTxnDTO.getBody().getOrderId())
    .validatePaymentMode("EMI")
    .validateRespCode("01")
    .validateRespMsg("Txn Success")
    .validateStatus("TXN_SUCCESS")
    .validateTxnDate(new Date())
    .validateTxnId(Constants.ValidationType.NON_EMPTY)
    .assertAll();
// Post-txn: emiSubventionInfo and paymentPromoCheckoutData
Assertions.assertThat(txnStatus.getResponse().getEmiSubventionInfo()).containsIgnoringCase("items");
Assertions.assertThat(txnStatus.getResponse().getEmiSubventionInfo()).containsIgnoringCase("totalGratification");
Assertions.assertThat(txnStatus.getResponse().getPaymentPromoCheckoutData()).containsIgnoringCase("items");
Assertions.assertThat(txnStatus.getResponse().getPaymentPromoCheckoutData()).containsIgnoringCase("savings");
```

---

## Flow 9 — CustomCheckout EMI New Flow

**Source:** `CustomCheckoutNewFlowTest.java`
**Package:** `scripts.EMITest.CustomCheckout`

### JWT-based InitTxn (Offline EDC)

```java
String jwtToken = PGPHelpers.createTokenForDeviceImeiAndSource(mid.getId(), orderId, txnAmount);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(mid, orderId, null)
    .setTxnValue(txnAmount)
    .setSimplifiedUnifiedOffers(simplifiedUnifiedOffers)
    .buildWithJwt(Constants.PAYTM_LOVES_EMI_THEIA_CLIENT_ID, jwtToken);
```

`PAYTM_LOVES_EMI_THEIA_CLIENT_ID = "paytm-emi-app"` is the client ID for offline EMI link-based flows.

### deviceIMEI and Source propagation (PGP-60033)

```java
simplifiedUnifiedOffers.setDeviceIMEI("1234567890");
simplifiedUnifiedOffers.setSource(Source.PG_LINK.getValue());

// Log assertions after payment:
String logs = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.theia_facade,
    initTxnDTO.orderFromBody(), "ads/v2/offer/apply", "REQUEST");
softAssertions.assertThat(logs).contains("source=[PG_LINK]");  // = = =

String logs1 = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.theia_facade,
    initTxnDTO.orderFromBody(), "ats/v2/order/checkout", "REQUEST");
softAssertions.assertThat(logs1).contains("X-Channel=[PG_LINK]");
softAssertions.assertThat(logs1).contains("\"deviceIMEI\":\"1234567890\"");
```

### modelID vs productID override (PGP-60383)

For offline merchant `EMI_EDC_LINK_MID_NEW`:

```java
// When modelID IS sent → NOT overridden by productID
SimplifiedUnifiedOffers.Items item = new SimplifiedUnifiedOffers.Items(
    id, "12345678", "1707", "66781", "56002", "offline", 2700.0);
//  ^productId    ^brandId ^catId  ^modelId  ^channel
// Assert: ads/v2/offer/apply request contains "model":"56002"

// When modelID NOT sent → productID used as fallback model
SimplifiedUnifiedOffers.Items item = new SimplifiedUnifiedOffers.Items(
    id, "56002", "1707", "66781", null, "offline", 2700.0);
// Assert: ads/v2/offer/apply response contains known offerIds
```

---

## Flow 10 — CheckEMIEligibility (Debit Card EMI)

**Source:** `CheckEMIEligibilityEMIDC.java`
**Endpoint:** `/theia/api/v1/checkEMIEligibility`
**MID:** `Constants.MerchantType.PG2_AMEX_EMI`
**User label:** `NONEMIDC` or `EMIDCELIGIBLE`

### Request Construction

```java
CheckEMIEligibilityRequest request = new CheckEMIEligibilityRequest(
    version,           // "v1", "", null, or "v123" — all treated as v1
    requestTimestamp,  // epoch millis string — optional
    channelId,         // "WEB" or "WAP" — invalid value → system error
    clientId,          // "paytm" — optional
    tokenType,         // "SSO" — null/empty/invalid → 1001 error
    token,             // SSO token — null/empty → 1001 error
    ssoToken,          // separate SSO field (can differ from token)
    mobileNumber,      // 10-digit — empty/null OK, wrong format → user not eligible
    mid,               // merchant ID — null → system error, empty/invalid → error
    txnAmount,         // numeric string — null/empty OK, non-numeric → system error
    channelCode,       // bank code e.g. "ICICI", "HDFC_ONLY" — empty → all banks
    emiTypes           // List<String>: ["DEBIT_CARD"] or ["CREDIT_CARD"]
);
```

### ICICI Success Assertions

```java
response.jsonPath().get("body.resultInfo.resultStatus")         // "S"
response.jsonPath().get("body.resultInfo.resultCode")           // "0000"
response.jsonPath().get("body.emiEligibility[0].channelCode")   // "ICICI"
response.jsonPath().get("body.emiEligibility[0].emiType")       // "DEBIT_CARD"
response.jsonPath().get("body.emiEligibility[0].eligible")      // "true"
// emiDetails[0]:
//   planId, interestRate, ofMonths — non-null
//   minAmount.currency = "INR", minAmount.value — non-null
//   maxAmount.currency = "INR", maxAmount.value — non-null
//   emiAmount.currency = "INR", emiAmount.value — non-null
//   totalAmount.currency = "INR", totalAmount.value — non-null
//   processingFee.currency = "INR", processingFee.value — non-null
//   annualPercentageRate — non-null
```

### HDFC DC Success Assertions

Same as ICICI but:
- `channelCode` = `"HDFC"`
- `planId` = `"HDFC|3"` (explicitly verified)

### User Not Eligible Assertions

```java
response.jsonPath().get("body.emiEligibility[0].channelCode") // "HDFC"
response.jsonPath().get("body.emiEligibility[0].message")     // "User not eligible for HDFC Debit Card EMI"
response.jsonPath().get("body.emiEligibility[0].eligible")    // "false"
```

### Error Matrix

| Scenario | resultStatus | resultCode | resultMsg |
|---|---|---|---|
| Valid SSO, valid params | S | 0000 | Success |
| tokenType missing/null | F | 1001 | Request parameters are not valid |
| tokenType invalid value | F | 1001 | Request parameters are not valid |
| token missing/null | F | 1001 | Request parameters are not valid |
| token empty string | F | 1001 | Request parameters are not valid |
| Invalid channelId (e.g. "abcxz") | U | 00000900 | System error |
| MID null | U | 00000900 | System error |
| MID empty | F | 1001 | Request parameters are not valid |
| Invalid MID | F | 2006 | Mid is invalid |
| EMI not configured on MID | F | 3004 | EMI not configured on merchant |
| txnAmount non-numeric | U | 00000900 | System error |
| emiTypes empty string | F | 1001 | Request parameters are not valid |
| emiTypes invalid value | F | 1001 | Request parameters are not valid |
| emiTypes null entry | F | 1001 | Request parameters are not valid |
| Incorrect channelCode | F | 3004 | EMI not configured on merchant |
| Different mobileNumber vs SSO user | S | 0000 | Success (uses ssoToken user) |

**Optional fields (do not affect success):** version (any value or null), requestTimestamp (any or null), clientId (any or null), ssoToken (secondary field), mobileNumber (null/empty → OK).

---

## Flow 11 — EMI Merchant Config Validation (Mapping Service)

**Source:** `EMI.java` (`validateEmiAvail()`)

```java
// Pre-check: skip test if EMI not available on MID
MerchantEMI merchantEMI = new GetMerchantHelper(mid).getMerchantEmiInfo();
String resultCode = merchantEMI.getResultInfo().getResultCode();
if (!resultCode.equalsIgnoreCase("SUCCESS")) {
    throw new SkipException("EMI not available on mid");
}
```

**Mapping service endpoints:**
- `GET /mapping-service/query/merchant/emi/{mid}` → `GET_EMI_DETAILS`
- `GET /mapping-service/query/merchant/brand/emi/{mid}` → `GET_BRAND_EMI`
- `GET /mapping-service/get/emiOnDcEligibilityBy?contact={contact}&bankName={bankName}` → DC eligibility

---

## Flow 12 — FetchPaymentOptions with EMI sub-types (FPO)

**Source:** `EMIDependentServiceTest.java`
**MID:** `EMI_REG_FPO_UPI_CC_LITE`

Tests verify that `enablePaymentMode` with specific UPI sub-types correctly filters `disabledSubPaymentOptions` in the FPO response.

### Request Pattern

```java
EnablePaymentMode enableUPIPaymentMode = new EnablePaymentMode(
    null, "UPI", new String[]{}, new String[]{"UPI_LITE"});

FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder()
    .setVersion("v5")
    .setChannelId("WAP")
    .setMid(merchant.getId())
    .setToken(user.ssoToken())
    .setEnablePaymentMode(new EnablePaymentMode[]{enableUPIPaymentMode})
    .setDisablePaymentMode(new DisablePaymentMode[]{
        new DisablePaymentMode().setMode("BANK_MANDATE"),
        new DisablePaymentMode().setMode("PAY_AT_COUNTER"),
        new DisablePaymentMode().setMode("ADVANCE_ACCOUNT"),
        new DisablePaymentMode().setMode("COD"),
        new DisablePaymentMode().setMode("ESCROW")})
    .setCardHashRequired("true")
    .setApplyPaymentOffers("true")
    .setFetchAllPaymentOffers("true")
    .setOrderAmount("100")
    .setApplyItemOffers(new applyItemOffers() {{
        setPromoContext(new promoContext() {{
            setCart("123456789", "18084", "6224", "10000");
        }});
    }})
    .setTxnAmount(new TxnAmount().setValue("100").setCurrency("INR"))
    .build();
```

### Sub-type Filter Matrix

| enableSubTypes | disabledSubPaymentOptions contains | does NOT contain |
|---|---|---|
| `["UPI_LITE"]` | UPI_CREDITLINE, UPI_PPIWALLET, UPI_CC, CURRENT, NRO… | UPI_LITE |
| `["UPI_CC"]` | UPI_CREDITLINE, UPI_PPIWALLET, UPI_LITE, CURRENT, NRO… | UPI_CC |
| `["UPI_CREDITLINE"]` | UPI_LITE, UPI_PPIWALLET, UPI_CC, CURRENT, NRO… | UPI_CREDITLINE |
| `["UPI_LITE","UPI_CC"]` | UPI_CREDITLINE, UPI_PPIWALLET, CURRENT, NRO… | UPI_CC, UPI_LITE |
| `[]` (empty) | null | — (field is null when no filter) |

Both `body.merchantPayOption.paymentModes[0].disabledSubPaymentOptions` and `body.groupedMerchantPayOption.other_options[0].disabledSubPaymentOptions` are asserted.

---

## Flow 13 — EMI Refund Flows (Item-Level)

**Source:** `EMIDependentServiceTest.java`
**MID:** `EMI_NEW_FLOW`
**API:** `SyncRefund` with `{refund_items}` template

### Refund Request Structure

```
body template: SyncRefund.bodyWithItems / SyncRefund.requestWithItems
Variables: {MID}, {TRANSACTION_AMOUNT}, {ORDER_ID}, {TRANSACTION_ID}, {ref_id}, {refund_items}
refund_items JSON: [{"itemId":"<itemId>","productId":"<productId>","itemRefundAmount":"<amount>"}]
Checksum: PGPUtil.getChecksum(mid.getKey(), bodyForChecksum)
```

### Refund Error Codes

| Scenario | resultStatus | resultCode | resultMsg |
|---|---|---|---|
| Refund amount > txn amount | TXN_FAILURE | 674 | "Refund amount is invalid or greater than transaction amount" |
| Invalid order ID | TXN_FAILURE | 627 | "Order Details Mismatch" |
| Item info missing (empty items array) | TXN_FAILURE | 725 | "Item information was passed in the parent request. Please check and pass them" |
| Already refunded item (pending state) | PENDING | 601 | "Refund request was raised for this transaction. But it is pending state" |
| Re-refund already refunded item | TXN_FAILURE | 1401 | "Already refunded - \<itemId\>" |
| Invalid MID | TXN_FAILURE | 335 | "Invalid merchant Id." |

### Affordability Platform Log Assertions

```java
String logs = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.REFUND_FACADE_LOGS,
    initTxnDTO.orderFromBody(), "AFFORDABILITY_PLATFORM", "RESPONSE");

// Invalid amount:
Assertions.assertThat(logs).contains(
    "{\"resultInfo\":{\"code\":\"613\",\"status\":\"F\"," +
    "\"message\":\"Business Validations Failed\"," +
    "\"description\":\"Invalid Amount for Refund request\"}}");

// Item info missing:
// code: "615", description: "Item information missing in request"

// Order not successful:
// code: "612", description: "Requested Order is not successful"

// No successful checkout:
// code: "614", description: "No successful checkout found"

// Child order failed:
// code: "602" with itemInfo[].error.code="1404",
// description: "Some of the Requested Items are not eligible for refund"
```

---

## Flow 14 — Different ROI for EMI Transactions

**Source:** `RoiForEmiTransaction.java`
**Feature:** PGP-38226

### DB Query for EMI ROI

```sql
SELECT <columnName>
FROM PAYTMPGDB.EMI_BRAND_MASTER
INNER JOIN BANK_MASTER ON EMI_BRAND_MASTER.BANK = BANK_MASTER.BANK_ID
WHERE EMI_BRAND_MASTER.STATUS = 9376503
  AND BANK_MASTER.BANK_CODE = '<bankCode>'
  AND EMI_BRAND_MASTER.BRAND_CODE = '<brandCode>'
```

### Expected ROI Values by Brand + Bank

| brandCode | Bank | ofMonths | interestRate |
|---|---|---|---|
| 1703/1707 | AMEX | 3 | 18.0% |
| 1703/1707 | AMEX | 6 | 12.5% |
| 1703/1707 | HDFC | 3 | 5.5% |
| 1703/1707 | HDFC | 6 | 14.0% |
| 1703/1707 | HDFC | 9 | 15.0% |
| 1703/1707 | HDFC | 12 | 16.0% |
| 1703/1707 | BAJAJFN | 3 | 12.5% |
| 1703/1707 | BAJAJFN | 9 | 13.0% |
| 1703/1707 | ICICI | 3 | 5.5% |
| 1708 | AMEX | 6 | 19.0% |
| DEFAULT | ICICI | 3 | 5.5% |
| DEFAULT | HDFC | 3 | 5.5% |
| DEFAULT | HDFC | 6 | 15.0% |
| DEFAULT | HDFC | 9 | 15.0% |

---

## FetchEMIPaymentChannels Contract Test

**Source:** `FetchEmiAPI.groovy` (Groovy contract test)
**Endpoint:** `GET /fetchEMIDetail?mid=<mid>&orderId=<orderId>`

```groovy
// Request fields
root.head.txnToken = m().orders.last().transaction.token
root.body.channelCode = cards.find().scheme

// Validates: response attributes match developer.paytm.com API docs
// Scrapes Head, Body, EmiChannel, EMIChannelInfo attribute tables
// and cross-checks API response keys
```

---

## Token Flow Summary

```
EMI Subvention end-to-end token chain:

1. SSO token (user session)
        ↓
2. OfferApply → unifiedOffersToken
        ↓
3. InitTxn(unifiedOffersToken) → txnToken
        ↓
4. ProcessTxnV1(txnToken, planId) → jsonForm
        ↓
5. Mock bank submission (NativePlusHoldpayPage)
        ↓
6. TxnStatus poll → TXN_SUCCESS

Alternate (Subvention API flow for UI merchants):
1. SSO token
        ↓
2. /emiSubvention/banks → list of banks
        ↓
3. /emiSubvention/tenures → planDetails with SUBVENTION entries
        ↓
4. /emiSubvention/validateEmi → emiSubventionToken
        ↓
5. InitTxn(emiSubventionToken) → txnToken
        ↓
6. UI checkout (CheckoutJS/CashierPage)
        ↓
7. TxnStatus → TXN_SUCCESS
```

---

## Response Code Reference

| resultCode | Meaning |
|---|---|
| 0000 | Success |
| 1001 | Request parameters not valid |
| 1006 | Card details not valid |
| 1007 | Both listing price and subvention amount mandatory |
| 2004 | SSO Token is invalid |
| 2006 | Mid is invalid |
| 3004 | EMI not configured on merchant |
| 00000900 | System error |
| REQUEST_PARAMS_VALIDATION_EXCEPTION | Token type not supported |

**TxnStatus codes:**
- `01` = `Txn Success`
- Response field `TXN_SUCCESS` = final status

**Refund codes (Affordability Platform):**
- 601 = Refund pending
- 612 = Requested Order not successful
- 613 = Invalid Amount
- 614 = No successful checkout
- 615 = Item information missing
- 627 = Order Details Mismatch
- 674 = Refund amount > txn amount
- 725 = Item info required but missing in refund request
- 1401 = Already refunded
- 1404 = Child order of item has failed

---

## Feature Flag Notes

- `FF4JFlags` referenced in `RoiForEmiTransaction.java` — no specific flags documented in test files but import is present, suggesting some ROI tests may gate on feature flags.
- EMI subvention mock setup: `facade.properties → emi.subvention.base.url=http://10.144.18.102:8088/mockbank/emi` (must be set on theia and notification-queue-handler pods).
- `applyPaymentOffers=true` + `fetchAllPaymentOffers=true` required in FPO for offer filtering to work.

---

## Common Test Utility Methods

```java
// Helper: countOccurrences in log string
int count = countOfSubstring(logs, substring);

// Helper: skip if EMI not available
MerchantEMI merchantEMI = new GetMerchantHelper(mid).getMerchantEmiInfo();
if (!merchantEMI.getResultInfo().getResultCode().equalsIgnoreCase("SUCCESS"))
    throw new SkipException("EMI not available on mid");

// Helper: create JWT for subvention
Map<String, String> jwtTokenMap = new HashMap<>();
jwtTokenMap.put("mid", mid);
String signature = PGPHelpers.createJsonWebToken(jwtTokenMap, PGPHelpers.ISSUER.subvention, LocalConfig.JWT_EMI_KEY);

// Helper: open CheckoutJS / ElementJS / JsonRedirection
String theme = PGPHelpers.openJs(JsType, initTxnDTO, txnToken, mid, "EMI");
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);

// Helper: log validation on pod
String logs = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.theia_facade,
    orderId, "ads/v2/offer/apply", "REQUEST");
```

---

## Test File Index

| File | Package | Coverage |
|---|---|---|
| `EMI.java` | `scripts` | Bajaj Finserv OTP/AUTH log validation, V2 order checkout log validation |
| `EMISubvention.java` | `scripts` | getEmiDetails API: enabled/disabled merchant, invalid MID, invalid JWT |
| `EMITest/EMIDependentServiceTest.java` | `scripts.EMITest` | FPO sub-type filtering, new flow API E2E, item refund error codes |
| `EMITest/CheckoutJS/EMICheckoutJsNewFlowTest.java` | `scripts.EMITest.CheckoutJS` | CheckoutJS EMI UI with PAR enable/disable |
| `EMITest/CustomCheckout/CustomCheckoutNewFlowTest.java` | `scripts.EMITest.CustomCheckout` | CustomCheckout EMI + deviceIMEI/source + modelID override |
| `DifferentRoiForEmiTransaction/RoiForEmiTransaction.java` | `scripts.DifferentRoiForEmiTransaction` | Brand-code specific ROI in getEmiDetails |
| `api/PromoAndEmiSubvention/OfferApplyTxnTokenTest.java` | `scripts.api.PromoAndEmiSubvention` | OfferApply with TXN_TOKEN (item-based, amount-based, cardToken, tenure) |
| `api/PromoAndEmiSubvention/OfferApplySSOTokenTest.java` | `scripts.api.PromoAndEmiSubvention` | OfferApply with SSO token |
| `api/PromoAndEmiSubvention/TestEmiDetails.java` | `scripts.api.PromoAndEmiSubvention` | getEmiDetails dynamic assertion (channelCode, channelName, emiType, iconUrl) |
| `api/theia/emiSubvention/EmiSubventionApiTests.java` | `scripts.api.theia.emiSubvention` | /banks + /tenures + /validateEmi full API coverage |
| `CheckEMIEligibilityEMIDC.java` | `scripts` | checkEMIEligibility DC EMI — all field variants |
| `contractValidation/FetchEmiAPI.groovy` | `scripts.contractValidation` | Contract test for /fetchEMIDetail endpoint |
