# Theia — Test Cookbook

**Service:** `theia`
**Scope:** Seamless OrderPay, merchant/card info fetching, promo/EMI application, QR payment, txn status.

**Architecture position:** Theia is the entry point AND orchestrator of the entire PG payment flow.
It issues `txnToken` (session key for the full lifecycle), routes payment via `ProcessTxnV1` (→ Router → Insta → Bank), and polls via `PAYRESULT_QUERY` for the final result.
A Theia test covers the COMPLETE journey — don't stop at `InitTxn` or `ProcessTxnV1` alone.

**Key rules:**
- `txnToken` expires in **15 minutes** — generate per `@Test` method, never in `@BeforeClass`
- `OrderPay` (seamless) = synchronous, no TxnStatus poll needed
- `ProcessTxnV1` (NB/UPI redirect) = async — always follow with `TxnStatus.executeUntilNotPending()`
- `TxnStatus` root field = `STATUS` (NOT `body.resultInfo.resultStatus` — that's GetPaymentStatus)
- `requestTimestamp` must be current millis — stale timestamps fail signature validation

See `flows.md § E2E Transaction Journey` for full step-by-step and Templates A–E.

---

## COMPILE-SAFE API PATTERNS

### OrderPay — seamless CC/DC payment

```java
// CORRECT: Constructor computes signature internally
OrderPay orderPay = new OrderPay(
    Constants.MerchantType.PGOnly_PG2_Refund,  // MID + KEY source
    orderId,
    "1.00",       // txnAmount
    "CC",         // paymentMode
    "HDFC"        // bankCode
);
Response response = orderPay.executeAndReturn();
Assertions.assertThat(response.getStatusCode()).isEqualTo(200);
```

**Path:** `Constants.NativeAPIResourcePath.THEIA_ORDER_PAY`
**WRONG:** Constructing body manually or setting signature after construction.

---

### FetchMerchantInfo

```java
FetchMerchantInfo fetchMerchantInfo = new FetchMerchantInfo(
    Constants.MerchantType.PGOnly_PG2_Refund,
    orderId,
    txnToken
);
Response response = fetchMerchantInfo.executeAndReturn();
Assertions.assertThat(response.getStatusCode()).isEqualTo(200);
Assertions.assertThat(response.jsonPath().get("body.merchantName").toString())
    .isNotEmpty();
```

---

### ApplyPromo — V1 and V2

```java
// V1
ApiV1ApplyPromo applyPromo = new ApiV1ApplyPromo(promoCode, txnToken, mid, orderId);
applyPromo.execute();

// V2 — item-level promo
ApplyPromoV2Api applyPromoV2 = new ApplyPromoV2Api(/* params */);
applyPromoV2.execute();
```

---

### FetchCardDetails

```java
FetchCardDetails fetchCard = new FetchCardDetails(txnToken, custId);
Response response = fetchCard.executeAndReturn();
// Assert masking
Assertions.assertThat(
    response.jsonPath().getList("body.savedCards").size()
).isGreaterThan(0);
```

---

### QR Create

```java
TheiaApiQrCreate qrCreate = new TheiaApiQrCreate(mid, orderId, txnToken);
Response response = qrCreate.executeAndReturn();
Assertions.assertThat(response.getStatusCode()).isEqualTo(200);
String qrData = response.jsonPath().get("body.qrData").toString();
Assertions.assertThat(qrData).isNotEmpty();
```

---

### Txnstatushandlerinternal — internal status check

```java
// Note exact casing: Txnstatushandlerinternal (not TxnStatusHandlerInternal)
Txnstatushandlerinternal statusApi = new Txnstatushandlerinternal(mid, orderId);
Response response = statusApi.executeAndReturn();
String status = response.jsonPath().get("STATUS").toString();
Assertions.assertThat(status).isIn("TXN_SUCCESS", "TXN_FAILURE", "PENDING");
```

---

## RESPONSE SHAPES

### OrderPay — success
```json
{
  "head": { "responseTimestamp": "...", "version": "v1", "signature": "..." },
  "body": {
    "resultInfo": { "resultStatus": "TXN_SUCCESS", "resultCode": "01", "resultMsg": "Txn Success" },
    "txnId": "...",
    "orderId": "..."
  }
}
```

### FetchMerchantInfo — success
```json
{
  "body": {
    "merchantName": "...",
    "website": "DEFAULT",
    "enabledPaymentModes": [...]
  }
}
```

### Txnstatushandlerinternal — success
```json
{ "STATUS": "TXN_SUCCESS", "ORDERID": "...", "TXNID": "...", "TXNAMOUNT": "1.00" }
```

---

## FF4J FLAG TOGGLE PATTERN

When a test requires a feature flag to be OFF, use `FF4JFlags.disable()` + `try/finally` to guarantee restore:

```java
private static final String BILLING_ENRICHMENT_FF4J = "theia.enableBillingDataEnrichment";

FF4JFlags.disable(BILLING_ENRICHMENT_FF4J);
try {
    // ... test steps ...
    String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
            PG2LogsValidationHelper.setEnvService.theia_facade, orderId);
    softly.assertThat(acquiringPayLog).doesNotContain("\"cityName\":\"Bangalore\"");
} finally {
    FF4JFlags.enable(BILLING_ENRICHMENT_FF4J);   // always restore
}
softly.assertAll();
```

**Rules:**
- `FF4JFlags.disable(featureName)` / `FF4JFlags.enable(featureName)` — static methods, no instance needed
- Always restore in `finally` — a test failure must not leave the flag OFF for subsequent tests
- `softly.assertAll()` goes AFTER the `finally` block, not inside `try`
- Import: `com.paytm.utils.ff4j.FF4JFlags`

---

## BILLING DATA ENRICHMENT — instrumentBillingInfo PATTERN

For tickets touching `BillingDataEnrichmentService` / `instrumentBillingInfo` in Theia:

```java
// Attach partial billing info to ProcessTxnV1 request
java.util.Map<String, String> instrumentBillingInfo = new java.util.HashMap<>();
instrumentBillingInfo.put("zipcode", "560001");
// optionally: instrumentBillingInfo.put("cityName", "Mumbai");
processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", instrumentBillingInfo);
```

**Log validation — assert enrichment in ACQUIRING_PAY_ORDER:**
```java
String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId);
softly.assertThat(acquiringPayLog).contains("\"cityName\":\"Bangalore\"");
softly.assertThat(acquiringPayLog).contains("\"stateName\":\"Karnataka\"");
softly.assertThat(acquiringPayLog).contains("\"countryName\":\"India\"");
softly.assertThat(acquiringPayLog).contains("\"countryCode\":\"IN\"");
```

**Common assertion variants:**
| Scenario | Assertion |
|----------|-----------|
| Enrichment happened | `.contains("\"cityName\":\"Bangalore\"")` |
| FF4J OFF — no enrichment | `.doesNotContain("\"cityName\":\"Bangalore\"")` |
| Merchant city preserved | `.contains("\"cityName\":\"Mumbai\"")` (merchant-supplied value) |
| Unknown PIN (lookup miss) | `.doesNotContain("\"cityName\":")` — fail-open, no field at all |
| Email propagated | `.contains("\"email\":\"billing-enrichment-test@paytm.com\"")` |

**InitTxn with email (for email propagation tests):**
```java
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
        .setOrderId(orderId)
        .setEmail("billing-enrichment-test@paytm.com")
        .build();
```

**Key facts:**
- Enrichment only runs for card payments (`isCardPayment()` gate) — NB/UPI skip enrichment
- Fail-open: unknown PIN → txn still succeeds, no enrichment fields added
- City is NOT overwritten if merchant already supplied `cityName` — only state/country get delta-filled
- Log service: `PG2LogsValidationHelper.setEnvService.theia_facade` for ACQUIRING_PAY_ORDER

---

## DIRECT RESTASSURED PATTERN

Most theia test classes (SendOtp, VPAValidate, FetchBinDetail, FetchNBPaymentChannels, FetchBalance, FetchPayOptions, FetchMerchantInfo V1/V2, etc.) do NOT use a wrapper class. They build requests directly with RestAssured:

```groovy
// Standard structure — use when no wrapper class exists in com/paytm/api/theia/
import io.restassured.builder.RequestSpecBuilder
import io.restassured.http.ContentType
import static com.paytm.LocalConfig.PGP_HOST
import static com.paytm.appconstants.Constants.NativeAPIResourcePath.SEND_OTP  // change per endpoint
import static io.restassured.RestAssured.given

RequestSpecBuilder reqBldr = new RequestSpecBuilder()
    .addRequestSpecification(reqSpec())
    .setContentType(ContentType.JSON)
    .addHeader("X-Amzn-Trace-Id", PGPHelpers.TraceIdGenerator())
    .setBaseUri(PGP_HOST)
    .setBasePath(SEND_OTP)                          // use constant, NEVER hardcode path string
    .addQueryParams([mid: m().id, orderId: m().orders.last().id])

Response response = given(reqBldr.build()).body(requestBodyMap).post()
```

**When to use wrapper vs direct:**
- Wrapper (`new OrderPay(...)`, `new FetchMerchantInfoV2(...)`): class exists in `com/paytm/api/theia/` — use constructor
- Direct RestAssured: no wrapper class exists — use `RequestSpecBuilder` + path constant

---

## PATH CONSTANTS — `Constants.NativeAPIResourcePath`

All theia endpoint paths. Import as `import static com.paytm.appconstants.Constants.NativeAPIResourcePath.*`

| Constant | Path |
|---|---|
| `INIT_TXN` | `/theia/api/v1/initiateTransaction` |
| `FETCH_PAYMENT_OPTION_V1` | `/theia/api/v1/fetchPaymentOptions` |
| `FETCH_PAYMENT_OPTIONS_V2` | `/theia/api/v2/fetchPaymentOptions` |
| `FETCH_PAYMENT_OPTIONS_V5` | `/theia/api/v5/fetchPaymentOptions` |
| `FETCH_BIN_DETAIL` | `/theia/api/v1/fetchBinDetail` |
| `VPA_VALIDATE` | `/theia/api/v1/vpa/validate` |
| `SEND_OTP` | `/theia/api/v1/login/sendOtp` |
| `SEND_OTP_V4` | `/theia/api/v4/login/sendOtp` |
| `FETCH_BALANCE` | `/theia/api/v1/fetchBalanceInfo` |
| `FETCH_NB_PAYMENT_CHANNELS` | `/theia/api/v1/fetchNBPaymentChannels` |
| `FETCH_MERCHANT_INFO_V1` | `/theia/api/v1/fetchMerchantInfo` |
| `FETCH_MERCHANT_INFO_V2` | `/theia/api/v2/fetchMerchantInfo` |
| `FETCH_PAYMENT_PROMOTION_ATTRIBUTES` | `/theia/api/v1/fetchPaymentPromotionAttributes` |
| `FETCH_CARD_INDEX_NO` | `/theia/api/v1/fetchCardIndexNo` |
| `FETCH_EMI_PAYMENT_CHANNELS` | `/theia/api/v1/fetchEMIPaymentChannels` |
| `EMI_SUBVENTION_BANKS` | `/theia/api/v1/emiSubvention/banks` |
| `EMI_SUBVENTION_TENURE` | `/theia/api/v1/emiSubvention/tenures` |
| `EMI_SUBVENTION_VALIDATE` | `/theia/api/v1/emiSubvention/validateEmi` |
| `APPLY_PROMO_V1` | `theia/api/v1/applyPromo` |
| `APPLY_PROMO_V2` | `theia/api/v2/applyPromo` |
| `FETCH_ALL_PAYMENT_OFFERS` | `theia/api/v1/fetchAllPaymentOffers` |
| `VALIDATE_AND_FETCH_MERCHANT_INFO` | `/theia/api/v1/validateAndFetchMerchantInfo` |
| `THEIA_ORDER_PAY` | `/theia/api/v1/order/pay` |
| `THEIA_API_V1_QR_CREATE` | `/theia/api/v1/qr/create` |
| `PROCESS_TXN` | `/theia/api/v1/processTransaction` |

---

## JWT TOKEN PATTERN — `validateAndFetchMerchantInfo`

Endpoint `VALIDATE_AND_FETCH_MERCHANT_INFO` requires JWT-signed tokens. Pattern (verified from `JWTTokenValidateAndFetchMerchantInfoV1Test`):

```groovy
import com.auth0.jwt.JWT
import com.auth0.jwt.algorithms.Algorithm
import static com.paytm.LocalConfig.JWT_KEY

// head block: tokenType='JWT', token='?' (placeholder — filter replaces before send)
Map root() {
    [
        head: [
            requestId       : UUID.randomUUID().toString(),
            requestTimeStamp: System.currentTimeMillis().toString(),
            clientId        : UUID.randomUUID().toString(),
            version         : 'v1',
            tokenType       : 'JWT',
            token           : '?'                  // placeholder — replaced by filter below
        ],
        body: [mids: [m(0).id]]
    ]
}

// Filter generates real JWT and replaces '?' before request is sent
Filter setTokenFilter = new Filter() {
    Response filter(FilterableRequestSpecification requestSpec, FilterableResponseSpecification responseSpec, FilterContext ctx) {
        def root = new JsonSlurper().parseText(requestSpec.getBody())
        root?.head?.with {
            if (it?.token == '?')
                it.token = JWT.create()
                    .withIssuer('ts')
                    .withClaim('mids', root.body.mids?.join(',') ?: '')
                    .sign(Algorithm.HMAC256(JWT_KEY))
        }
        requestSpec.body(root)
        ctx.next(requestSpec, responseSpec)
    }
}

// Add filter to reqBldr: .addFilter(setTokenFilter)
```

**Key facts:**
- `JWT_KEY` comes from `LocalConfig.JWT_KEY` — never hardcode
- `withIssuer('ts')` is fixed — do not change
- `withClaim('mids', ...)` — comma-joined list of MIDs from request body
- `Algorithm.HMAC256(JWT_KEY)` — signing algorithm

---

## FORBIDDEN SYMBOLS

| Symbol | Reason | Use instead |
|--------|--------|-------------|
| `setBasePath("/theia/...")` | Hardcoded path | `Constants.NativeAPIResourcePath.*` |
| `"requestTimestamp": <hardcoded>` | Stale timestamp fails signature check | `System.currentTimeMillis()` |
| Manual body construction for OrderPay | Bypasses checksum | Use constructor only |
| `TxnStatusHandlerInternal` (wrong casing) | Class not found | `Txnstatushandlerinternal` |

---

## Auto-commit, push, and PR behaviour

When `run --full` (or `scaffold --write`) succeeds the compile gate, the scaffold agent **automatically**:

1. `git add` → `git commit` → `git push origin <ticket>-branch`
2. Creates a Bitbucket PR via the REST API (requires `BITBUCKET_USERNAME` + `BITBUCKET_APP_PASSWORD` in `.env`)

**No manual step is needed** when compile passes.  
If compile fails after all repair attempts, the push and PR are skipped and `pr_error` is set in the scaffold artifact — fix the compile errors and rerun.

---

## Definition of done (before calling generation "complete")

From `pgp_automation` module:

```bash
mvn -q test-compile
```

Must succeed for new/changed test classes. Fix compile errors in the same pass; do not hand off broken Java to humans.

---

## PACKAGE NAMING CONVENTION

All theia test classes must be under `scripts.api.theia.*`:

| Type | Package |
|------|---------|
| Root-level theia test | `scripts.api.theia` |
| Feature-specific test | `scripts.api.theia.<featureName>` |

**Examples from existing suite:**
- `scripts.api.theia.fetchMerchantInfo`
- `scripts.api.theia.validateAndFetchMerchantInfo`
- `scripts.api.theia.fetchPayOptions`

**Never use:** `scripts.theia.*` or any path outside `scripts.api.theia.*`

---

## VALIDATION CHECKLIST

- [ ] `orderId` generated fresh per test (not reused across test methods)
- [ ] `txnToken` obtained fresh per test from `InitTxn` / `initiateTransaction` response
- [ ] `OrderPay` constructor used — no manual body construction
- [ ] `requestTimestamp` = `System.currentTimeMillis()` or `Instant.now().toEpochMilli()`
- [ ] All theia paths from `Constants.NativeAPIResourcePath.*`
- [ ] `Txnstatushandlerinternal` correct casing confirmed before compilation
- [ ] QR tests assert `qrData` is non-empty AND poll for txn status separately
- [ ] Promo tests assert `promoStatus` and `discountAmount` in response
- [ ] `FetchCardDetails` asserts masked card numbers (not raw PAN)
- [ ] If `SoftAssertions softly` used: `softly.assertAll()` MUST be the final statement — omitting it means no assertion ever throws and the test is a fake green (MISSING_ASSERT_ALL validator will block generation)
