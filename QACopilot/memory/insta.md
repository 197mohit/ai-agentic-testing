---
service: insta
last_updated: 2026-05-31
version: 4.9
---

## Known Good Patterns
- **`IciciCorpNbQcValidation` @BeforeClass** uses `Assertions.assertThat(LocalConfig.INSTA_CREATE_ORDER_KEY).isNotNull()` so Insta-backed order/create paths fail fast when the key is missing.
- **`Validate_FetchPayInstrument(String txnToken, InitTxnDTO initTxnDTO, String payMethod, String status)`**: builds `FetchPaymentOptionsDTO` via `.Builder(txnToken)`, runs `FetchPaymentOption` with `initTxnDTO.getBody().getMid()` and `initTxnDTO.orderFromBody()`, asserts `body.resultInfo.resultCode` is `"0000"`.
- **`ProcessTxnV1Request.Builder(...)` QC shapes**: `"PTM" + orderId` as merchant order id segment; **`ExtendInfo#setAdditionalInfo` is always a single `String`**, e.g. `MD=QCOR&QC=Y&REG=REG_REGISTRATION`, `MD=QCO&QC=Y&REG=REG_SUBSEQUENT&FEDID=...&TOKEN=...`, `MD=QCOTG&QC=Y&PAYER_MOBILE_NO=<mobile>` — not a `Map`.
- **`assertPTCCommonResponse(ProcessTxnV1Response ptcResponse)`**: `getBody().getBankForm().getPageType()` equals `"redirect"`; `getRedirectForm()` has non-null **`actionUrl`**, **`method`** `"post"`, **`type`** `"redirect"`, non-null **`content`**.
- End-state checks: **`ResponsePage`** (`validatePaymentMode`, `validateGatewayName`, `validateBankName`, `validateStatus`, `validateRespCode`, `assertAll`) and **`TxnStatus(mid, orderId)`** (`executeUntilNotPending`, fluent `validateStatus` / `validateGatewayName` / `validatePaymentMode`, `AssertAll`).
- **`LogsValidationHelper.verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, orderId [, "StatusQry req before encryption"])`**: registration flow asserts log contains **`REG=N`** while ExtendInfo used **`REG=REG_REGISTRATION`**; subsequent OTP flow asserts **`REG=Y`** after `REG=REG_SUBSEQUENT`; status-query test looks for **`MD=V`**, **`QC=Y`**, **`Pmt_Date=`** (with fallback poll if MD=V substring missing).
- **`validateIciciCorpNbQcRegistration_redirectFormUsesEncryptedEnstr`**: encrypted evidence heuristic uses substrings **`encryptedString=`**, **`EncryptDecryptUtil`**, or **`{enstr}`** absence in logs.
- **`BankResponseServiceCoverageTest#seedPendingIciciNbQcTxn`**: returns **`InitTxnDTO`** after **`NativeHelpers.executeProcessTxnV1`** + **`assertPTCCommonResponse`** — **no** `submitJsonFormInBrowser` — leaves txn pending for callback tests.
- **ICICI NB QC BankResponseService callbacks** (`testIciciNbQcCallbackSuccess_updatesTxnStatus` / `_Failure_`): `Map` keys include **`ORDERID`** (= `esn`, here same as `orderId`), **`UDF_1`** (= `initTxnDTO.getBody().getOrderId()`), **`TXNAMOUNT`** from **`initTxnDTO.txnAmountFromBody()`**, **`QCSTATUS`** (`SUCCESS` / `FAILURE`), **`BANKNAME`**, **`STATUS`**, **`MID`**, **`FEDID`**, **`TOKEN`**, then **`BankResponseServiceAPI.postBankResponseGenericBankCode(Constants.Bank.ICICI.toString(), buildUrlEncodedBody(params))`**.
- Formatter repo touchpoints (**not on `pgp_automation` test classpath**) to read when interpreting bank payloads/logs: **`com.paytm.pgplus.bank.service.to.StatusQryResponseTO`**, **`ICICICorporateNBQCService`**, **`ICICICorporateNBQCConstants`** (e.g. QC-flow param wiring such as **`PARAM_QC_FLOW`**), **`ICICIFormatterConstants`**, **`IciciNbQcCustomerState` / `IciciNbQcCustomerStateStore` / `IciciNbQcCustomerStateStoreImpl`**, template **`icicicorpnbqc.html`**, unit coverage in **`ICICICorporateNBQCServiceTest`**.

## Known Bad Patterns
- **`PaymentDTO`**: wrong setters (`setCardNumber`, `setExpiryMonth`, `setExpiryYear`, `setCardCVV`) — use **`setCreditCardNumber` / `setDebitCardNumber`**, **`setExpMonth`**, **`setExpYear`**, **`setCvvNumber`** (see `PG_MerchantStatus_TestCookbook.md`).
- **`PGPBaseTest`**: do not assume fictitious helpers like `executePaymentFlow(OrderDTO)` or `User#getCreditCard()`; **`User`** is token/mobile helpers only. For merchant-status-shaped APIs vs PG txn confirmation use **`TxnStatus`** / **`TxnStatusResponse`** getters, not **GetPaymentStatus** response shapes interchangeably with PG **`STATUS`**/`RESPCODE` fields.
- **`ExtendInfo#setExtendInfo` / `setAdditionalInfo`**: must be plain **`String`** — never pass a **`Map`** where the API expects encoded query-style text.
- **Callback identity**: **`ORDERID`** vs **`UDF_1`** must stay aligned with **`InitTxnDTO`** (`testIciciNbQcCallback*` uses `esn` / `orderId` from `getBody().getOrderId()`); **`TXNAMOUNT`** must match **`txnAmountFromBody()`** — hardcoding a different amount will desync signature/validation expectations.
- **Log vs ExtendInfo `REG=*`**: **`REG=REG_REGISTRATION`** in ExtendInfo still produces wire/log **`REG=N`** in registration-path assertions — do not flip the expected log token without verifying the formatter mapping.
- **Cross-repo imports**: do not add formatter POJOs to **`pgp_automation`** just for assertions; **`ICICICorporateNBQCServiceTest`** and similar are formatter-unit scope, not Insta E2E substitutes.

## Ticket History
- PG-6606 (2026-05-31)
- PG-6606 (2026-05-30)
- PG-6606 (2026-05-28)
- PG-6766 (2026-05-26)
- PG-6748 (2026-05-26)
- PG-6733 (2026-05-26)
- PG-6732 (2026-05-25)
- PG-6721 (2026-05-25)
- PG-6485 (2026-05-25)
- PG-6485 (2026-05-24)
- PG-5931 (2026-05-20)
- PG-5931 (2026-05-17)
- PG-5931 (2026-05-16)
- PG-5851 (2026-05-15)
- PG-5851 (2026-05-14)
<!-- One line per ticket, most recent first — auto-appended, never edited by LLM -->

## Open Observations
- **Hitachi** / **Axis** behaviour in QC-adjacent flows remains unconfirmed in Insta QA notes (hypothesis only until mirrored in `IciciCorpNbQcValidation` / pod logs).
- **`validateIciciCorpNbQcStatusQuery_mdVAndQcYInBankCommLogs`** asserts **plaintext log substrings** (`MD=V`, `QC=Y`, `Pmt_Date=`); whether every field populated on **`StatusQryResponseTO`** (e.g. **`qcStatus`**, **`fedId`**, **`token`**) surfaces byte-for-byte in **`ICICICorporateNBQCService`** bank-communication logs after response parsing is not closed — formatter changes in **`StatusQryResponseTO`** / **`ICICICorporateNBQCService`** could shift log text without failing this substring-based test.
- Branch coverage gaps vs formatter: deeper paths inside **`ICICICorporateNBQCService`** (e.g. SPID validation helpers, OTP / status-query branching, refund or DLQ or metrics hooks if present), plus **`icicicorpnbqc.html`** placeholder rendering, may be covered mainly by **`ICICICorporateNBQCServiceTest`** rather than **`IciciCorpNbQcValidation`** — substring log assertions should not be treated as proof those branches exercised end-to-end.
