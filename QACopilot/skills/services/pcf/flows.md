# PCF Flows — upi-psp-processor / Native / MDRPCF

## Flow 1: Credit Card PCF (Native)

**Test:** `scripts.Native.PCFNative.TC_PCF_CC` / **Priority:** P0

```
InitTxn(NETBANK_PCF_PG2_RTDD)
→ Validate_InitTxn → txnToken
→ Validate_FetchPayInstrument(txnToken, "CREDIT_CARD", "false")
→ validate_BinDetail(txnToken, bin6, "CC") → chargeAmountBin
→ validate_BinDetail_pcf(binJson, txnAmount, pcf_CC, cvvLen="3", channel="VISA", cnMin="13")
→ fetchPCFDetailsNative("CREDIT_CARD", "VISA", txnToken) → chargeAmountPCF
→ assert chargeAmountBin == chargeAmountPCF
→ OrderFactory.Native(..., PayMethodType.CREDIT_CARD)
→ checkoutPage.createNativeOrder(orderDTO)
→ validateSuccessResponsePCFTxn(orderDTO, merchant, "CC", chargeAmount)
→ validateSuccessTxnStatusPCFTxn(orderDTO, "CC", chargeAmount)
→ validatePCFTxn(txnStatus, 0.0, pcf_CC)   ← BizOrderSearch FEE_AND_TAX check
```

**Key gotcha:** `pcf_CC = "1.00"` flat. TxnStatus.validateTxnAmount uses BASE amount (200), not total (201).

---

## Flow 2: Debit Card PCF (Native)

**Test:** `scripts.Native.PCFNative.TC_PCF_DC` / **Priority:** P0

```
InitTxn(NETBANK_PCF_PG2_RTDD)
→ Validate_FetchPayInstrument(txnToken, "DEBIT_CARD", "false")
→ fetchBinDetails(initTxnDTO, txnToken, dc_bin6, "DC") → chargeAmountBin
→ validate_BinDetail_pcf(binJson, txnAmount, pcf_DC_upTo10="4.00", "3", "VISA", "13")
→ fetchPCFDetailsNative("DEBIT_CARD", "VISA", txnToken) → chargeAmountPCF
→ assert chargeAmountBin == chargeAmountPCF
→ OrderFactory.Native(..., PayMethodType.DEBIT_CARD)
→ validateSuccessTxnStatusPCFTxn → validatePCFTxn(txnStatus, 0.0, pcf_DC_upTo10)
```

---

## Flow 3: Net Banking PCF — Generic (Native)

**Test:** `scripts.Native.PCFNative.TC_PCF_NB` / **Priority:** P0

```
InitTxn(NETBANK_PCF_PG2_RTDD)
→ validate_Fee_inPcfDetail(merchant, pcf_NETBANKING_ICICI, "NET_BANKING", "ICICI", instId=null)
→ OrderFactory.Native(..., PayMethodType.NET_BANKING, paymentDTO.setBankName("ICICI"))
→ TxnStatus.executeUntilNotPending()
→ validateBankName("ICICINB") → validatePaymentMode("NB") → validateStatus("TXN_SUCCESS")
→ validatePCFTxn(txnStatus, 0.0, pcf_NETBANKING_ICICI)
```

---

## Flow 4: Net Banking PCF — ICICI Hybrid UI

**Test:** `scripts.MDRPCF.MDRPCF` / **Priority:** P1

```
OrderFactory.Hybrid(PPBL_NB_PCF, theme, user).setTXN_AMOUNT("200").build()
→ checkoutPage.createOrder(orderDTO)
→ cashierPage.tabNetBanking().click()
→ cashierPage.dropdownNB().selectByValue("ICICI")    ← "ICICI" not "ICICI Bank"
→ cashierPage.buttonPGPayNow().click()
→ ResponsePage.waitUntilLoads() → validateStatus("TXN_SUCCESS")
```

**Gotcha:** Must use `OrderFactory.Hybrid` with `PPBL_NB_PCF` — NOT `payBy(PayMode.NB, ...)` path.

---

## Flow 5: UPI PCF (Native collect)

**Test:** `scripts.Native.PCFNative.TC_PCF_UPI` / **Priority:** P0

```
InitTxn(NETBANK_PCF_PG2_RTDD)
→ OrderFactory.Native(..., PayMethodType.UPI).setPayerAccount("test@paytm")
→ Validate_FetchPayInstrument(txnToken, "UPI", "false")
  → assert body.paymentFlow == "NONE"
→ validate_Fee_inPcfDetail(merchant, pcf_UPI_upTo10, "UPI", "BHIM UPI", null)
→ checkoutPage.createNativeOrder(orderDTO)
→ TxnStatus.executeUntilNotPending()
→ validatePaymentMode("UPI") → validateStatus("TXN_SUCCESS")
→ validatePCFTxn(txnStatus, 0.0, pcf_UPI_upTo10)
```

**instId for fetchPCFDetailsNative UPI:** `""` (empty string, not null)

---

## Flow 6: Wallet / PPI PCF (Native)

**Test:** `scripts.Native.PCFNative.TC_PCF_PPI` / **Priority:** P0

```
user = userManager.getForWrite(Label.BASIC)
convFee = convenienceFeeCalculatorOld(txnAmount, 0.0, pcf_wallet="3.00", "PPI")
WalletHelpers.modifyBalance(user, txnAmount + convFee)   ← MUST pre-load wallet
→ InitTxn(NETBANK_PCF_PG2_RTDD, user.ssoToken())
→ OrderFactory.Native(..., PayMethodType.BALANCE)
→ Validate_FetchPayInstrument(txnToken, "BALANCE", "false")
  → assert balanceInfo.accountBalance == WalletHelpers.getWalletBalance(user)
→ validate_Fee_inPcfDetail(merchant, pcf_wallet, "BALANCE", "Paytm Balance", null)
→ checkoutPage.createNativeOrder(orderDTO)
→ TxnStatus: validateGatewayName("WALLET") → validateBankName("WALLET") → TXN_SUCCESS
→ validatePCFTxn(txnStatus, 0.0, pcf_wallet)
```

---

## Flow 7: EMI PCF (Native MDR+PCF)

**Test:** `scripts.MDRPCF.PCFMDRNative.successfulEMITxnForMDRPlusPCFNative` / **Priority:** P1

```
PcfHelpher.assertDynamicChargeTarget(pcfMDR, "Y")
PcfHelpher.assertConvFee(pcfMDR, "Y")
→ InitTxn(pcfMDR, user.ssoToken())
→ fetchBinDetails(initTxnDTO, txnToken, bin6, "EMI", "CC_EMI")   ← EMI type arg required
→ chargeAmountBin = fetchTotalConvenienceChargesBIN(binJson)
→ OrderFactory.Native(..., PayMethodType.EMI)
→ checkoutPage.createNativeOrder(orderDTO)
→ validateSuccessResponsePCFTxn(orderDTO, pcfMDR, "EMI", chargeAmountBin)
→ validateSuccessTxnStatusPCFTxn(orderDTO, "EMI", chargeAmountBin)
→ feeFactor: containsExactlyInAnyOrder("EMI", "HDFC", "HDFC", "API")
```

**Gotcha:** EMI uses `pcfMDR` merchant, NOT `pcfMDR_PG2_RTDD`. `fetchBinDetails` needs EMI type param.

---

## Flow 8: Postpaid (PAYTM_DIGITAL_CREDIT) PCF

**Test:** `scripts.MDRPCF.PCFMDRNative.successfulPostpaidTxnForMDRPlusPCFNative` / **Priority:** P1

```
InitTxn(pcfMDR_PG2_RTDD)
→ fetchPCFDetailsNative("PAYTM_DIGITAL_CREDIT", "", txnToken, initTxnDTO)
→ chargeAmount = fetchTotalConvenienceChargesPCF(pcfJson, "PAYTM_DIGITAL_CREDIT")
→ OrderFactory.Native(..., PayMethodType.PAYTM_DIGITAL_CREDIT)
→ validateSuccessResponsePCFTxn(orderDTO, pcfMDR_PG2_RTDD, "PAYTM_DIGITAL_CREDIT", chargeAmount)
→ feeFactor: containsExactlyInAnyOrder("PAYTM_DIGITAL_CREDIT", "PAYTMCC", "PAYTMCC", "API")
```

---

## Flow 9: UPI PSP DQR PCF (payerPaymentInstrumentFee)

**Test:** `scripts.api.UPI.UpiPspProcessorTests` / **Priority:** P0

```
txnAmount = "200", payerPaymentInstrumentFee = "4.72"
txnAmountinUpiPspRequest = "204.72"   ← BASE + FEE, must add up exactly
→ OrderFactory.PGOnly(PCF_FEE_ON_UPI_SUBTYPE, "enhancedweb").setTXN_AMOUNT(txnAmount)
→ checkoutPage.createOrder(orderDTO)
→ StaticQrUpiPSPRequest.Builder(mid, orderId, txnAmountinUpiPspRequest, payerVPA, payeeVPA,
                                  payerPaymentInstrument, payerPaymentInstrumentFee)
→ UpiPspProcessor.execute()
  → assert body.resultCode == "SUCCESS"
  → assert body.txnAmount == txnAmountinUpiPspRequest
→ InstaproxyPtybliResponse(txnAmountinUpiPspRequest, esn, bankRrn, callbackInstrument, paymentType)
→ TxnStatus.executeUntilNotPending()
→ validateTxnAmount(txnAmount)   ← BASE amount (200), not total (204.72)
→ validateStatus("TXN_SUCCESS")
```

---

## Notes for QA

1. **Amount split critical:** `txnAmountinUpiPspRequest` = base + fee. TxnStatus validates base only.
2. **Wallet pre-load mandatory:** wallet PCF tests fail silently if wallet balance < txnAmount+convFee.
3. **BinDetail cross-check:** chargeAmountBin should equal chargeAmountPCF — mismatch = config bug.
4. **MDR+PCF assertion:** `PcfHelpher.assertDynamicChargeTarget(merchant, "Y")` before test — fails early if config wrong.
5. **fetchPCFDetailsNative instId:** CC/DC=card network, NB=bank code, UPI="" (empty), Wallet=null.
6. **validatePCFTxn:** uses BizOrderSearch which has async delay — runs Awaitility internally.
7. **feeFactor order:** `containsExactlyInAnyOrder` — field positions vary by payment mode.
