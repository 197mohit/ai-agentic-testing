# Business Flows: notification-service

**Services covered:**
- `pgproxy-notification` — acquiring/void/payment notify adapter (AlipayPlus protocol)
- `notificationQueueHandler` (NQH) — Kafka consumer that dispatches SMS, email, push, peon notifications
- `communicationGateway` (CG) — downstream dispatch for SMS/email/push/peon/WhatsApp
- `mapping-service` — CRUD for per-MID SMS/email notification templates and global config

**Test packages:**
- `scripts.notification` — `NotificationTest`, `NotificationTemplate`, `AcquiringOrderCloseNotify`
- `scripts.notificationTemplate` — `TestSmsTemplate`, `TestEmailTemplate`, `TestGetNotificationGlobalConfig`
- `scripts.notificationLatestApi` — `VoidNotifyApi`
- `scripts.Native` — `NativePeon` (peon/S2S for native flows)
- `scripts.PeonTxn` — peon for checkout-JS flows

---

## Architecture / Service Map

```
Payment completes
    |
    +--> pgproxy-notification  (REST adapter; publishes Kafka messages)
    |        |
    |        +--> Kafka topic: NS_T_ACQUIRING_CLOSE_ORDER__NOTIFY  (CloseNotify)
    |        +--> Kafka topic: NS_T_ACQUIRING_ORDER_PAYMENT_NOTIFY (PaymentNotify)
    |        +--> Kafka topic: TP_S_1212_EC_EVENTLOG_2007          (VoidNotify)
    |        +--> Kafka topic: TP_S_1212_EC_EVENTLOG_2001          (PaymentNotify success event log)
    |
    +--> notificationQueueHandler (NQH) consumes above topics
    |        |
    |        +--> Kafka: ORDER_CLOSE_NOTIFY        (old topic)
    |        +--> Kafka: ORDER_CLOSE_NOTIFY_DWH     (DWH copy)
    |        +--> Kafka: ORDER_CLOSE_NOTIFY_DWH_NEW (new DWH topic, PGP-36262)
    |        +--> Kafka: PAYMENT_NOTIFY_DWH         (payment notify DWH, PGP-36261)
    |        +--> Kafka: HIGH_PRIORITY_SMS
    |        +--> Kafka: NS_T_WHATSAPP_HIGH_PRIORITY (PGP-56642)
    |        +--> Kafka: NS_T_PUSHNOTIFY_HIGH_PRIORITY
    |        +--> SUBSCRIPTION_ORDER_CLOSE_NOTIFY   (subs-specific topic)
    |        |
    |        +--> communicationGateway (CG)
    |                 |
    |                 +--> SMS (primary channel, secondary number for offline QR)
    |                 +--> Email
    |                 +--> Peon / S2S POST
    |                 +--> WhatsApp (NS_T_WHATSAPP_HIGH_PRIORITY)
    |                 +--> Push notifications (CA / P4B / CHAT_BE via UPS)
    |                 +--> DLF S2S service (type=DLF_S2S_SERVICE)
    |
    +--> mapping-service  (SMS/email template CRUD, global config read)
```

**Log file locations (on pods):**
- NQH: `/paytm/logs/notificationQueueHandler.log`
- CG: `/paytm/logs/communicationGateway.log`
- pgproxy-notification: `/paytm/logs/pgproxy-notification.log`

---

## API Endpoints

| Endpoint | Method | Class | Purpose |
|---|---|---|---|
| `POST /pgproxy-notification/test/kafkaFlow/{broker}/{topic}` | POST | `VoidNotify` | Inject VoidNotify event into Kafka directly (test env shortcut) |
| `POST /pgproxy-notification/test/kafkaFlow/{broker}/TOPIC_SETTLEMENT_NOTIFY` | POST | `SettlementNotify` | Inject settlement notify event |
| `POST /pgproxy-notification/test/kafkaFlow/{broker}/TP_S_1212_EC_EVENTLOG_2002` | POST | `SubsCloseNotifyWOPayment` | Inject subscription close notify without payment |
| `POST /pgproxy-notification/test/paymentNotifyFlow` | POST | `RealtimeMerchantNotify` | Direct payment notify test flow |
| `GET /mapping-service/notification/template/serviceType/SETTLEMENT/category/{cat}/...` | GET | `GetTemplateGlobalConfiguration` | Fetch global SMS/email config |
| `POST /mapping-service/notification/sms-template` | POST | `CreateEditSmsTemplate` | Create or edit per-MID SMS template |
| `GET /mapping-service/notification/sms-template?mid={mid}` | GET | `GetSmsTemplate` | Fetch per-MID SMS templates |
| `POST /mapping-service/notification/email-template` | POST | `CreateEditEmailTemplate` | Create or edit per-MID email template |
| `GET /mapping-service/notification/email-template?mid={mid}` | GET | `GetEmailTemplate` | Fetch per-MID email templates |

### VoidNotify request body shape
```json
{
  "request": {
    "head": {
      "clientId": "notification-adapter",
      "function": "oldpg.acquiring.order.voidNotify",
      "version": "1.1.4",
      "reqMsgId": "<timestamp-based>",
      "reqTime": "<ISO8601>"
    },
    "body": {
      "fromPg2": true,
      "acquirementId": "<acquirementId>",
      "voidId": "<voidId>",
      "voidSource": "MERCHANT",
      "voidReason": "edc-update-rec-void",
      "orderStatus": "CLOSED|SUCCESS",
      "merchantId": "<mid>",
      "merchantTransId": "<orderId>",
      "voidResult": {
        "resultStatus": "S",
        "resultCode": "SUCCESS",
        "resultCodeId": "00000000",
        "resultMsg": "SUCCESS"
      },
      "orderAmount": { "currency": "INR", "value": "11115" },
      "voidAmount":  { "currency": "INR", "value": "11115" },
      "extendInfo": "{\"topupAndPay\":\"false\",\"merchantGuid\":\"<mid>\",...}"
    }
  },
  "signature": "<sha256>"
}
```

### SettlementNotify request body shape
```json
{
  "requestId": "AWSPG...",
  "notifyMerchant": true,
  "merchantId": "<mid>",
  "settleAmount": "2000",
  "ifscCode": "UTIB0000198",
  "settleType": "onlineSettlement",
  "utr": "PB0024083077",
  "notificationStatus": "FAILED",
  "merchantBankName": "STATE BANK OF INDIA",
  "maskedAccountNumber": "1330********3383",
  "errorCode": "<FGW_ERROR_CODE>",
  "settlementDate": "20240419",
  "source": "STS",
  "settleStrategy": "REALTIME_SETTLEMENT",
  "channelId": "OCL_AXIS_NEFT",
  "merchantSolutionType": "OFFLINE",
  "channel": ["SMS"],
  "settleBy": "05:00 PM"
}
```

---

## Merchant Types Used

| MerchantType constant | Purpose |
|---|---|
| `PGOnly` | Standard PG-only merchant (CC/DC/UPI/NB) |
| `AddnPay` | Add & pay (PPI + card) |
| `PPBLYONLY` | PPBL NB only |
| `WalletOnly` | Wallet-only (PPI) |
| `Hybrid` / `HYBRID_MID` / `NATIVE_HYBRID` | Hybrid (wallet + card) |
| `UPI_NATIVE_SUBS` | UPI native subscription |
| `Notification_RTDD` | RTDD notification merchant (no ORDER_CLOSE_NOTIFY published) |
| `NOTIFICATION_ONLINE_MERCHANT` | Online merchant used for settlement notify template tests |
| `NOTIFICATION_ONLINE_MERCHANT_PUSH` | Online merchant with P4B push preference |
| `SMS_BIFURCATION_NOTIF` | PPSL SMS bifurcation merchant (offline/QR SMS secondary number) |
| `AXIS_BANK_SQR` | Static QR merchant with WA_PAY_NOTIFY preference enabled |
| `BFF_LAYERED_FPO` | Merchant returning CA+CHAT_BE from UPS |
| `CHAT_BE_NOTIFICATION_MID` | Merchant returning only CHAT_BE from UPS |
| `P4B_NOTIFICATION_MID` | Merchant returning P4B+CHAT_BE from UPS |
| `pushCloseNotify` | Merchant used for VoidNotify API tests |
| `Subscription_PGOnly` | Native subscription merchant |
| `DLF_PEON_MERCHANT` | DLF S2S peon merchant |
| `HIGH_PRIORITY_SMS` | Merchant enabling HIGH_PRIORITY_SMS Kafka topic |
| `PEON_ENABLED` | Merchant with peon/CG enabled for failure validation |
| `ADDNPAYPEON` | Add & pay merchant for peon tests |
| `NATIVE_PROMO_PEON` | Native promo peon merchant |
| `NATIVE_HYBRID_RETRY` | Retry-flow native merchant |
| `NATIVE_HDFO` | HDFC direct channel native merchant |
| `NATIVE_EMI` | EMI native merchant |
| `Result_Code_Enable` | Merchant with RESULT_CODE_ENABLED preference ON |
| `Result_Code_Disabled` | Merchant with RESULT_CODE_ENABLED preference OFF |

---

## Core Flows

### Flow 1: Payment Notify DWH — PAYMENT_NOTIFY_DWH topic push (PGP-36261)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `pushPaymentNotifyWithPaymodeCC/UPI/PPBL/AddNPay`

**Preconditions:**
- FF4J flag `PUSH_TRANSACTION_FAIL_NOTIFY_DWH` must be ON
- Merchant: `PGOnly` (or `AddnPay` for add-n-pay variant)

**Steps:**
1. Create order via `OrderFactory.PGOnly` with `CHANNEL_ID=WEB`, `TXN_AMOUNT` (99.98/99.99/60.10), `SUBS_PAYMENT_MODE` set
2. For PPBL/AddNPay: get user from `userManager.getForWrite(Label.BASIC)` and set SSO_TOKEN
3. For AddnPay: `WalletHelpers.setZeroBalance(user)` before order creation
4. Complete UI payment via `CashierPage.payBy(PayMode.*)`
5. Assert on ResponsePage: `TXN_FAILURE`, respCode `227`, paymode matches
6. SSH grep NQH logs: `grep -E '{orderId}.*PAYMENT_NOTIFY_DWH' /paytm/logs/notificationQueueHandler.log`

**Expected log assertions (NQH):**
- `"in kafka PAYMENT_NOTIFY_DWH"`
- `"Successfully pushed payment DWH payload"`

**Expected log assertions (NQH — old ORDER_CLOSE_NOTIFY_DWH topic):**
- `"Pushing ORDER_CLOSE_NOTIFY_DWH payload in KAFKA topic ORDER_CLOSE_NOTIFY_DWH"`

**Test type:** E2E UI + log grep / **Priority:** P1 / **Jira:** PGP-36261

---

### Flow 2: Close Notify DWH — ORDER_CLOSE_NOTIFY_DWH_NEW topic push (PGP-36262)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `pushCloseNotifyWithPaymodeCC/UPI/PPBL/AddnPay` → calls `pushOrderCloseNotify()`

**Preconditions:**
- FF4J flag `PUSH_ORDER_CLOSE_NOTIFY_DWH_NEW` must be ON
- For AddnPay: `WalletHelpers.modifyBalance(user, 2.00)` (wallet partially funds the order)

**Steps:**
1. For AddnPay variant: merchant=`AddnPay`, user=write, `modifyBalance(2.00)`, `TXN_AMOUNT=101.98`, `SUBS_PAYMENT_MODE=PPI`
2. For others: merchant=`PGOnly`, user=read, `SUBS_PAYMENT_MODE=CC/UPI/PPBL`
3. Complete payment (fails with TXN_FAILURE / respCode 227)
4. Assert NQH new topic log: `awk '/{orderId}/  && /ORDER_CLOSE_NOTIFY_DWH_NEW/' /paytm/logs/notificationQueueHandler.log`
5. Assert NQH old topic count: `awk '/{orderId}/  && /ORDER_CLOSE_NOTIFY_DWH/' | grep -c 'Pushing ORDER_CLOSE_NOTIFY_DWH payload'` == `"2"`

**Expected log assertions (NQH — new topic):**
- `"Successfully pushed order close DWH payload"`
- `"in kafka topic ORDER_CLOSE_NOTIFY_DWH_NEW"`

**Expected log assertions (NQH — old topic, 2 occurrences expected):**
- `"Pushing ORDER_CLOSE_NOTIFY_DWH payload in KAFKA topic ORDER_CLOSE_NOTIFY_DWH"` (count=2)

**Test type:** E2E UI + log grep / **Priority:** P1 / **Jira:** PGP-36262

---

### Flow 3: RTDD Dependency — ORDER_CLOSE_NOTIFY suppressed, SMS/email/peon sent (PGP-37474)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `validateTopicForRTDD_CC/UPI/PPBL/AddNPay` → calls `validateTopicForRTDDdependency()`

**Preconditions:**
- Merchant: `Notification_RTDD` (RTDD-enabled MID)
- RTDD flag must suppress ORDER_CLOSE_NOTIFY topic push

**Steps:**
1. Same payment flow as Flow 1/2 but using `Notification_RTDD` merchant
2. After TXN_FAILURE, grep NQH for ORDER_CLOSE_NOTIFY count (expect 0) and ORDER_CLOSE_NOTIFY_DWH count (expect 1)
3. Grep CG logs for peon, SMS, and email confirmation

**Expected log assertions (NQH):**
- `ORDER_CLOSE_NOTIFY` count == `"0"` (topic suppressed by RTDD)
- `ORDER_CLOSE_NOTIFY_DWH` count == `"1"` (DWH copy still sent)

**Expected log assertions (CG):**
- `"Peon Sent successfully to MID: {mid} for OrderId:{orderId}"`
- `"Inside HIGH_PRIORITY_SMS message queue"`
- `"emailTo : [abc@gmail.com] , subject : Payment against {orderId} has failed"`

**Test type:** E2E UI + log grep / **Priority:** P0 / **Jira:** PGP-37474

---

### Flow 4: Acquiring Close Notify — pgproxy-notification (PGP-43236)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `acquiringCloseNotifyNotifyWithCC/DC/NB/UPI/AddnPay/Hybrid/PPI`

**Preconditions:**
- CC/DC: merchant=`PGOnly`, user write
- NB: merchant=`PPBLYONLY`, `WalletHelpers.setZeroBalance(user)`, `paymentMode=NB`
- UPI: merchant=`UPI_NATIVE_SUBS`
- AddnPay: merchant=`AddnPay`, `setZeroBalance + modifyBalance(12.00)`, `TXN_AMOUNT=111.98`, `paymentMode=PPI`
- Hybrid: merchant=`HYBRID_MID`, `setZeroBalance + modifyBalance(10.0)`, `TXN_AMOUNT=109.99`, PPI checkbox checked
- PPI: merchant=`WalletOnly`, `modifyBalance(txnAmt)`, then reduce balance before payment

**Steps:**
1. Complete payment, assert TXN_FAILURE
2. For CC/DC/UPI/NB: `LogsValidationHelper.verifyLogsOnPod(pgproxy_notification, orderId)`
3. For AddnPay/Hybrid/PPI: `grep "{orderId}" /paytm/logs/pgproxy-notification.log | grep "Type=CloseNotify} - Response :"`

**Expected log assertions (pgproxy-notification):**
- `"NS_T_ACQUIRING_CLOSE_ORDER__NOTIFY"` (CC/DC/UPI/NB/PPI)
- `"\"function\":\"oldPG.acquiring.order.closeNotify\""` (AddnPay/Hybrid/PPI)
- `"\"resultCodeId\":\"00000000\""`
- `"\"resultCode\":\"SUCCESS\""`

**Test type:** E2E UI + log grep / **Priority:** P0 / **Jira:** PGP-43236

---

### Flow 5: Payment Notify — pgproxy-notification (PGP-43104)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `verifyPaymentNotifyWithCC/DC/NB/UPI/AddnPay/Hybrid/Wallet`

**Preconditions:**
- CC/DC/NB/UPI: merchant=`PGOnly` (NB uses `PPBLYONLY`), amount=10
- AddnPay: `OrderFactory.AddnPay` with `user.ssoToken()`, `modifyBalance(txnAmt - 1.00)`
- Hybrid: merchant=`Hybrid`, amount=5, `modifyBalance(2.00)`
- Wallet: `OrderFactory.WalletOnly`, amount=5, `modifyBalance(5.00)`

**Steps:**
1. Complete successful payment (TXN_SUCCESS)
2. For CC/DC/NB/UPI: `verifyLogsOnPod(pgproxy_notification, orderId)`
3. For AddnPay/Hybrid/Wallet: `grep "{orderId}" /paytm/logs/pgproxy-notification.log | grep "Type=PaymentNotify} - Response :"`

**Expected log assertions (pgproxy-notification):**
- `"TP_S_1212_EC_EVENTLOG_2001"` (CC only; confirms event log published)
- `"\"function\":\"oldPG.acquiring.order.paymentNotify\""` (AddnPay/Wallet/Hybrid)
- `"\"function\\\":\\\"alipayplus.acquiring.order.paymentNotify\\\""` (Hybrid — double-escaped)
- `"\"resultCodeId\":\"00000000\""`
- `"\"resultCode\":\"SUCCESS\""`

**Test type:** E2E UI + log grep / **Priority:** P0 / **Jira:** PGP-43104

---

### Flow 6: Acquiring Order Close Notify — Full validation with TxnStatus (PGP-48380)

**Test class:** `scripts.notification.AcquiringOrderCloseNotify`
**Tests:** `acquiringOrderCloseNotify_CC/DC/UPI/NB/PPBL_NB`

**Preconditions:**
- CC/DC/NB: merchant=`NATIVE_HYBRID`; UPI: merchant=`PGOnly`
- PPBL_NB: user=`Label.PPBL`, `OrderFactory.Hybrid(PPBLYONLY, ...)`
- All transactions expected to FAIL

**Steps:**
1. Create checkout order, pay, assert full `ResponsePage` validation including currency, MID, orderId, gateway
2. Poll `TxnStatus.executeUntilNotPending()` and validate full TxnStatus response
3. Assert pgproxy-notification logs via `verifyLogsOnPod`

**ResponsePage assertions (CC/DC example):**
- `validateCurrency("INR")`
- `validateMid(orderDTO.getMID())`
- `validateOrderId(orderDTO.getORDER_ID())`
- `validatePaymentMode("CC"/"DC"/"UPI"/"NB")`
- `validateStatus("TXN_FAILURE")`
- `validateTxnAmount(orderDTO.getTXN_AMOUNT())`
- `validateTxnId(NON_EMPTY)`
- `validateGatewayName("HDFC"/"PPBLC"/"ICICI")`
- `validateBankName("ICICI"/"PPBL")` (NB/PPBL_NB only)

**TxnStatus assertions (CC/DC example):**
- `validateStatus("TXN_FAILURE")`
- `validateTxnType("SALE")`
- `validateGatewayName("HDFC"/"PPBLC"/"ICICI"/"PPBL")`
- `validatePaymentMode("CC"/"DC"/"UPI"/"NB")`
- `validateTxnDate(new Date())`

**pgproxy-notification log assertions:**
- `"NS_T_ACQUIRING_CLOSE_ORDER__NOTIFY"` (CC/DC/UPI/NB)
- `"oldPG.acquiring.order.closeNotify"` (PPBL_NB)
- `"\"resultCodeId\":\"00000000\""`
- `"\"resultCode\":\"SUCCESS\""`

**Test type:** E2E UI + API poll + log grep / **Priority:** P0 / **Jira:** PGP-48380

---

### Flow 7: PPSL SMS Bifurcation — Merchant SMS to secondary/PPSL number (PGP-43686)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `successfulPGOnlyCCEventsPPSL/DC/NB/UPI/Wallet/Postpaid/EMI`

**Preconditions:**
- FF4J flag `notification.isPPSLUserEnabled` must be ON
- Merchant: `SMS_BIFURCATION_NOTIF`
- User: `Label.ZEROWALLET` (read for card tests; write for wallet/postpaid)
- Wallet tests: `Label.ZEROWALLET` write + `modifyBalance(txnAmt)`
- Postpaid tests: `Label.PG2POSTPAIDUSER` write + `PostpaidHelpers.updateBalance("25")`
- Amount: 25 (card/UPI/Wallet/Postpaid/EMI uses 6000 for EMI)
- EMI: uses `PaymentDTO.VISA_HDFC_EMI_CREDIT_CARD_NUMBER`, card number `4718650100010336` for CC/DC
- NB: ICICI bank selected via `PaymentDTO().setBankName("ICICI")`

**Steps:**
1. Create PGOnly or WalletOnly order, complete payment (TXN_SUCCESS)
2. For CC/DC/UPI/NB/EMI: extract PGPID from NQH logs via `nqh_logs.substring(nqh_logs.indexOf("PGPID="), nqh_logs.indexOf("} -"))`
3. Grep NQH for: `BUSINESS_FLOW_NAME=ACQUIRING_PAYMENT_NOTIFY, KAFKA_TOPIC_NAME=NS_T_ACQUIRING_ORDER_PAYMENT_NOTIFY`
4. Verify CG logs using PGPID (CC/DC/UPI/NB/EMI) or txnId (Wallet/Postpaid)

**Expected CG log assertions:**
- `"user=PPSL"` — confirms secondary/PPSL channel used
- `"template_id=[1507160569625369118]"` (CC/DC/UPI/NB/EMI)
- `"text=[Rs. 25 received for Mandeep by 89XXXX7421"` — masked number
- `"It will settle to your bank by 7 am tomorrow. Visit b.paytm.me for details. :Paytm]"`

**For Wallet/Postpaid (primary SMS URL validated):**
- `"Json Request null, Url https://automation-pg-ext.paytm.in/mockbank/smsMockPrimaryChannel?ref_id={orderId}&pass=A%40ps%21197&auth=3ponline&from=iPaytm"`
- `"text=Rs.+25+received+for+Mandeep+by"`
- `"You+just+made+a+successful+payment+of+Rs.+25.00+at+Mandeep%0A+For+future+reference%2C+your+Order+Id+is+{orderId}"`

**Additional NQH assertions (Wallet/Postpaid):**
- `"merchantSolutionType='ONLINE'"`
- `"{OID={orderId}, PGPID=N/A, TID={txnId}, Type=ProcessTxnNotification} - Received Payload to get NotificationTemplateInfos, received notificationTemplateConfig : NotificationTemplateConfig{notificationType='SMS', serviceType='PAYMENT', recipient='MERCHANT', category='ONLINE_OS', status='SUCCESS', paymode='ALL, bankCode='ALL', instErrorCode='DEFAULT', mid='{mid}'}"`
- `"businessType=ONLINE_BUSINESS"`

**Test type:** E2E UI + log grep / **Priority:** P1 / **Jira:** PGP-43686

---

### Flow 8: Offline Merchant QR SMS — Secondary number routing (PGP-49256)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `validateREQUEST_TYPEasQR_MERCHANTinNQH_DynamicQRTC01-05`

**Request types covered:** `QR_MERCHANT`, `SELF_DECLARED_MERCHANT`, `UPI_QR_CODE`, `DYNAMIC_QR`, `OFFLINE_DEALS`

**Preconditions:**
- Merchant: `SMS_BIFURCATION_NOTIF`
- User: write `Label.BASIC`

**Steps:**
1. Call `PaymentService(SMS_BIFURCATION_NOTIF, amount, orderId).execute()` to create QR
2. Validate response: `resultStatus=SUCCESS`, `resultCode=QR_0001`, `qrCodeId` not null
3. Call `FetchQRPaymentDetails` with qrCodeId, mid, SSO token; assert `resultMsg=Success`
4. Build `ExtendInfo` with `additionalInfo` template (includes payeeType, mode, qrCodeId, orderId, mid)
5. Call `ProcessTxnV1` with requestType set to test variant, `CHANNEL_ID=APP`, `paymentMode=UPI`, `authMode=USRPWD`
6. Assert `ptcResponse.resultStatus=S`, `resultCode=0000`, `resultMsg=Success`
7. Verify NQH logs via `verifyLogsOnPod(notification_Queue_handler, orderId, "", "")`

**additionalInfo template fields (key ones):**
- `payeeType:MERCHANT`, `service:P2M`, `mode:QR_CODE`, `REQUEST_TYPE:{requestType}`, `TXN_AMOUNT:10`, `INDUSTRY_TYPE_ID:Retail`

**Expected NQH log assertions:**
- `"Offline Merchant Sms is being forwarded on secondary merchantNo to Payload Service for  phoneNo : "` (confirms secondary number routing for QR/offline flow)

**Test type:** API + log grep / **Priority:** P1 / **Jira:** PGP-49256

---

### Flow 9: Push Notifications — UPS Preference Routing CA/P4B/CHAT_BE (PGP-54909)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `pushNotifications_CA_P4B_001-005`, `pushNotificationsIdentifier_CA_P4B_001-005`

**UPS preference keys queried:**
```
["ocl.notification.merchant.app_preference",
 "ocl.notification.merchant.push",
 "ocl.notification.merchant.reminder_widget_preference"]
```

| Test | Merchant | UPS returns | Expected push type |
|---|---|---|---|
| 001/Identifier_001 | `BFF_LAYERED_FPO` | CA + CHAT_BE | `[CA, CHAT_BE]` |
| 002/Identifier_002 | `NOTIFICATION_ONLINE_MERCHANT_PUSH` | P4B + CA | `[P4B, CA]` |
| 003/Identifier_003 | `CHAT_BE_NOTIFICATION_MID` | CHAT_BE only | `[CHAT_BE]` |
| 004/Identifier_004 | `P4B_NOTIFICATION_MID` | P4B + CHAT_BE | `P4B, CHAT_BE` |
| 005/Identifier_005 | `NOTIFICATION_ONLINE_MERCHANT` | P4B + CA | `[P4B, CA]` |

**Steps:**
1. InitTxn with merchant, `requestType=NATIVE`, `txnValue=20.00`
2. `OrderFactory.Native` with CC (or NB for identifier tests)
3. `createNativeOrder`, assert `TXN_SUCCESS`
4. Extract PGPID from NQH logs on topic: `BUSINESS_FLOW_NAME=ACQUIRING_PAYMENT_NOTIFY, KAFKA_TOPIC_NAME=NS_T_ACQUIRING_ORDER_PAYMENT_NOTIFY`
5. Verify UPS preference request log: `"UPS Entity preference request"` contains the 3-key array
6. Verify push type assignment: `"appPushNotificationsType after chat back end"` contains expected push type

**Additional assertions (Identifier tests):**
- For CA push: CG log (`merchant_push_paytm_app` template) must contain `"notificationReceiverType":"CUSTOMERID"`, and custId != merchantId
- For P4B push: CG log (`test_template_for_business_app`) must contain `"notificationReceiverType":"MERCHANTID"`, and custId == merchantId
- For CHAT_BE: CG log contains `"templateName":"Merchant-Transactions-Chat"` and response `"message":"chat job created successfully"`

**Test type:** E2E Native + log grep / **Priority:** P1 / **Jira:** PGP-54909

---

### Flow 10: WhatsApp Notification (PGP-56642)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `successTxn_WhatsappNotify_01`, `successTxn_WhatsappNotify_02`

**Preconditions:**
- Static preference `WA_PAY_NOTIFY` must be enabled on merchant
- Merchant: `AXIS_BANK_SQR`

**Steps:**
1. `OrderFactory.PGOnly(AXIS_BANK_SQR, theme)`, pay via CC
2. `TxnStatus.executeUntilNotPending()`, validate `TXN_SUCCESS`
3. Extract PGPID from NQH on `ACQUIRING_PAYMENT_NOTIFY` topic
4. Verify CG logs via PGPID

**Expected NQH log assertions:**
- `"KAFKA_TOPIC_NAME=NS_T_ACQUIRING_ORDER_PAYMENT_NOTIFY"` (confirms topic)

**Expected CG log assertions:**
- `"KAFKA_TOPIC_NAME=NS_T_WHATSAPP_HIGH_PRIORITY"` (WhatsApp pushed)
- `"templateName\":\"wa_offline_payments_paynotify\""` (correct template)
- Test 02 additionally: `"Whatsapp Notification sent successfully with jobId"` and `"\"message\":\"whatsapp job created successfully\""`

**Test type:** E2E UI + log grep / **Priority:** P1 / **Jira:** PGP-56642

---

### Flow 11: Voice and Display Notification Preference from UPS (PGP-56697)

**Test class:** `scripts.notification.NotificationTest`
**Tests:** `pushNotifications_56997_001-005`

**Preconditions:**
- Merchant: `NOTIFICATION_ONLINE_MERCHANT_PUSH`

**Extended UPS preference keys queried (56697 variant):**
```
["ocl.notification.merchant.app_preference",
 "ocl.notification.merchant.push",
 "ocl.notification.merchant.reminder_widget_preference",
 "ocl.notification.merchant.voice_notification_enabled",
 "ocl.notification.merchant.display_notification_flag"]
```

**Steps:**
1-4 same as Flow 9

**Additional CG log assertions:**
- Test 003: `"\"voiceNotifPref\":\"true\""` (voice notification enabled)
- Test 004: `"\"fullScreenNotifPref\":\"false\""` (display/full-screen flag off)
- Test 005: DB query on `MOCK_KAFKA_DB`: `select data from kafka_consumer_data where topic='NS_T_PUSHNOTIFY_HIGH_PRIORITY'` — validates push data exists in mock Kafka store

**Test type:** E2E Native + log grep + DB / **Priority:** P1 / **Jira:** PGP-56697

---

### Flow 12: Subscription Close Notify Without Payment (PGP-53761)

**Test class:** `scripts.notification.AcquiringOrderCloseNotify`
**Tests:** `errorCodeValueAsORDER_CLOSEWhenPaymentViewISNotPresent`, `errorCodePushToTopicSUBSCRIPTION_ORDER_CLOSE_NOTIFY`

**Preconditions:**
- Merchant: `Subscription_PGOnly`
- Hard-coded orderId: `PARCEL541264` (static test order in the subscription system)

**Steps:**
1. Call `SubsCloseNotifyWOPayment.setMID(mid).execute()` — injects a close-notify without a payment view
2. Grep NQH for `subscriptionConsumer` log entry to extract PGPID
3. Verify downstream logs using PGPID

**SubsCloseNotifyWOPayment request (key fields):**
```json
{
  "acquirementId": "20240430010860000992091885281656766",
  "merchantTransId": "PARCEL541264",
  "merchantId": "<mid>",
  "productCode": "51051000100000000004",
  "closeReason": "User drop",
  "closeSource": "MERCHANT_CLOSE",
  "closeResult": { "resultStatus": "S", "resultCodeId": "00000000", "resultCode": "SUCCESS" }
}
```

**Expected NQH log assertions:**
- `"errorCode=ORDER_CLOSE"` in `SubscriptionCloseOrderInfo`
- `"requestType=NATIVE_SUBSCRIPTION"`
- `"subscriptionConsumer data topic : SUBSCRIPTION_ORDER_CLOSE_NOTIFY"` (confirms topic push)

**Test type:** API (direct inject) + log grep / **Priority:** P1 / **Jira:** PGP-53761

---

### Flow 13: Void Notify API (VoidNotifyApi)

**Test class:** `scripts.notificationLatestApi.VoidNotifyApi`
**Tests:** `Test_001_VoidNotify_orderClosed`, `Test_002_VoidNotify_orderSuccess`

**Preconditions:**
- Merchant: `pushCloseNotify`
- Endpoint: `POST /pgproxy-notification/test/kafkaFlow/{broker}/TP_S_1212_EC_EVENTLOG_2007`

**Steps:**
1. Generate fresh orderId via `CommonHelpers.generateOrderId()`
2. Call `VoidNotify` with appropriate `voidId`, `acquirementId`, `orderStatus` (CLOSED or SUCCESS)
3. Verify pgproxy-notification pod logs for orderId

**Expected log assertions:**
- `"\"function\":\"oldpg.acquiring.order.voidNotify\""`
- `"\"orderStatus\":\"CLOSED\""` or `"\"orderStatus\":\"SUCCESS\""`
- `"BUSINESS_FLOW_NAME=ACQUIRING_VOID"`
- `"KAFKA_TOPIC_NAME=TP_S_1212_EC_EVENTLOG_2007"`

**Test type:** API + log grep / **Priority:** P1

---

## Settlement Failure SMS Templates (PGP-47519)

**Test class:** `scripts.notification.NotificationTemplate`
**Pattern:** Each error code has 3 test methods: `*_NQHTemplate` (templateBody), `*_NQHDLTTemplateID` (DLT ID), `*_CGData` (actual rendered SMS)
**Merchant:** `NOTIFICATION_ONLINE_MERCHANT`
**Trigger:** `SettlementNotify.setMID(mid).setNotificationStatus("FAILED").setChannel(["SMS"]).setErrorCode(errorCode).execute()`

### Settlement error code → DLT template ID mapping

| Error Code | DLT Template ID | Template Body Snippet |
|---|---|---|
| `FGW_AMOUNT_LIMIT_EXCEEDED` | `1107900000325300002` | "payment limit set by your ${BANK_NAME} has exceeded" |
| `FGW_ACCOUNT_LIMIT_EXCEEDED` | `1107900000325300002` | "payment limit set by your ${BANK_NAME} has exceeded" |
| `FGW_AMOUNT_LIMIT_NO_PAN` | `1107900000325300003` | "please update your PAN with your Bank or change bank account" |
| `FGW_PPBL_BC_ACCOUNT_REJECTION` | `1107900000325300004` | "this account is closed by your ${BANK_NAME}" |
| `FGW_ACCOUNT_CLOSED` | `1107900000325300005` | "this account is closed by your ${BANK_NAME}" |
| `FGW_PPBL_ACCOUNT_CLOSED` | `1107900000325300005` | "this account is closed by your ${BANK_NAME}" |
| `WALLET_NOT_ACTIVATED` | `1107900000325300006` | "${BANK_NAME} is inactive … activate your paytm wallet" |
| `FGW_INVALID_ACCOUNT_OR_IFSC` | `1107900000325300007` | "Account No./IFSC details are incorrect" |
| `FGW_ACCOUNT_FROZEN` | `1107900000325300008` | "this account is frozen by your ${BANK_NAME}" |
| `FGW_PPBL_ACCOUNT_FROZEN` | `1107900000325300008` | "this account is frozen by your ${BANK_NAME}" |
| `FGW_WALLET_FROZEN` | `1107900000325300009` | "${BANK_NAME} - A/C is deactivated … call Paytm at 0120-4456456" |
| `FGW_ACCOUNT_DORMANT` | `1107900000325300010` | "${BANK_NAME} account is inactive" |
| `FGW_PPBL_ACCOUNT_DORMANT` | `1107900000325300010` | "${BANK_NAME} account is inactive" |
| `FGW_PPBL_AMOUNT_LIMIT_NO_PAN` | `1107169227489372045` | "limit set by your ${BANK_NAME} has exceeded … update your PAN" |
| `MONTHLY_AMOUNT_BALANCE_LIMIT_EXCEEDED` | `1107900000325300012` | "you have exceeded limit of your ${BANK_NAME}" |
| `FGW_AMOUNT_WALLET_LIMIT_EXCEEDED` | `1107900000325300012` | "you have exceeded limit of your ${BANK_NAME}" |
| `FGW_PPBL_AMOUNT_LIMIT_EXCEEDED` | `1107900000325300013` | "Please call Paytm at 0120-4456456 to upgrade" |
| `FGW_PPBL_CREDIT_COUNT_LIMIT_EXCEEDED` | `1107900000325300013` | "Please call Paytm at 0120-4456456 to upgrade" |
| `FGW_ACCOUNT_BLOCKED` | `1107900000325300014` | "this account is blocked by your ${BANK_NAME}" |
| `FGW_MERCHANT_IS_NRE_ACCOUNT` | `1107900000325300015` | "Indian currency is not accepted in your ${BANK_NAME} account" |
| `FGW_PAYOUT_REJECTED` | `1107900000325300016` | "technical issue with your ${BANK_NAME} … retrying … 24 hours" |
| `FGW_REMITTER_BANK_FAIL_REASON` | `1107900000325300016` | "technical issue with your ${BANK_NAME} … retrying … 24 hours" |

**NQH log assertion pattern:**
```
instErrorCode='{ERROR_CODE}
templateBody='Dear Merchant, settlement of Rs ${TXN_AMOUNT} in your A/C ${ACCOUNT_NO} failed as <reason>...
dltTemplateId='{DLT_ID}
```

**CG log assertion pattern (rendered with actual data from test account):**
```
"msg":"Dear Merchant, settlement of Rs 20.00 in your A/C 1330********3383 failed as <reason>. STATE BANK OF INDIA..."
```

**Test type:** API inject + log grep / **Priority:** P2 / **Jira:** PGP-47519

---

## Template Management Flows (PGP-35260)

### Flow 14: SMS Template CRUD

**Test class:** `scripts.notificationTemplate.TestSmsTemplate`
**Merchant:** `AddnPay` MID

**Steps (happy path — test dependency chain):**
1. `createSmsTemplate()`: `CreateEditSmsTemplate(mid).editRequest("", "", "Y")` → assert `resultInfo.resultStatus == "S"`, capture `response.id` and `response.templateId`
2. `getSmsTemplate()` (depends on create): `GetSmsTemplate(mid)` → assert count of `response.smsTemplateDetails` matches DB count: `SELECT * from PGPDB.NOTIFICATION_TEMPLATE_CONFIG WHERE MID='{mid}' AND ENABLED='Y'`
3. `editSmsTemplate()` (depends on get): `CreateEditSmsTemplate(mid).editRequest(id, templateId, "N")` → assert `response.id == id`, `response.templateId == templateId`, `resultStatus == "S"`

**Negative tests:**
- `createSmsTemplateWithoutMid()`: empty MID → `resultStatus=F`, `resultCode=00003`, `messaage=One or more mandatory parameters is/are missing`, `response=null`
- `getSmsTemplateForInvalidMid()`: MID=`"invalid"` → `resultStatus=F`, `resultCode=00001`, `messaage=Entry is not available `, `response=null`

**Test type:** API / **Priority:** P1 / **Suite:** Notification template

---

### Flow 15: Email Template CRUD

**Test class:** `scripts.notificationTemplate.TestEmailTemplate`
**Merchant:** `AddnPay` MID
**Pattern:** Same as Flow 14 but using `CreateEditEmailTemplate` / `GetEmailTemplate`

**DB table:** `PGPDB.EMAIL_TEMPLATE_CONFIG` (WHERE `ENABLED='Y'`)

**Negative tests:**
- `createEmailTemplateWithoutMid()`: `resultCode=00003`, `messaage=One or more mandatory parameters is/are missing`
- `getEmailTemplateForInvalidMid()`: `resultCode=00001`, `messaage=Entry is not available `

**Test type:** API / **Priority:** P1

---

### Flow 16: Global Notification Config Fetch

**Test class:** `scripts.notificationTemplate.TestGetNotificationGlobalConfig`

**Steps:**
1. `GetTemplateGlobalConfiguration().execute()` → extract `response.emailConfig` and `response.smsConfig` maps
2. Query DB: `SELECT * FROM PGPDB.global_configuration WHERE key='EMAIL_CONFIG'` and `key='SMS_CONFIG'`
3. Deserialize DB JSON and compare each field

**Email config fields compared:** `recipient`, `serviceType`, `category`, `status`, `bankCode`, `errorCode`, `paymode`, `enabled`

**SMS config fields compared:** `recipient`, `serviceType`, `category`, `txnStatus`, `notificationType`, `bankCode`, `instErrorCode`, `paymode`, `enabled`

**Test type:** API + DB / **Priority:** P1

---

## Peon / S2S Flows

### Flow 17: Checkout UI Peon (PeonTxn)

**Test class:** `scripts.PeonTxn`
**Merchant:** `NATIVE_HYBRID` (most tests), `ADDNPAYPEON`, `HIGH_PRIORITY_SMS`, `PEON_ENABLED`, `Result_Code_Enable/Disabled`

**Peon payload field assertions (full key set for PGOnly CC success):**
```
Keys: CURRENCY, GATEWAYNAME, RESPMSG, BANKNAME, PAYMENTMODE, CUSTID, MID,
      MERC_UNQ_REF, RESPCODE, TXNID, TXNAMOUNT, ORDERID, STATUS,
      BANKTXNID, TXNDATETIME, TXNDATE, CHECKSUMHASH
```

| Test | Merchant | Paymode | Expected peon.status | respCode |
|---|---|---|---|---|
| `PGP_397_PeonPGonlyPass` | NATIVE_HYBRID | CC | TXN_SUCCESS | 01 |
| `PGP_398_PeonPGonlyFail` | NATIVE_HYBRID | CC (amt=99.95) | TXN_FAILURE | 227 |
| `PGP_399_PeonWalletOnlyPass` | NATIVE_HYBRID | WALLET | TXN_SUCCESS | 01 |
| `PGP_400_PeonWalletOnlyFail` | NATIVE_HYBRID | WALLET | TXN_FAILURE | 235 |
| `PGP_401_PeonHybridPass` | NATIVE_HYBRID | HYBRID | TXN_SUCCESS | 01 |
| `PGP_402_PeonHybridFail` | NATIVE_HYBRID | HYBRID (amt=100.99) | TXN_FAILURE | 227 |
| `PGP_403_PeonAddNPayPass` | ADDNPAYPEON | PPI | TXN_SUCCESS | 01 |
| `PGP_404_PeonAddMoneyPass` | NATIVE_HYBRID | NB (PPBL) | TXN_SUCCESS | 01 |
| `PGP_405_PeonAddNPayFail` | ADDNPAYPEON | PPI (fail) | TXN_FAILURE | 227 |
| `PGP_406_PeonAddMoneyFail` | NATIVE_HYBRID | NB (fail) | TXN_FAILURE | 810 |
| `isPeonSuccessfulAfterTransaction` | HIGH_PRIORITY_SMS | CC | TXN_SUCCESS | 01 |
| `validateRiskRejectMessage` | PEON_ENABLED | CC (amt=1.4, 5x retry) | TXN_FAILURE | 810 |
| `validatePeonForFailedTransaction` | PEON_ENABLED | CC (amt=99.98) | TXN_FAILURE | 227 |
| `validatePeonForLimitBreach` | PEON_ENABLED | CC (amt=200001) | TXN_FAILURE | 810 |

**Hybrid peon extra key:** `CHILDTXNLIST` (non-empty), `PAYMENTMODE=HYBRID`
**Wallet peon:** `GATEWAYNAME=WALLET`, `BANKNAME=WALLET`, `PAYMENTMODE=PPI`
**AddMoney peon:** `GATEWAYNAME=PPBL`, `PAYMENTMODE=NB`, `BANKNAME=""`
**Risk reject / limit breach respCode:** `810` (system error), peon.respMsg=`"Payment failed due to a technical error. Please try after some time."`

**RESULT_CODE in peon (PGP-37891):**
- `Result_Code_Enable`: peon keys include `RESULTCODE`; `peon.resultCode() = "FGW_USER_CANCELLED_OR_INCORRECT_OTP"`, `respCode=750`
- `Result_Code_Disabled`: `RESULTCODE` key present but empty string
- No config (`NATIVE_HYBRID`): `CHECKSUMHASH` present instead; no RESULTCODE key

**HIGH_PRIORITY_SMS + CG assertions:**
- NQH log: `"Successfully produced SmsInfo in Kafka topic HIGH_PRIORITY_SMS for PhoneNo :"`
- CG log: `"Peon Sent successfully to"` (via `Type=PeonSentSerivce`)

**Test type:** E2E UI + peon capture / **Priority:** P0

---

### Flow 18: Native Peon (NativePeon)

**Test class:** `scripts.Native.NativePeon`
**Merchant:** `NATIVE_HYBRID`, `NATIVE_PROMO_PEON`, `NATIVE_HYBRID_RETRY`, `NATIVE_HDFO`, `NATIVE_EMI`, `DLF_PEON_MERCHANT`, `MUTUAL_FUND`, `NATIVE_ADDNPAY`

**Key scenarios:**

| Test | Scenario | payMode | Extra peon key |
|---|---|---|---|
| TC_PT_001 | Native CC success | CC | CHECKSUMHASH |
| TC_PT_002 | Native Promo CC | CC | PROMO_CAMP_ID, PROMO_RESPCODE, PROMO_STATUS |
| TC_PT_003 | Native CC + index token | CC | CHECKSUMHASH |
| TC_PT_016 | Hybrid native CC | HYBRID | CHILDTXNLIST, CHECKSUMHASH |
| verifyRetryCase_whenRetryIsDoneUsingCC | Retry CC→CC | CC | CHECKSUMHASH |
| verifyRetryCase_InitiateCC_RetryUsingDirectChannel | HDFO direct + OTP | CC | (no CHECKSUMHASH for HDFO) |
| hybridTxnUsingEMI | Hybrid EMI | HYBRID | CHILDTXNLIST, CHECKSUMHASH |
| hybridTxnUsingSavedCard | Hybrid saved card | HYBRID | CHILDTXNLIST, CHECKSUMHASH |
| retryTxnUsingEMI | Retry → EMI | EMI | CHECKSUMHASH |
| retryTxnUsingSavedCard | Retry → saved card | CC | CHECKSUMHASH |

**Promo peon extra assertions:**
- `peon.promoCampId()` == promo code constant
- `peon.promoRespCode()` == `"700"`
- `peon.promoStatus()` == `"PROMO_SUCCESS"`

**DLF S2S peon (PGP-50859):**
- CG log: `"peonServiceName":"dLFS2SPostService"`, `"type":"DLF_S2S_SERVICE"`
- CG log (S2SSyncPaymentPostService): `"PaymentS2SBody in JSON format"`, `"STATUS":"TXN_SUCCESS"`, `"GATEWAYNAME":"HDFC"/"ICICI"`, `"PAYMENTMODE":"CC"/"DC"/"NB"`, `"CURRENCY":"INR"`, `"BANKNAME":"HDFC Bank"/"ICICI"`

**UDF params in peon (PGP-43016):**
- `NATIVE_ADDNPAY` with `extendInfo.setUdf1("test1")`, `udf2("test2")`, `udf3("test3")`
- CG log: `"BUSINESS_FLOW_NAME=PeonSentServiceImp"`, `"udf_1=[test1]"`, `"udf_2=[test2]"`, `"udf_3=[test3]"`
- `MUTUAL_FUND` with `REQUEST_TYPE=NATIVE_MF`: peon keys include `udf_1`, `udf_2`, `udf_3`; values `"test1"/"test2"/"test3"`

**Test type:** E2E Native UI + peon capture / **Priority:** P0-P1

---

## Feature Flags (FF4J)

| Flag | Behaviour when ON | Referenced in |
|---|---|---|
| `PUSH_TRANSACTION_FAIL_NOTIFY_DWH` | Pushes PAYMENT_NOTIFY_DWH and ORDER_CLOSE_NOTIFY_DWH to Kafka | Flow 1 (PGP-36261) |
| `PUSH_ORDER_CLOSE_NOTIFY_DWH_NEW` | Additionally pushes ORDER_CLOSE_NOTIFY_DWH_NEW (2 logs for old topic) | Flow 2 (PGP-36262) |
| `notification.isPPSLUserEnabled` | Routes merchant SMS through PPSL secondary number channel | Flow 7 (PGP-43686) |
| RTDD flag (merchant-level) | Suppresses ORDER_CLOSE_NOTIFY topic, but ORDER_CLOSE_NOTIFY_DWH count stays 1 | Flow 3 (PGP-37474) |
| `IS_UDF_ENABLED` | Adds udf_1/udf_2/udf_3 to peon/S2S body | Flow 18 (PGP-43016) |
| `WA_PAY_NOTIFY` (static pref on merchant) | Triggers WhatsApp notification via CG | Flow 10 (PGP-56642) |
| `RESULT_CODE_ENABLED` (merchant pref) | Adds RESULTCODE field to peon with detailed FGW error code | Flow 17 (PGP-37891) |

---

## Error / Negative Scenarios

| Scenario | Expected behaviour | Test |
|---|---|---|
| SMS template create without MID | `resultStatus=F`, `resultCode=00003`, `messaage=One or more mandatory parameters is/are missing` | `createSmsTemplateWithoutMid` |
| SMS template get for invalid MID | `resultStatus=F`, `resultCode=00001`, `messaage=Entry is not available ` | `getSmsTemplateForInvalidMid` |
| Email template create without MID | `resultStatus=F`, `resultCode=00003` | `createEmailTemplateWithoutMid` |
| Email template get for invalid MID | `resultStatus=F`, `resultCode=00001` | `getEmailTemplateForInvalidMid` |
| PPI failure (insufficient wallet) | respCode=`235`, respMsg=`Wallet balance Insufficient` | `PGP_400_PeonWalletOnlyFail` |
| Risk reject (5x retry, amount=1.4) | respCode=`501` on UI, peon respCode=`810`, msg=`Payment failed due to a technical error` | `validateRiskRejectMessage` |
| Limit breach (amount=200001) | respCode=`501`, peon respCode=`810` | `validatePeonForLimitBreach` |
| Add-money PPBL fail (amount=60.10) | respCode=`810`, msg=`Payment failed due to a technical error`, peon GATEWAYNAME/BANKNAME/PAYMENTMODE empty | `PGP_406_PeonAddMoneyFail` |
| Subs close notify without payment view | `errorCode=ORDER_CLOSE` in SubscriptionCloseOrderInfo, `requestType=NATIVE_SUBSCRIPTION` | `AcquiringOrderCloseNotify` PGP-53761 |
| VoidNotify with orderStatus=CLOSED | CG log: `orderStatus:CLOSED`, topic: `TP_S_1212_EC_EVENTLOG_2007` | `Test_001_VoidNotify_orderClosed` |

---

## Dependencies on Other Services

| Service | How Used | Details |
|---|---|---|
| `communicationGateway` | Downstream SMS/email/peon/push/WhatsApp dispatch | All notification flows verify CG logs |
| UPS (User Preference Service) | Push notification preference routing (CA/P4B/CHAT_BE) | Queries `ocl.notification.merchant.*` keys; Flows 9, 11 |
| `PGPDB` | SMS/email template storage, global config | `NOTIFICATION_TEMPLATE_CONFIG`, `EMAIL_TEMPLATE_CONFIG`, `global_configuration` tables |
| `MOCK_KAFKA_DB` | Mock Kafka store for NS_T_PUSHNOTIFY_HIGH_PRIORITY verification | Flow 11 test 005 |
| `WalletHelpers` | Pre-condition wallet balance setup | Hybrid/AddnPay/PPI flows |
| `PostpaidHelpers` | Postpaid balance update | `successfulPGOnlyPostpaidEventsPPSL` |
| `SavedCardHelpers` | Add/delete saved cards for retry tests | Native retry peon tests |
| `PaymentService` (QR) | Creates QR code for QR-flow notification tests | `validateREQUEST_TYPEasQR_MERCHANT*` |
| `FetchQRPaymentDetails` | Validates QR code creation | QR notification tests |
| `ProcessTransactionV1` | Initiates payment for QR-type flows | QR notification tests |

---

## Known Gotchas

1. **Two log assertions for ORDER_CLOSE_NOTIFY_DWH in Flow 2** — when `PUSH_ORDER_CLOSE_NOTIFY_DWH_NEW` is ON, the old `ORDER_CLOSE_NOTIFY_DWH` topic still gets 2 log lines (not 1). Test explicitly checks `topicCount == "2"` using `grep -c`.

2. **RTDD merchant suppresses ORDER_CLOSE_NOTIFY but not DWH** — `Notification_RTDD` merchant produces 0 ORDER_CLOSE_NOTIFY events but exactly 1 ORDER_CLOSE_NOTIFY_DWH event. Mixing with a wrong merchant will cause count mismatches.

3. **PGPID extraction is brittle** — Tests use string substring: `nqh_logs.substring(nqh_logs.indexOf("PGPID="), nqh_logs.indexOf("} -"))`. If log format changes or there are multiple log lines, this will break silently. Always verify the raw log first.

4. **AddnPay wallet balance must be exactly right** — For `pushCloseNotifyWithAddnPay`, wallet must be set to exactly `2.00`. Too much wallet balance will make PPI cover the whole amount and the PPBL NB payment mode won't be exercised.

5. **Hybrid tests have double-escaped JSON assertions** — `verifyPaymentNotifyWithHybrid` asserts `"function\\\":\\\"alipayplus.acquiring.order.paymentNotify\\\""` (triple-escaped) because the pgproxy-notification log itself has escaped JSON.

6. **PPSL SMS tests use hardcoded phone number mask** — `"89XXXX7421"` and template ID `1507160569625369118` are hardcoded. If the test account's phone number changes, these assertions fail.

7. **Settlement notify template tests share the same `NOTIFICATION_ONLINE_MERCHANT`** — The `CG SMSInfo` variant tests (e.g. `FGW_ACCOUNT_DORMANT_CGData`) sometimes incorrectly use `FGW_WALLET_FROZEN` error code in the `SettlementNotify` call instead of the test's own error code. This is a copy-paste bug in the source.

8. **RTDD email assertion uses hardcoded `abc@gmail.com`** — `validateTopicForRTDDdependency` checks for `emailTo : [abc@gmail.com]`. This is the email configured on the `Notification_RTDD` merchant in test data.

9. **VoidNotify endpoint is a test-only Kafka inject path** — `VOID_NOTIFY` constant points to `/pgproxy-notification/test/kafkaFlow/kafka-trans-qa6.pg2nonprod.paytm.com:9092/TP_S_1212_EC_EVENTLOG_2007`. The real prod path `/pgproxy-notification/oldpg/acquiring/order/voidNotify` is commented out.

10. **SubsCloseNotifyWOPayment uses a static test orderId** — `PARCEL541264` is hardcoded. This must exist in the subscription system for the test to find logs.

11. **`messaage` (double 'a') is an intentional API typo** — The mapping-service error response uses `messaage` in the JSON. Tests assert this exact misspelling; do not correct it.

12. **UPS log grep for Identifier tests uses multiple patterns** — `pushNotificationsIdentifier_CA_P4B_002` has a known off-by-7 substring index (`+42` instead of `+35`) for P4B custId extraction. This can produce wrong custId value but the test still passes if `notificationReceiverType=MERCHANTID` and `custId==merchantId` hold.

13. **DLF peon tests may report wrong paymode** — `S2SDataForDLFMerchant_NQH_CC` asserts `validatePaymentMode("DC")` on the ResponsePage even though it's a CC transaction. This appears to be a source code bug in the test itself.
