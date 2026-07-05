---
service: insta
last_updated: 2026-05-25
version: 2.8
---

## Known Good Patterns
- **`IciciCorpNbQcValidation`** (with **`Validate_FetchPayInstrument`**) and **`assertPTCCommonResponse`**: **`body.resultInfo.resultCode`** **`"0000"`**; **`BankForm`** / **`RedirectForm`** use **`getActionUrl()`**, **`getMethod()`**, **`getType()`**, **`getContent()`** only (no **`redirectForm.headers`**).
- Real QC ExtendInfo tests replace generic **`MD=SQ&QC=Y`** copy-paste lists: **`validateIciciCorpNbQcMerchantOtpGen_extendInfoMapsToMdQco`**, **`validateIciciCorpNbQcStatusQuery_mdVAndQcYInBankCommLogs`** (instaproxy bank-comm logs show **`MD=V`**, **`QC=Y`**, **`Pmt_Date=`**), **`validateIciciCorpNbQcRegistration_redirectFormUsesEncryptedEnstr`**.
- **`LogsValidationHelper.verifyLogsOnPod(PG2LogsValidationHelper.setEnvService.instaproxy, orderId [, optionalSubstring])`**; mocks filter cleartext via **`MOCK_FED_ID`** / **`MOCK_TOKEN`** sentinels where policy requires **no `FEDID=` / `TOKEN=`** leakage tests.
- Instaproxy formatter (**PG-5920 diff**): class **`ICICICorporateNBQCService`** annotated **`@Component("ICICICorporateNBQCServiceImpl")`** extends **`BankService`**. **`formatTxnRequestMessage`** branches on **`obj.getParam(ICICICorporateNBQCConstants.PARAM_QC_FLOW, …)`** into **`private FormatterOutputTO buildBankPageRedirectRequest(FormatterInputTO obj, String flow)`** (calls **`validateSpid`**, **`buildEncryptedBankPagePayload`**, **`encrypt`**, **`icicicorpnbqc.html`** via loaded **`encryptedHtmlFileTemplate`**; placeholders include **`{requrl}`**, **`{enstr}`**, **`{PID}`**, **`{spidTag}`**) vs **`buildMerchantOtpRequest`** / public **`FormatterOutputTO doOTPRequest(FormatterInputTO obj)`** (**`connectGet`**). **`FLOW_BANK_OTP`** selects **`REG_SUBSEQUENT`** vs **`REG_REGISTRATION`** for **`REG=`** in the encrypted cleartext. Status path: **`formatQcStatusQryReqMessage`**, **`connectGet`**, **`parseQcStatusQryResponse`** → **`getQcStatusQryResponse(String xml)`** (Digester **`VerifyOutput` → `StatusQryResponseTO`**), then **`persistQcTokens(obj, sq.getFedId(), sq.getToken(), sq.getQcStatus(), …)`**. **`ICICIFormatterConstants`**: **`NB_PROPERTIES`**, **`NB_QC_HTML`** (**`icicicorpnbqc.html`**), **`MASTER_KEY`** (resolved into static **`masterKey`**). Callback / status branches read bank maps with keys such as **`ITC`**, **`PAID`**, **`QCSTATUS`**, **`QCMSG`**, **`FEDID`**, **`TOKEN`**, **`TRANID`**, **`AMT`**, **`BID`** (see formatter)—do not mirror-map those keys into **`pgp_automation`** assertions without a sampled contract.
- **`IciciNbQcCustomerState`** + **`IciciNbQcCustomerStateStore`** / **`IciciNbQcCustomerStateStoreImpl`**: **`upsert(IciciNbQcCustomerState)`**, **`find(merchantId, custRef, bankCode)`** back formatter token carry-over (unit-level expectations in **`ICICICorporateNBQCServiceTest`**).
- **`BankResponseServiceCoverageTest`**: **`resp.getStatusCode()`** **`isIn(200, 302, 500)`** (don’t hard-require only 200).
- **`com.paytm.pgplus.bank.service.to.StatusQryResponseTO`**: fields **`qcStatus`**, **`fedId`**, **`token`** with **`getQcStatus`/`setQcStatus`**, **`getFedId`/`setFedId`**, **`getToken`/`setToken`** (see diff snapshot **`QACopilot/outputs/diffs/full_diff_PG-6485_1ace5a1e_20260525_191739.txt`**).

## Known Bad Patterns
- In **`pgp_automation`** / QA automation classpath: **`import`**, **`new`**, or type-based assertions on **`StatusQryResponseTO`**, **`ICICICorporateNBQCService`**, **`IciciNbQcCustomerState*`** — formatter lives in **instaproxy**, not test CP.
- Treating typo **`assertPTcCommonResponse`** as a real symbol (correct helper is **`assertPTCCommonResponse`**).
- Referencing **`ICICIFormatterConstants.NB_HTML`** for this QC path — corporate QC HTML resource is **`NB_QC_HTML`** (**`icicicorpnbqc.html`**); **`NB_PROPERTIES`** is the properties stream for **`MASTER_KEY`** and shared NB config.
- Assuming **`TxnStatus`** / **`TxnStatusResponse`** (or **`GetPaymentStatus`** `body`) expose **`qcStatus`**, **`fedId`**, **`token`**, or raw **`QCSTATUS`** parity without a pinned JSON/XML contract sampled from env.
- Hard-coding **`resp.getStatusCode().isEqualTo(200)`** on **`BankResponseService`**/`RestAssured` paths that legitimately return **302** or **500** under mocks (see tolerant range above).
- Conflating Spring bean id **`ICICICorporateNBQCServiceImpl`** with a separate **`ICICICorporateNBQCServiceImpl.java`** implementation class—the concrete type in-tree is **`ICICICorporateNBQCService`**.

## Ticket History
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
- ExtendInfo **`MD=SQ`** (status query entry) vs instaproxy log evidence **`MD=V`** (**`ICICICorporateNBQCConstants.MD_STATUS_VERIFY`**) + **`QC=Y`** is covered indirectly by **`validateIciciCorpNbQcStatusQuery_mdVAndQcYInBankCommLogs`**; an explicit **`MD=SQ&QC=Y`** request→log pairing test remains a gap if product wants literal SQ in outbound bank URL logs.
- **`validateSpid(String)`** rejects **`SPID`** longer than **`ICICICorporateNBQCConstants.SPID_MAX_LENGTH`** (**`PaytmFormatterException`**); automation mostly omits **`SPID`** boundary / negative flows beyond **`ICICICorporateNBQCServiceTest.validateSpidRejectsLongValue`**.
- **`markDowngrade`**, **`tagDlqFlow`**, **`FormatterOutputTO#setAdditionalInfo3`** with **`ICICICorporateNBQCConstants.DLQ_FLOW_PREFIX`** and **`RU_WRAPPER` / `wrapRu`** quoting—no mirrored E2E assertion pack yet for downgrade/DLQ and double-wrapped **`RU`** edge cases.
- **`QCSTATUS`** (`QCSTATUS_FAIL` / `QCSTATUS_SUCCESS` constants) routing to **`emitQcMetric`**, **`markDowngrade`**, and **`persistQcTokens`** vs **`TxnStatus`** **`TXN_SUCCESS`**/**`TXN_FAILURE`** still needs end-to-end JSON samples (**`GetPaymentStatus`** vs **`TxnStatus.execute`**) before stable automation mapping.
- Suite skew: heavy **`MerchantType.UPIPUSHPG2`** / native **`ProcessTxnV1`** paths; **merchant-web** QC journeys and **`FLOW_REFUND`** / refund branch coverage are lightly specified in automation specs.
- **`assertPTCCommonResponse`** assumes a JSON instrument form; **`submitJsonFormInBrowser`**-only flows need an explicit guard so “redirect asserted” paths are not blindly reused.

If you mirror this file under **`QACopilot_latest/memory/`** or other trees, say if you want those copies synced too.
