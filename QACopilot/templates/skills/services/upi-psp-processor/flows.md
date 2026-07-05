# UPI PSP Processor — Payment Flows

**Service:** `upi-psp-processor` (UPI acquiring module in instaproxy)

---

## Flow 1: Static QR Push (PPBL — Paytm Payments Bank)

```
Test → UpiPspProcessor(StaticQrUpiPSPRequest)
     → POST /instaproxy/secureresponse/PTYBLI/UPI/PUSH/RESP
     → instaproxy processes PSP callback
     → PGPHelpers.generateUpiIntentPayRequest(UPIIntentRequestDTO)  ← simulates bank ACK
     → TxnStatus.executeUntilNotPending()
     → Assert: TXN_SUCCESS, gateway=PPBL, paymentMode=UPI
```

**Flow type:** Internal PSP push (Paytm Bank acquirer)
**Result validation:** TxnStatus API + response body checks

---

## Flow 2: External Order Pay — 3P Static QR (YES Bank)

```
Test → OrderPayUpiPspRequest.orderPayUpiPsp(OrderPayUpiPsp)
     → POST to instaproxy ExternalOrderPay endpoint (bank→instaproxy ACK)
     → PG2 downstream: ACQUIRING_CREATE_ORDER_PAY_V2
     → Log validation: verifyLogsOnPod(DOWN_STEAM_REQUEST_RESPONSE, orderId, ...)
     → TxnStatus.executeUntilNotPending()
     → Assert: TXN_SUCCESS, gateway=YESSQR, flowType=3P_SQR
```

**Flow type:** 3rd-party Static QR — bank sends transaction to instaproxy
**Result validation:** TxnStatus + PG2 downstream logs

---

## Flow 3: External Order Pay — 3P Static QR (Axis Bank mock)

```
Test → AxisBankMockApi.axisBankMockApi(callBackUrl, payeeVpa, esn, amount)
     → POST /instaproxy/bankresponse/AXIF/UPI/RESPONSE
     → instaproxy notifyTheiaQRTxn (UPIQRFlowCommand)
     → Log validation: verifyLogsOnPod(instaproxy, esn, UPIQRFlowCommand, ...)
     → PG2 downstream: ACQUIRING_CREATE_ORDER_PAY_V2
     → TxnStatus.executeUntilNotPending()
     → Assert: TXN_SUCCESS, gateway=AXIF, flowType=3P_SQR
```

**Flow type:** 3rd-party Static QR — Axis Bank callback via mock API
**Result validation:** TxnStatus + instaproxy pod logs + PG2 downstream logs

---

## Flow 4: UPI CC Risk Blacklist Validation

```
Test → UpiPspProcessor(StaticQrUpiPSPRequest) with risk-configured merchant
     → UPI CC Risk Blacklist flag: DISABLED or ENABLED
     → Assert behavior differs based on flag
     → TxnStatus confirms correct routing / rejection
```

**Merchants:**
- `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_DISABLED_MID`: UPI CC allowed
- `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_ENABLED_MID`: UPI CC blocked

---

## Flow 5: UPI PSP Consult Fee (MDR per subtype)

```
Test → InitTxn (MDR_FEE_ON_UPI_SUBTYPE merchant)
     → FetchPaymentOption → get txnToken
     → UpiPspConsultFee(txnToken, payerVpa, payerPaymentInstrument, txnAmount)
     → Assert fee calculation: paymentFee per instrument subtype
     → payerPaymentInstrument: "UPI_SAVINGS" | "UPI_CREDITLINE"
```

**Fee validation:** Checks that correct MDR fee is applied based on UPI instrument subtype

---

## Flow 6: VPA Validation (Offline UPI PSP)

```
Test → UpiPspValidateVpa — validates VPA format and bank registration
     → Assert: valid VPA accepted, invalid VPA rejected with correct error
```

**Suite:** `upi_offline.xml` → `scripts.UPI.OfflineUpi.UpiPspValidateVpaTest`

---

## Test Class → Flow Mapping

| Test Class | Package | Flow |
|-----------|---------|------|
| `UpiPspProcessorTests` | `scripts.api.UPI` | Flow 1 (CC Risk Blacklist) |
| `ExternalOrderPayTest` | `scripts.api.UpiPsp` | Flow 2 (YES Bank 3P SQR) |
| `StaticQrE2ETxn` | `scripts.api.UpiPsp` | Flow 3 (Axis Bank 3P SQR) |
| `UpiPspConsultFeeTest` | `scripts.api.UpiPsp` | Flow 5 (MDR fee) |
| `UpiPspValidateVpaTest` | `scripts.UPI.OfflineUpi` | Flow 6 (VPA validation) |

---

## Key Endpoint Patterns

| Endpoint path | Service | Description |
|--------------|---------|-------------|
| `/instaproxy/secureresponse/PTYBLI/UPI/PUSH/RESP` | instaproxy | PPBL push response |
| `/instaproxy/bankresponse/AXIF/UPI/RESPONSE` | instaproxy | Axis Bank callback |
| `/instaproxy/api/v1/upipsp/externalOrderPay` | instaproxy | 3P SQR external order pay |
| `/instaproxy/api/v1/upipsp/consultFee` | instaproxy | UPI PSP consult fee |

---

## FF4J Feature Flags

Tests using `Label.UPIPG2FF4JCONFIGUSER` require the PG2 FF4J feature flags to be enabled:
- UPI PSP routing flags must be ON in the target environment
- Use `userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER)` for FF4J-configured users
