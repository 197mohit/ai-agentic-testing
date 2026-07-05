# Business Flows: merchant-status

**Service:** `merchant-status` (ms-pgp Bitbucket repo: `merchant_status`)
**Purpose:** Exposes transaction/order status APIs — lets merchants query payment status, settlement info, and payment metadata after a PG transaction completes. READ-ONLY service.

---

## Architecture Position

```
User → Merchant/App → [Theia] → [Acquiring] → [Payments] → [Router] → [Insta/Bank]
                                                    │
                                                    ▼
                                          [PGPDB.ORDERS / TRANSACTIONS]
                                                    │
                                                    ▼
                                         [MERCHANT-STATUS] ← Merchant polls here
```

**Merchant-Status is READ-ONLY** — it reads final state after the payment pipeline completes.
**Test implication:** Always need a COMPLETED transaction first. Steps 1–3 are prerequisite setup.

**Who writes order state:** Insta/Router → Payments → Acquiring → PGPDB.ORDERS.
If TxnStatus says TXN_SUCCESS, GetPaymentStatus MUST also say TXN_SUCCESS.

---

## Critical Field Distinctions

| API | Status Field | Key Fields |
|-----|-------------|-----------|
| `TxnStatus` | `STATUS` (root, flat) | `TXNID`, `ORDERID`, `TXNAMOUNT`, `BANKTXNID`, `RESPCODE` |
| `GetPaymentStatus` | `body.resultInfo.resultStatus` | `body.txnId`, `body.orderId`, `body.txnAmount`, `body.cardScheme`, `body.rrnCode` |
| `OrderStatusV2` | `body.txnStatus` | `body.txnId`, `body.orderId`, `body.mid` |
| `TxnStatusList` | `TXN_LIST.STATUS` (array) | `TXN_LIST.TXNID[]`, `TXN_LIST.ORDERID[]` |
| `HandlerInternalTxnStatus` | `STATUS` (root) | `TXNID`, `BANKTXNID`, `BIN`, `LASTFOURDIGITS` |

---

## Test Scenario Templates

### Template A: Standard E2E (UI + TxnStatus + GetPaymentStatus)
```java
// SETUP: complete payment
OrderDTO orderDTO = new OrderFactory.PGOnly(Constants.MerchantType.AddnPay, theme)
    .setTXN_AMOUNT("20").build();
new CheckoutPage().createOrder(orderDTO);
CashierPageFactory.getCashierPage(theme).payBy(Constants.PayMode.CC, paymentDTO);
new ResponsePage().waitUntilLoads();

// TxnStatus confirmation
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.execute();
txnStatus.validateStatus("TXN_SUCCESS").validateTxnAmount(20.0)
         .validatePaymentMode("CC").AssertAll();

// ASSERTION: merchant-facing GetPaymentStatus
GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
    orderDTO.getORDER_ID(), orderDTO.getMID(), Constants.MerchantType.AddnPay.getKey()
).build();
Response msResp = new GetPaymentStatus(dto).execute();
SoftAssertions softly = new SoftAssertions();
softly.assertThat(msResp.jsonPath().getString("body.resultInfo.resultStatus")).isEqualToIgnoringCase("TXN_SUCCESS");
softly.assertThat(msResp.jsonPath().getString("body.resultInfo.resultCode")).isEqualTo("01");
softly.assertThat(msResp.jsonPath().getString("body.txnAmount")).isEqualToIgnoringCase("20.00");
softly.assertThat(msResp.jsonPath().getString("body.orderId")).isEqualToIgnoringCase(orderDTO.getORDER_ID());
softly.assertThat(msResp.jsonPath().getString("body.txnId")).isNotEmpty();
softly.assertAll();
```

### Template B: Negative — Order Not Found
```java
GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
    fakeOrderId, Constants.MerchantType.AddnPay.getId(), Constants.MerchantType.AddnPay.getKey()
).build();
Response resp = new GetPaymentStatus(dto).execute();
assertThat(resp.statusCode()).isEqualTo(200);           // always 200, never 404
assertThat(resp.jsonPath().getString("body.resultInfo.resultCode")).isEqualTo("334");
assertThat(resp.jsonPath().getString("body.resultInfo.resultMsg")).isEqualToIgnoringCase("Invalid Order Id.");
```

### Template C: OrderStatusV2
```java
Response response = new OrderStatus().getOrderStatus(mid, orderId);
softly.assertThat(response.jsonPath().get("head.clientId").toString()).isEqualToIgnoringCase("upi-app");
softly.assertThat(response.jsonPath().get("body.txnStatus").toString()).isEqualToIgnoringCase("TXN_SUCCESS");
softly.assertThat(response.jsonPath().get("body.mid").toString()).isEqualToIgnoringCase(mid);
```

### Template D: TxnStatusList
```java
Response response = PGPHelpers.executeTxnStatusList(mid, merchantKey, orderId, "ALL");
softly.assertThat(response.jsonPath().get("TXN_LIST.TXNID").toString()).isEqualToIgnoringCase("[" + txnId + "]");
softly.assertThat(response.jsonPath().get("TXN_LIST.STATUS").toString()).isEqualToIgnoringCase("[TXN_SUCCESS]");
softly.assertThat(response.jsonPath().get("TXN_LIST.REFUNDID").toString()).isEqualToIgnoringCase("[]");
```

---

## Core Flows

### Flow 1: TxnStatus — Standard Success

**API:** `com.paytm.api.TxnStatus(mid, orderId)` / **Test:** `scripts.merchantStatus.MerchantStatusTests`
**Merchant:** `Constants.MerchantType.AddnPay` / **Priority:** P0

**After completing payment, assert:**
- `validateTxnId(NON_EMPTY)`, `validateBankTxnId(NON_EMPTY)`
- `validateOrderid(orderId)`, `validateTxnAmount(20.0)`
- `validateStatus("TXN_SUCCESS")`, `validateRespCode("01")`
- `validatePaymentMode("CC")`, `validateGatewayName("HDFC")`

---

### Flow 2: TxnStatus — Pending (amount=77)

**Test:** `scripts.merchantStatus.MerchantStatusTests` / **Priority:** P1
- Special amount `77` triggers PENDING in test harness
- Assert: `STATUS == "PENDING"`, `RESPCODE == "402"`, `RESPMSG` contains "processing"

---

### Flow 3: TxnStatus — Failed

**Test:** `scripts.merchantStatus.MerchantStatusTests` / **Priority:** P1
- Pay with `PaymentDTO.CREDIT_CARD_FOR_FAILED_TXN`
- Assert: `STATUS == "TXN_FAILURE"`, `BANKTXNID` empty, `RESPCODE == "100233"`

---

### Flow 4: TxnStatus — Invalid OrderId (Negative)

**Test:** `scripts.merchantStatus.MerchantStatusTests` / **Priority:** P1
- Query with `orderId + "invalid"`
- Assert: `STATUS == "TXN_FAILURE"`, `RESPCODE == "810"`, `RESPMSG == "Payment failed due to a technical error..."`

---

### Flow 5: GetPaymentStatus — Success (App-invoke)

**API:** `com.paytm.api.GetPaymentStatus(GetPaymentStatusDTO)` / **Test:** `scripts.merchantStatus.AppInvokeMerchantStatusTests` / **Priority:** P0

**Full response assertions:**
```
body.resultInfo.resultStatus == "TXN_SUCCESS"
body.resultInfo.resultCode == "01"
body.txnId (non-empty), body.bankTxnId (non-empty)
body.orderId == orderId, body.txnAmount == "20.00"
body.txnType == "SALE", body.gatewayName == "HDFC"
body.bankName == "ICICINB", body.paymentMode == "CC"
body.cardScheme == "VISA", body.rrnCode (non-empty)
head.signature (non-empty), head.version == "v1"
```

---

### Flow 6: GetPaymentStatus — Pending / Failed / Invalid

Same as TxnStatus variants (Flows 2-4) but assertions use `body.resultInfo.*` path.
- Pending: `resultCode == "402"`
- Failed: `resultCode == "100233"`
- Invalid orderId: `resultCode == "334"`, `resultMsg == "Invalid Order Id."`

**Priority:** P1

---

### Flow 7: OrderStatusV2 — Success (CheckoutJS)

**API:** `com.paytm.api.OrderStatus().getOrderStatus(mid, orderId)` / **Test:** `scripts.merchantStatus.CheckoutJSmerchantStatusTests` / **Priority:** P0

**Response assertions:**
```
head.clientId == "upi-app", head.version == "V1", head.tokenType == "JWT"
body.txnStatus == "TXN_SUCCESS", body.txnType == "SALE"
body.resultInfo.resultStatus == "S", body.resultInfo.resultCodeId == "0000"
body.mid == mid, body.paymentMode (non-empty)
```

---

### Flow 8: OrderStatusV2 — Invalid OrderId (Negative)

Query with `orderId + "invalid"`:
- `body.txnId == ""`, `body.orderId == orderId + "invalid"`
- `body.txnStatus == "TXN_FAILURE"`, `body.txnResponseCode == "334"`
- `body.resultInfo.resultStatus == "S"` (API succeeded; order not found)

**Priority:** P1

---

### Flow 9: TxnStatusList — Success

**API:** `PGPHelpers.executeTxnStatusList(mid, merchantKey, orderId, "ALL")` / **Priority:** P1

**TXN_LIST array assertions:**
```
TXN_LIST.TXNID (non-empty), TXN_LIST.BANKTXNID (non-empty)
TXN_LIST.ORDERID == [orderId], TXN_LIST.STATUS == [TXN_SUCCESS]
TXN_LIST.TXNTYPE == [SALE], TXN_LIST.RESPCODE == [01]
TXN_LIST.REFUNDID == [] (empty)
```

---

### Flow 10: TxnStatusList — Pending/Failed/Invalid

- Pending (amount=77): `STATUS == [PENDING]`, `RESPCODE == [400]`
- Failed: `STATUS == [TXN_FAILURE]`, `RESPCODE == [810]`, `RESPMSG == "ORDER IS CLOSE."`
- Invalid orderId: `RESPCODE == [331]`, `RESPMSG == "No Record Found"`

**Priority:** P1

---

### Flow 11: HandlerInternalTxnStatus — Success

**API:** `new TxnStatus().getNativeStatus(mid, orderId).execute()` / **Priority:** P0

**Additional fields vs standard TxnStatus:**
- `BIN` (non-empty), `LASTFOURDIGITS` (non-empty)
- Standard fields: TXNID, BANKTXNID, ORDERID, STATUS, RESPCODE, etc.

---

### Flow 12: NativePaymentStatus — /api/v1/getPaymentStatus

**Test:** `scripts.merchantStatus.NativePaymentStatusTests` / **Priority:** P1

**Validation scenarios:**
- Blank orderId → INVALID_ORDER_ID
- Blank MID → INVALID_MID
- Invalid checksum → CHECKSUMMISMATCH (resultCode ~330)
- Success CC txn: `body.resultInfo.resultStatus == "S"`, `body.txnInfo.txnStatus` contains "SUCCESS"

**Variants:**
- v1: `/api/v1/getPaymentStatus` — standard
- v2: `/api/v1/v2/getPaymentStatus` — txnType-specific response (`setTxnTypeSpecificResponse = true`)
- v5: `/api/v1/v5/order/status` — PreAuth/Capture specific (with captureId conditionally)

---

### Flow 13: RecoveryStatus — /v1/recovery/status

**API:** `com.paytm.api.RecoveryStatusApi` / **Test:** `scripts.merchantStatus.RecoveryStatusTests` / **Priority:** P1

**Constructor:** `new RecoveryStatusApi(mid, merchantKey, orderId, "REPAYMENT")`
**Success response:** `body.resultInfo.resultStatus == "S"`, `body.merchantId == mid`, `body.deductionId` non-blank

**Negative scenarios:**
- Missing deductionType → INVALID_INPUT_DATA
- Checksum mismatch → CHECKSUMMISMATCH
- Body mid/orderId mismatch → INVALID_INPUT_DATA

---

### Flow 14: OdishaTransactionStatus — State-specific query

**Test:** `scripts.api.merchantStatus.odishaTransaction.OdishaTransactionStatus` / **Priority:** P1

Encrypted payload: `{MID}|{ORDER_ID}|{AMOUNT}` via AES/ECB/PKCS5Padding + HMAC SHA256.
Returns decrypted transaction status for state govt integrations.

---

## Pending Transaction Trigger
Amount `77` → PENDING status in test harness:
- TxnStatus: `RESPCODE == "402"`
- TxnStatusList: `RESPCODE == "400"`

## Failed Transaction Trigger
Card `PaymentDTO.CREDIT_CARD_FOR_FAILED_TXN` → TXN_FAILURE:
- TxnStatus: `RESPCODE == "100233"`
- TxnStatusList: `RESPCODE == "810"`

---

## DB Tables

| Table | Purpose | When to query |
|-------|---------|---------------|
| `PGPDB.FF4J_FEATURES` | Feature flags | `@BeforeClass` checks |
| `PGPDB.ORDERS` | Order/transaction state | Advanced assertions |

---

## Config Dependencies

- `LocalConfig.JWT_KEY` — required for OrderStatusV2 JWT signing
- `LocalConfig.PGP_HOST` — base URI
- FF4J: `merchantStatus.addCustIdInV2OrderStatusResponse`
- FF4J: `checksum.enabled` — affects RecoveryStatus checksum validation

---

## MerchantType Constants

| Type | Use Case |
|------|----------|
| `AddnPay` | Standard web + app checkout |
| `BIN_IN_RESPONSE_ADDNPAY` | Card BIN in response |
| `NATIVE_HYBRID` | CheckoutJS + Native |
| `PGOnly` | Standard web checkout |

---

## Known Gotchas

1. **TxnStatus vs GetPaymentStatus response shapes differ** — never mix assertions
2. **OrderStatusV2 JWT:** Missing `JWT_KEY` → HTTP 401
3. **HandlerInternalTxnStatus:** Same class (`TxnStatus`) but different method: `getNativeStatus(mid, orderId)`
4. **RecoveryStatus checksum:** If `CHECKSUM_ENABLED=true`, bad checksum blocked before controller
5. **TxnStatusList array:** `TXN_LIST.TXNID` is an array — always assert list size > 0

---

## Test Suite Coverage (R6)

| Test Class | Priority |
|-----------|----------|
| `scripts.merchantStatus.MerchantStatusTests` | P0 |
| `scripts.merchantStatus.AppInvokeMerchantStatusTests` | P0 |
| `scripts.merchantStatus.CheckoutJSmerchantStatusTests` | P0 |
| `scripts.merchantStatus.NativePaymentStatusTests` | P1 |
| `scripts.merchantStatus.RecoveryStatusTests` | P1 |
| `scripts.api.merchantStatus.txnStatusApp.TxnStatusAppTest` | P1 |
| `scripts.api.merchantStatus.txnStatusListApp.TxnStatusListAppTest` | P1 |
| `scripts.api.merchantStatus.odishaTransaction.OdishaTransactionStatus` | P1 |
