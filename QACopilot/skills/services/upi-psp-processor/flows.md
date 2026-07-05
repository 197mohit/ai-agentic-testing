# UPI PSP Processor — Payment Flows

**Service:** `upi-psp-processor` (UPI acquiring module in instaproxy)

---

## Architecture

```
Online: Theia → ProcessTxnV1(UPI_INTENT) → Instaproxy UPI PSP → PPBL/YES/AXIS → Bank callback → TxnStatus
Offline: StaticQrUpiPSPRequest → /instaproxy/secureresponse/PTYBLI/UPI/PUSH/RESP → Bank ACK → TxnStatus
Validate: UpiPspValidateVpa → /instaproxy/api/v1/upipsp/validateVpa
Fee: UpiPspConsultFee → /instaproxy/api/v1/upipsp/consultFee
```

---

## Flow 1: Static QR Push (PPBL — Paytm Payments Bank)

**Test:** `scripts.api.UPI.UpiPspProcessorTests` / **Endpoint:** `POST /instaproxy/secureresponse/PTYBLI/UPI/PUSH/RESP` / **Priority:** P0

```
StaticQrUpiPSPRequest.Builder(mid, orderId, txnAmount, payerVpa, payeeVpa, paymentInstrument, payerFee)
→ UpiPspProcessor.execute()
→ Assert: resultCode=SUCCESS, resultCodeId=001
→ Extract externalSerialNo
→ PGPHelpers.generateUpiIntentPayRequest(UPIIntentRequestDTO with ESN, txnStatus=SUCCESS, mid)
→ TxnStatus(mid, orderId).executeUntilNotPending()
→ Assert: TXN_SUCCESS, gatewayName=PPBL, paymentMode=UPI, respCode="01"
```

**Merchants:**
- `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_DISABLED_MID` — standard offline merchant
- `OFFLINE_NULL_UPI_CC_RISK_BLACKLIST_DISABLED_MID` — null category merchant

---

## Flow 2: External Order Pay — 3P Static QR (YES Bank)

**Test:** `scripts.api.UpiPsp.ExternalOrderPayTest` / **Endpoint:** `POST /instaproxy/api/v1/upipsp/externalOrderPay` / **Priority:** P0

```java
OrderPayUpiPsp.Builder()
    .setBankCode("YESF")
    .setTxnStatus("SUCCESS")   // or "FAILURE"
    .setOrderId(orderId).setPayeeVpa(payeeVpa).setMid(mid)
    .setBankTxnId(bankTxnId).setRefId(refId).setPayerVpa(payerVpa)
    .setTxnAmount(amount).build()
→ OrderPayUpiPspRequest.orderPayUniPsp(orderPayUpiPsp)
→ Assert: resultCode=ACCEPTED_SUCCESS, resultCodeId=001
→ Log check: ACQUIRING_CREATE_ORDER_PAY_V2 → deemedTxnInfo, flowType=3P_SQR
→ TxnStatus(mid, orderId).executeUntilNotPending()
```

**3P SQR Callback (pipe-separated):**
```
MID|ESN|Amount|Timestamp|TxnStatus|Message|ErrorCode|NA|PayerVPA|NPCI_RRN|...|InstrumentType
Example: 10726101|ESN123|200.00|2025:09:10 06:42:00|SUCCESS|Transaction success|00|NA|9520345244@ptyes|...
```

**Test methods:**
- `testTheSuccessTxn()` — TXN_SUCCESS, gatewayName=YESSQR
- `testTheFailureTxn()` — TXN_FAILURE, callback errorCode=U08
- `testTheE2ETxnWhenTxnReceived1HrDelay()` — fundBackTrigger=true → TXN_FAILURE

---

## Flow 3: Axis Bank Static QR

**Test:** `scripts.api.UpiPsp.StaticQrE2ETxn` / **Endpoint:** `POST /instaproxy/bankresponse/AXIF/UPI/RESPONSE` / **Priority:** P0

```java
AxisBankMockApi.axisBankMockApi(callbackUrl, payeeVpa, externalSerialNo, amount)
→ Verify instaproxy logs: bankCode=AXIF, txnStatus=SUCCESS, bankErrorCode=00
→ Verify PG2 downstream logs: resultCode=ACCEPTED_SUCCESS, flowType=3P_SQR, fundBackTrigger=false
→ TxnStatus(mid, esn).executeUntilNotPending()
→ Assert: TXN_SUCCESS, gatewayName=AXIF, paymentMode=UPI
```

---

## Flow 4: UPI CC Risk Blacklist (Offline PSP Processor)

**Test:** `scripts.api.UPI.UpiPspProcessorTests` / **Priority:** P0

```
DISABLED Flag (UPI_CC_RISK_BLACKLIST = OFF):
→ StaticQrUpiPSPRequest with paymentInstrument="UPI_CREDIT_CARD"
→ Assert: resultCode=SUCCESS, externalSerialNo non-empty
→ UPI Intent callback → TXN_SUCCESS

ENABLED Flag (UPI_CC_RISK_BLACKLIST = ON):
→ Same request with "UPI_CREDIT_CARD"
→ Assert: resultCode=FAIL, resultCodeId=009, subResultCodeId=00000011, resultMsg=risk reject
→ externalSerialNo empty — no TxnStatus created
```

**Merchants:**
- `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_DISABLED_MID` vs `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_ENABLED_MID`
- `OFFLINE_NULL_UPI_CC_RISK_BLACKLIST_DISABLED_MID` vs `OFFLINE_NULL_UPI_CC_RISK_BLACKLIST_ENABLED_MID`

---

## Flow 5: UPI PSP Consult Fee (MDR per Subtype)

**Test:** `scripts.api.UpiPsp.UpiPspConsultFeeTest` / **Endpoint:** `POST /instaproxy/api/v1/upipsp/consultFee` / **Priority:** P0

```java
// InitTxn → ProcessTxnV1(UPI_INTENT) → extract ESN from deeplink
// Log check: merchantAllowedUpiPaymentInstruments = VOUCHER, CREDIT_CARD, PPI_WALLET, CREDITLINE_ALL

UpiPspConsultFee(mid, txnAmountStr, paymentFee=0, payeeVpa, externalSerialNo,
                 payerPaymentInstrument, subAccountTypeValue)
→ Assert: resultCode=SUCCESS, convenienceFeeValidation=MATCH

// Then InstaproxyPtybliResponse(txnAmount, esn, bankRrn, callbackPaymentInstrument, paymentType)
→ TxnStatus(mid, orderId).executeUntilNotPending() → TXN_SUCCESS
```

**UPI Subtype Instrument Types:**

| Instrument | callbackPaymentInstrument | paymentType | subAccountTypeValue |
|-----------|--------------------------|-------------|---------------------|
| `UPI_SAVINGS` | `""` (empty) | `"UPI"` | `""` |
| `UPI_CREDIT_CARD` | `"CREDIT_CARD"` | `"upiCcBin"` | `""` |
| `UPI_CREDITLINE` | `"CREDITLINE_CREDITLINE01"` | `"CREDITLINE"` | `"CREDITLINE01"` |

**Credit Line Callback Format:**
```
10744326|{ESN}|{amount}|2025:09:11 05:47:32|SUCCESS|Transaction success|00|NA|vpa@ptyes|...|CREDITLINE!NA!NA!NA!NA
```
**Merchant:** `MDR_FEE_ON_UPI_SUBTYPE` / **User Label:** `UPIPG2FF4JCONFIGUSER`

---

## Flow 6: UPI Collect Transaction (PG2 Online)

**Test:** `scripts.api.UPI.UPICollectTransactionPG2` / **Priority:** P0

```java
Validate_FetchPayInstrument(txnToken, initTxnDTO, payMethod, status)
→ FetchPaymentOption/V2 response: resultCode=0000, contains "UPI_COLLECT" or "BHIM UPI"
→ ProcessTxnV1Request with paymentMode="UPI"
→ TxnStatus validation
```

---

## Flow 7: UPI Lite Payment

**Test:** `scripts.api.UPI.UpiLite` / **Priority:** P1

> 2 transaction sub-flows (Online Push, Offline QR Push) + 6 feature-flag tests for `UPI_LITE_ENABLED`.

### Merchants
| Constant | Use |
|----------|-----|
| `MerchantType.UPI_LITE_CC` | Primary Lite merchant (online + offline QR push) |
| `MerchantType.UPILITE` | FF4J flag test merchant |

**User label:** `Label.UPILITECC` — `getForRead` for online, `getForWrite` for offline QR.

---

### Sub-flow A — Online Push (validateUpiPushLiteTxn)

```java
User user = userManager.getForRead(Label.UPILITECC);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), MerchantType.UPI_LITE_CC).build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();

// FPO V2 — CRITICAL: 3 extra params: mid, orderId, isLiteEligible, tpap
FetchPaymentOptionsDTO fpoDto = new FetchPaymentOptionsDTO.Builder(txnToken)
        .setMid(MerchantType.UPI_LITE_CC.getId())
        .setGenerateOrderId(initTxnDTO.getBody().getOrderId())
        .setIsLiteEligible(true)      // CRITICAL — drives UPI_LITE in response
        .setTpap(true)                // CRITICAL — required for Lite
        .build();
FetchPaymentOptionV2 fpo = new FetchPaymentOptionV2(initTxnDTO.getBody().getMid(),
        initTxnDTO.orderFromBody(), fpoDto);
Assertions.assertThat(fpo.execute().jsonPath()
        .getString("body.merchantPayOption.paymentModes.paymentMode")).contains("UPI_LITE");

// ProcessTxnV1 — 6-arg Builder (mid, txnToken, orderId, null, null, null)
ProcessTxnV1Request req = new ProcessTxnV1Request.Builder(
        MerchantType.UPI_LITE_CC.getId(),
        initTxnResponse.getBody().getTxnToken(),
        initTxnDTO.getBody().getOrderId(),
        null, null, null)             // custId=null, txnAmount=null, extra=null
    .setPaymentMode("UPI_LITE")       // NOT "UPI"
    .setPreferredOtpPage("bank")
    .setAuthMode("USRPWD")
    .setChannelCode("push")
    .setChannelId("WAP")
    .setUpiAccRefId("236077")
    .setCreditBlock(PaymentDTO.LITE_CREDITBLOCK)   // NOT CC_CREDITBLOCK
    .build();
ProcessTxnV1Response response = NativeHelpers.executeProcessTxnV1(req);

// Extract ARPC from response — Lite specific
String arpc = response.getBody().getUpiLiteResponseData().getArpc();

// TxnStatus — gatewayName = "PPBEX" (same as UPI CC)
TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), initTxnDTO.getBody().getOrderId());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS")
         .validatePaymentMode("UPI")   // TxnStatus shows "UPI" not "UPI_LITE"
         .validateGatewayName("PPBEX") // NOT "PPBL"
         .validateRespCode("01").validateRespMsg("Txn Success")
         .AssertAll();

// Log check — confirm arpc in callback
String pay = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy,
        initTxnDTO.getBody().getOrderId(), "Payment Request");
String esn = pay.substring(pay.indexOf("Payment Request") + 54, pay.indexOf(" | URL"));
String callBack = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy,
        esn, "Payload received from UPI");
Assertions.assertThat(callBack).contains("\"arpc\":\"" + arpc + "\"");
```

---

### Sub-flow B — Offline QR Push (validateUpiPushOffline)

```java
User user = userManager.getForWrite(Label.UPILITECC);   // getForWrite for offline
Constants.MerchantType merchantType = Constants.MerchantType.UPI_LITE_CC;
String qrCodeId = QRHelper.generateQRViaWallet(merchantType);

// FetchQRDetails V2 with isLiteEligible
FetchQRPaymentDetailsDTO dto = new FetchQRPaymentDetailsDTO.Builder()
        .setQRCodeId(qrCodeId).setMID(merchantType.getId())
        .setTokenType("SSO").setToken(user.ssoToken())
        .setIsLiteEligible(true).build();
dto.getHead().setVersion("v2");
JsonPath fetchQRResponse = new FetchQRPaymentDetails(dto, "V2").execute().jsonPath();
Assertions.assertThat(fetchQRResponse.getString(
        "body.paymentOptions.merchantPayOption.paymentModes.paymentMode")).contains("UPI_LITE");
String orderId = fetchQRResponse.getString("body.paymentOptions.orderId");

// ProcessTxnV1 — 8-arg Builder for offline Lite
ProcessTxnV1Request req = new ProcessTxnV1Request
        .Builder(merchantType.getId(), "SSO", user.ssoToken(), orderId, "2", null, "UPI_LITE", null)
    .setQRCodeId(qrCodeId)
    .setExtendInfoStaticFlow()                      // offline static QR
    .setCreditBlock(PaymentDTO.LITE_CREDITBLOCKQR)  // QR-specific block — NOT LITE_CREDITBLOCK
    .setRiskExtendInfo(PaymentDTO.LITE_RISKEXTENDEDINFO)  // offline only
    .setChannelId("APP")
    .build();
// Access Lite request data (triggers internal setup)
req.getBody().getUpiLiteRequestData();
ProcessTxnV1Response response = NativeHelpers.executeProcessTxnV1(req);
String arpc = response.getBody().getUpiLiteResponseData().getArpc();

// TxnStatus
TxnStatus txnStatus = new TxnStatus(merchantType.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll();

// Log check
String pay = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, orderId, "Payment Request");
String esn = pay.substring(pay.indexOf("Payment Request") + 54, pay.indexOf(" | URL"));
String callBack = verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, esn, "Payload received from UPI");
Assertions.assertThat(callBack).contains("\"arpc\":\"" + arpc + "\"");
```

---

### FF4J Flag Tests (staticPrefUpdateApi)

```java
// Enable/disable UPI_LITE_ENABLED pref per merchant
staticPrefUpdateApi ss = new staticPrefUpdateApi();
ss.buildRequestStaticPref("UPI_LITE_ENABLED", "Y", mid);  // "Y" or "N"
ss.execute();

// FPO isLiteEligible matrix:
// UPI_LITE_ENABLED=Y + isLiteEligible=false → UPI_LITE NOT in FPO (pref wins)
// UPI_LITE_ENABLED=N + isLiteEligible=true  → UPI_LITE IN FPO  (eligibility wins)
// UPI_LITE_ENABLED=N + isLiteEligible=false → UPI_LITE NOT in FPO
```

---

## Flow 8: UPI Credit Card Payment

**Test:** `scripts.api.UPI.UpiCreditCard` / **Priority:** P1

> 3 sub-flows: Online Push, Online Collect, Offline QR. All use `Label.UPILITECC` + `MerchantType.UPI_LITE_CC`.

**Online Push (validateUpiPushCCTxn):**
```
InitTxn(UPILITECC ssoToken, UPI_LITE_CC) → FetchPaymentOptionV2(txnToken)
→ ProcessTxnV1(mid, txnToken, orderId, null)  ← custId = null
    .setPaymentMode("UPI")                     ← NOT "UPI_CREDIT_CARD"
    .setPreferredOtpPage("bank")
    .setChannelCode("push").setChannelId("WAP")
    .setMpin(PaymentDTO.CC_MPIN)
    .setRiskExtendInfo(PaymentDTO.CC_RISKEXTENDEDINFO)
    .setCreditBlock(PaymentDTO.CC_CREDITBLOCK)
→ TxnStatus: validateGatewayName("PPBEX")     ← NOT "PPBL"
→ Log: instaproxy "Payload received from UPI" contains "paymentInstrument":"CREDIT_CARD"
```

**Online Collect (validateUpiCollectCCTxn):**
```
InitTxn(UPILITECC, UPI_LITE_CC, txnAmount="90")
→ ProcessTxnV1(mid, txnToken, orderId, "PTM" + orderId)  ← custId = "PTM" + orderId
    .setPaymentMode("UPI").setAuthMode("USRPWD")
    .setPayerAccount("test9972746530@paytm")
→ NativeHelpers.submitJsonFormInBrowser → ResponsePage.assertAll()
→ Log: "paymentInstrument":"CREDIT_CARD"
```

**Offline QR Push (validateUpiPushCCTxnOffline):**
```
userManager.getForWrite(UPILITECC)
→ QRHelper.generateQRViaWallet(UPI_LITE_CC)
→ FetchQRPaymentDetails(qrCode, mid, "SSO", ssoToken, "v2")
→ orderId = fetchQRResponse.body.paymentOptions.orderId
→ ProcessTxnV1(mid, "SSO", ssoToken, orderId, "2")  ← 5-arg: includes tokenType + amount
    .setPaymentMode("UPI").setChannelCode("push").setChannelId("APP")
    .setQRCodeId(qrCodeId).setUpiAccRefId("242393")
    .setMpin(CC_MPIN).setRiskExtendInfo(CC_RISKEXTENDEDINFO).setCreditBlock(CC_CREDITBLOCK)
    .setExtendInfoStaticFlow().setCardInfo(null)      ← offline specific
→ TxnStatus: TXN_SUCCESS
```

**FPO ccOnUPI flag tests (validateccOnUPIAllowedTrue/2/3):**
```
InitTxn(ZEROWALLET user, UPI_CC_ADDNPAY / UPI_CC_ADDNPAY_OFF / UPI_CC_ADDNPAY_NO)
→ FetchPaymentOptionV2 → assert body.ccOnUPIAllowed = "true"
```

---

## Flow 9: UPI PPI Wallet Payment

**Test:** `scripts.api.UPI.UpiPPIWallet.validateUpiPpiWalletCollectTxn()` / **Priority:** P1

```java
InitTxn(ssoToken, UPIPPI_WALLET_ENABLED_MID, txnAmount="2")
→ FetchPaymentOption: Assert upiSubTypeMerchantEligibility contains "UPI_PPIWALLET"
→ ProcessTxnV1Request.Builder(mid, txnToken, orderId, instaproxyRef)
    .setPaymentMode("UPI").setAuthMode("USRPWD")
    .setPayerAccount("9759417329@paytmwallet")  // PPI wallet account
→ Assert ProcessTxnV1Response: bankForm.pageType=redirect, actionUrl non-null, method=POST
→ TxnStatus → TXN_SUCCESS
```

---

## Flow 10: Block Collect Request (MCC-based Regulatory)

**Test:** `scripts.api.UPI.BlockCollectRequest` / **Priority:** P0

**Regulatory rules:**
- MCC 5816 (Financial Institutions): Max 2000 INR for UPI Collect
- MCC 4814 (Financial Services): Max 5000 INR for UPI Collect
- Controlled by FF4J: `theia.blockUpiCollecForMcc`

```
BLOCK scenario (amount > threshold, flag=ON):
→ FF4JFlags.enable("theia.blockUpiCollecForMcc")
→ InitTxn(user, MCC_5816_MID, txnValue="2001.00")
→ FetchPaymentOptionV5 → No "UPI" channelCode in options (only "PUSH" variants)

ALLOW scenario (amount < threshold, flag=ON):
→ InitTxn(user, MCC_5816_MID, txnValue="1999.00")
→ FetchPaymentOptionV5 → "UPI" channelCode present

ALLOW scenario (flag=OFF):
→ RedisAPI.deleteKey("FF4J_FEATURE_theia.blockUpiCollecForMcc")
→ Any amount → "UPI" channelCode always present
```

**Test methods:**
- `CollectRequestBlockFOR_5816()` — blocks
- `CollectRequestNotBlockFOR_5816()` — allows (< threshold)
- `CollectRequestNotBlockFOR_5816_FF4J_OFF()` — allows (flag off)

---

## Flow 11: VPA Validation (Offline UPI PSP)

**Test:** `scripts.UPI.OfflineUpi.UpiPspValidateVpaTest` / **Endpoint:** `POST /instaproxy/api/v1/upipsp/validateVpa` / **Priority:** P0

**Authentication (all 3 mandatory):**
```
Headers: clientId="OCIL", requestTimestamp=epoch seconds, signature=JWT
```

**JWT:** `PGPHelpers.createJsonWebToken(tokenMap, ISSUER.ts, UPI_PSP_PAYMENT_STATUS_JWT_KEY)`

**Validation Scenarios:**

| Scenario | resultCode | resultCodeId | subResultCode | npciErrorCode |
|----------|-----------|--------------|---------------|---------------|
| Valid online VPA | SUCCESS | 001 | - | - |
| Valid offline VPA | SUCCESS | 001 | - | - |
| Multiple MIDs per VPA | FAIL | 009 | 15003 | YG |
| VPA inactive | FAIL | 009 | 15002 | ZE |
| Merchant blocked | FAIL | 009 | 15001 | ZE |
| VPA does not exist | FAIL | 009 | 15006 | ZH |
| Acquiring inactive | FAIL | 009 | 15004 | ZE |
| Missing clientId | PARAM_ILLEGAL | 007 | 15009 | YG |
| Missing timestamp | PARAM_ILLEGAL | 007 | - | - |
| Invalid JWT | FAIL | 009 | 15007 | YG |

**Feature Tags (pipe-separated) — instrument eligibility:**

| Tag | Meaning |
|-----|---------|
| `05` | UPI Credit Card ineligible |
| `06` | UPI PPI Wallet ineligible |
| `11` | UPI CC small merchant |
| `12` | UPI PPI Wallet small merchant |
| `13` | UPI Credit Line small merchant |
| `31` | UPI Credit Line large merchant |

- All enabled → `featureTags=""` (empty)
- All disabled (small merchant) → `featureTags="05|06|11|12|13|31"`

**Response fields (success):** resultCodeId, resultCode, resultMsg, npciErrorCode, brandName, franchise, genre, ifsc, legalName, merchantName, merchantType, mid, mcc, sid, tid, onboardingType, settlementType, verifiedMerchant, featureTags

---

## Flow 12: DQR Create (Allowed TPAP)

**Test:** `scripts.UPI.OnlineUpi.AllowedTpapCloseOrderTests` / **Priority:** P1
Validates only allowed TPAP integrations can create DQRs via instaproxy.

---

## Flow 13: Credit Line Offline DQR

**Test:** `scripts.api.UPI.creditLine.CreditLine_Offline_DQRTest` / **Priority:** P1
Validates offline merchants with credit line feature enabled can generate DQRs with credit line markers.

---

## Failure Scenarios

| Scenario | Response | Test |
|----------|---------|------|
| UPI CC Risk Blacklist | resultCode=FAIL, subResultCodeId=00000011 | `*RISK_BLACKLISTEnabled()` |
| Payment failure callback | TxnStatus=TXN_FAILURE, respCode=810 | `testTheFailureTxn()` |
| Delayed callback (>1hr) | fundBackTrigger=true, TXN_FAILURE | `testTheE2ETxnWhenTxnReceived1HrDelay()` |
| Collect blocked (MCC) | No "UPI" channelCode in FetchPayOptions | `CollectRequestBlockFOR_5816()` |
| Fee mismatch | convenienceFeeValidation=MISMATCH | `UpiPspConsultFeeTest` |

---

## Key Endpoint Map

| Endpoint | Flow | Description |
|----------|------|-------------|
| `/instaproxy/secureresponse/PTYBLI/UPI/PUSH/RESP` | 1 | PPBL UPI push response |
| `/instaproxy/bankresponse/AXIF/UPI/RESPONSE` | 3 | Axis Bank UPI callback |
| `/instaproxy/api/v1/upipsp/externalOrderPay` | 2 | 3P SQR external order pay |
| `/instaproxy/api/v1/upipsp/consultFee` | 5 | UPI PSP fee consultation |
| `/instaproxy/api/v1/upipsp/validateVpa` | 11 | VPA validation (offline) |

---

## Test Class → Suite Mapping

| Test Class | Suite |
|-----------|-------|
| `scripts.api.UpiPsp.ExternalOrderPayTest` | upi.xml (R1) |
| `scripts.api.UpiPsp.StaticQrE2ETxn` | upi.xml (R1) |
| `scripts.api.UpiPsp.UpiPspConsultFeeTest` | upi.xml (R1) |
| `scripts.api.UPI.UPICollectTransactionPG2` | upi.xml (R1) |
| `scripts.api.UPI.UpiLite` | upi.xml (R1) |
| `scripts.api.UPI.UpiCreditCard` | upi.xml (R1) |
| `scripts.api.UPI.UpiPPIWallet` | upi.xml (R1) |
| `scripts.api.UPI.BlockCollectRequest` | upi.xml (R1) |
| `scripts.api.UPI.UpiPspProcessorTests` | upi_offline.xml (R1) |
| `scripts.UPI.OfflineUpi.UpiPspValidateVpaTest` | upi_offline.xml (R1) |
| `scripts.api.UPI.creditLine.CreditLine_Offline_DQRTest` | upi_offline.xml (R1) |

---

## FF4J Flags

| Flag | Flow | Effect |
|------|------|--------|
| `theia.blockUpiCollecForMcc` | 10 | Block/allow UPI collect by MCC + amount |
| `upi.cc.risk.blacklist.enabled` | 4 | Enable UPI CC risk rejection at PSP |
| `instaproxy.upipsp.router` | 1-5 | Route transactions to PSP |

---

## Flow 12: Non-ReqAuth PPI Wallet (PPBL / COTP Path)

**Test:** `scripts.api.UpiPsp.UpiPspConsultFeeTest` / **Priority:** P1

```java
// Non-reqauth = PPBL direct path — no bank redirect, no bankForm in response
// payerAccount must be @paytmwallet VPA (NOT @paytm)

User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
String mid = Constants.MerchantType.UPIPPI_WALLET_ENABLED_COTP_MID.getId();
String orderId = CommonHelpers.generateOrderId();

InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(),
        Constants.MerchantType.UPIPPI_WALLET_ENABLED_COTP_MID)
    .setTxnValue("200").build();
InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
String txnToken = initTxnResponse.getBody().getTxnToken();

// FPO — PPI wallet eligibility check
FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).build();
FetchPaymentOption fetchPaymentOption = new FetchPaymentOption(mid,
        initTxnDTO.orderFromBody(), fetchPaymentOptionsDTO);
JsonPath fpoJson = fetchPaymentOption.execute().jsonPath();
Assertions.assertThat(fpoJson.getString("body.upiSubTypeMerchantEligibility"))
    .contains("UPI_PPIWALLET");  // NOT "PPI_WALLET"

// ProcessTxnV1 — UPI collect via paytmwallet VPA (non-reqauth path)
ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
        mid, txnToken, orderId, "PTM" + orderId)
    .setPaymentMode("UPI")
    .setAuthMode("USRPWD")
    .setPayerAccount("9759417329@paytmwallet")  // @paytmwallet, NOT @paytm
    .build();
ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);

// Assert direct SUCCESS — no bankForm redirect here (that's only reqauth/Axis path)
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).isEqualTo("S");
Assertions.assertThat(ptcResponse.getBody().getResultInfo().getResultCode()).isEqualTo("SUCCESS");

// Log verification — REQ_AUTH must be absent for non-reqauth path
String logs = LogsValidationHelper.verifyLogsOnPod(
        PG2LogsValidationHelper.setEnvService.theia_facade, orderId, "ACQUIRING_PAY_ORDER");
Assertions.assertThat(logs).doesNotContain("\"authRequestType\":\"REQ_AUTH\"");

// TxnStatus — always poll (async)
TxnStatus txnStatus = new TxnStatus(mid, orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").AssertAll();
```

**Key Distinctions:**

| | ReqAuth (Axis/YES 3P) | Non-ReqAuth (PPBL/COTP) |
|--|---|---|
| Merchant | `UPIPPI_WALLET_ENABLED_MID` | `UPIPPI_WALLET_ENABLED_COTP_MID` |
| VPA | N/A (bank redirect) | `@paytmwallet` (NOT `@paytm`) |
| ProcessTxnV1 response | `bankForm.pageType="redirect"` | `resultInfo.resultStatus="S"` |
| Log check | `contains("REQ_AUTH")` | `doesNotContain("REQ_AUTH")` |

---

## Notes for QA

1. **Parallel Execution:** UPI PSP API tests are safe to parallelize (no WebDriver)
2. **Offline merchant:** Flows 1, 4, 11 require offline merchant configs in test data
3. **Log validation:** Flows 2, 3, 5, 12 verify pod logs — requires `LogsValidationHelper` server access
4. **Callback format:** Pipe-separated string; field positions are critical — wrong position = silent failure
5. **ESN extraction:** Flow 5 extracts ESN from deeplink (`deeplink.substring(deeplink.indexOf("tr")+3, deeplink.indexOf("&am"))`)
6. **Mock bank:** Flow 3 uses `AxisBankMockApi` — verify mock endpoint configured before run
7. **Fee calculation:** Flow 5 validates merchant-specific MDR rates from DB config
8. **Non-reqauth vs reqauth:** Flow 12 (PPBL/COTP) has NO bankForm; Flow 9 (Axis/YES) has bankForm redirect
