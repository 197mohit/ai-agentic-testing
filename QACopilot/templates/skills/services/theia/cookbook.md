# Theia — Test Cookbook

**Service:** `theia`
**Scope:** Seamless OrderPay, merchant/card info fetching, promo/EMI application, QR payment, txn status.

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
