# PCF (Payer Convenience Fee) — QACopilot Skill

## Overview

PCF = Payer Convenience Fee. Merchant charges a convenience fee to the payer on top of the txnAmount.
Fee is flat or percentage-based, configured per payment mode per merchant.

**Core classes:**
- `PcfHelpher` (`scripts.Native.PcfHelpher`) — all PCF fetch + validation methods
- `FetchPcfDetail` (`com.paytm.api.nativeAPI.FetchPcfDetail`) — PCF API call
- `PostCovEnhance` — fee constants per payment mode

**PCF Fee Constants (PostCovEnhance):**
```java
PostCovEnhance.pcf_CC              = "1.00"
PostCovEnhance.pcf_DC_upTo10       = "4.00"
PostCovEnhance.pcf_NETBANKING_ICICI = "1.20"
PostCovEnhance.pcf_NETBANKING_HDFC  = "11.00"
PostCovEnhance.pcf_wallet           = "3.00"
PostCovEnhance.pcf_UPI_upTo10       = "6.00"
PostCovEnhance.pcf_UPI_moreThan100  = "100.00"
PostCovEnhance.pcf_EMI_HDFC         = "7.00"
```

**Merchant Type Matrix:**

| Merchant | Use Case |
|---|---|
| `NETBANK_PCF_PG2_RTDD` | General PCF — CC, DC, NB, UPI, Wallet tests |
| `WALLETOnly_PCF_PG2_RTDD` | Wallet-only PCF merchant (IVR/FastForward) |
| `PCF_FEE_ON_UPI_SUBTYPE` | UPI PSP DQR PCF (payerPaymentInstrumentFee) |
| `PCF_PLATFORM_MID` | Platform fee split PCF |
| `PCF_MDR_PG2_RTDD` | MDR + PCF combined (requires DYNAMIC_CHARGE_TARGET=Y) |
| `PPBL_NB_PCF` | NB PCF ICICI via Hybrid flow |
| `NETBANK_PCF` | Generic NB PCF via PGOnly flow |

**Critical amount rule:** txnAmount (base) + convenienceFee → totalTransactionAmount charged to payer. Never pass totalTransactionAmount as txnAmount in OrderFactory.

---

## CREDIT_CARD — PCF Pattern

**Test:** `scripts.Native.PCFNative`, `scripts.MDRPCF.PCFMDRNative`
**Merchant:** `NETBANK_PCF_PG2_RTDD`
**Fee constant:** `PostCovEnhance.pcf_CC = "1.00"` (flat)
**instId for fetchPCF:** `"VISA"` or `"MASTER"` (card network)

```java
// CC PCF — credit card convenience fee test pattern
User user = userManager.getForWrite(Label.BASIC);
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.NETBANK_PCF_PG2_RTDD)
    .setTxnValue("200").build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// FPO — verify CC is enabled (isDisabled=false)
pcfHelpher.Validate_FetchPayInstrument(txnToken, initTxnDTO, "CREDIT_CARD", "false");

// BinDetail — verify PCF fee in binDetail response
JsonPath binResponse = PcfHelpher.fetchBinDetails(initTxnDTO, txnToken,
    new PaymentDTO().getCreditCardNumber().substring(0, 6), "CC");
Double chargeAmountBin = PcfHelpher.fetchTotalConvenienceChargesBIN(binResponse);

// FetchPCF — verify fee matches BinDetail
JsonPath pcfJson = PcfHelpher.fetchPCFDetailsNative("CREDIT_CARD", "VISA", txnToken, initTxnDTO);
Double chargeAmountPCF = PcfHelpher.fetchTotalConvenienceChargesPCF(pcfJson, "CREDIT_CARD");
Assertions.assertThat(chargeAmountBin).isEqualTo(chargeAmountPCF);

// Payment
OrderDTO orderDTO = new OrderFactory.Native(Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    initTxnDTO.orderFromBody(), txnToken, new PaymentDTO(), PayMethodType.CREDIT_CARD)
    .setTXN_AMOUNT(initTxnDTO.txnAmountFromBody()).build();
checkoutPage.createNativeOrder(orderDTO, isNativePlus);

// Validate response page + TxnStatus
PcfHelpher.validateSuccessResponsePCFTxn(orderDTO, Constants.MerchantType.NETBANK_PCF_PG2_RTDD, "CC", chargeAmountPCF);
TxnStatus txnStatus = PcfHelpher.validateSuccessTxnStatusPCFTxn(orderDTO, "CC", chargeAmountPCF);

// FeeFactor assertion (MDR+PCF merchants only)
Response boResponse = PcfHelpher.searchTxnPgPlusBO(txnStatus);
Assertions.assertThat(CommonHelpers.getFeeFactorAsList(boResponse.jsonPath().getString("result.feeFactor[0]")))
    .containsExactlyInAnyOrder("CREDIT_CARD", "VISA", "HDFC", "API");
```

---

## DEBIT_CARD — PCF Pattern

**Test:** `scripts.Native.PCFNative`, `scripts.MDRPCF.PCFMDRNative`
**Merchant:** `NETBANK_PCF_PG2_RTDD`
**Fee constant:** `PostCovEnhance.pcf_DC_upTo10 = "4.00"` (for txnAmount ≤ 10)
**instId for fetchPCF:** `"VISA"` or `"MASTER"`

```java
// DC PCF — debit card convenience fee test pattern
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.NETBANK_PCF_PG2_RTDD)
    .setTxnValue("200").build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

pcfHelpher.Validate_FetchPayInstrument(txnToken, initTxnDTO, "DEBIT_CARD", "false");

JsonPath binResponse = PcfHelpher.fetchBinDetails(initTxnDTO, txnToken,
    new PaymentDTO().getDebitCardNumber().substring(0, 6), "DC");
Double chargeAmountBin = PcfHelpher.fetchTotalConvenienceChargesBIN(binResponse);

JsonPath pcfJson = PcfHelpher.fetchPCFDetailsNative("DEBIT_CARD", "VISA", txnToken, initTxnDTO);
Double chargeAmountPCF = PcfHelpher.fetchTotalConvenienceChargesPCF(pcfJson, "DEBIT_CARD");
Assertions.assertThat(chargeAmountBin).isEqualTo(chargeAmountPCF);

// validate_BinDetail_pcf: checks pcf.feeAmount, taxAmount, totalTransactionAmount in BinDetail response
pcfHelpher.validate_BinDetail_pcf(binResponse.jsonPath(),
    initTxnDTO.txnAmountFromBody(),
    Double.parseDouble(PostCovEnhance.pcf_DC_upTo10),
    "3",    // cvvLength
    "VISA", // channelName
    "13");  // cnMin (min card number length)

OrderDTO orderDTO = new OrderFactory.Native(Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    initTxnDTO.orderFromBody(), txnToken, new PaymentDTO(), PayMethodType.DEBIT_CARD)
    .setTXN_AMOUNT(initTxnDTO.txnAmountFromBody()).build();
checkoutPage.createNativeOrder(orderDTO, isNativePlus);

PcfHelpher.validateSuccessResponsePCFTxn(orderDTO, Constants.MerchantType.NETBANK_PCF_PG2_RTDD, "DC", chargeAmountPCF);
TxnStatus txnStatus = PcfHelpher.validateSuccessTxnStatusPCFTxn(orderDTO, "DC", chargeAmountPCF);
```

---

## NET_BANKING — PCF Pattern

**Test:** `scripts.Native.PCFNative`, `scripts.MDRPCF.PCFMDRNative`
**Merchant:** `NETBANK_PCF_PG2_RTDD` (generic) or `PPBL_NB_PCF` (ICICI via Hybrid)
**Fee constant:** `PostCovEnhance.pcf_NETBANKING_ICICI = "1.20"`, `pcf_NETBANKING_HDFC = "11.00"`
**instId for fetchPCF:** `"ICICI"` or `"HDFC"`

```java
// NB PCF — net banking convenience fee test pattern
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.NETBANK_PCF_PG2_RTDD)
    .setTxnValue("200").build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// Validate fee in FetchPcfDetail
pcfHelpher.validate_Fee_inPcfDetail(
    Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    PostCovEnhance.pcf_NETBANKING_ICICI,
    "NET_BANKING",   // payMethod
    "ICICI",         // displayText
    null             // instId (null for NB)
);

PaymentDTO paymentDTO = new PaymentDTO().setBankName("ICICI");
OrderDTO orderDTO = new OrderFactory.Native(Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    initTxnDTO.orderFromBody(), txnToken, paymentDTO, PayMethodType.NET_BANKING).build();
checkoutPage.createNativeOrder(orderDTO, isNativePlus);

TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateBankName(Constants.Bank.ICICINB.toString())
    .validatePaymentMode("NB")
    .validateStatus("TXN_SUCCESS")
    .AssertAll();
pcfHelpher.validatePCFTxn(txnStatus, 0.0, Double.parseDouble(PostCovEnhance.pcf_NETBANKING_ICICI));
```

**ICICI NB via Hybrid flow (PPBL_NB_PCF merchant — tab+dropdown UI):**
```java
// Use Hybrid flow — NOT payBy(PayMode.NB, ...) — for PCF ICICI NB
OrderDTO orderDTO = new OrderFactory.Hybrid(Constants.MerchantType.PPBL_NB_PCF, theme, user)
    .setTXN_AMOUNT("200").build();
checkoutPage.createOrder(orderDTO);
CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
cashierPage.tabNetBanking().click();
cashierPage.dropdownNB().selectByValue("ICICI");  // NOT "ICICI Bank" — no space
cashierPage.buttonPGPayNow().click();
```

---

## UPI — PCF Pattern

**Test:** `scripts.Native.PCFNative`
**Merchant:** `NETBANK_PCF_PG2_RTDD`
**Fee constant:** `PostCovEnhance.pcf_UPI_upTo10 = "6.00"` (txnAmount ≤ 100)
**instId for fetchPCF:** `""` (empty string for UPI)

```java
// UPI PCF — upi collect convenience fee test pattern
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.NETBANK_PCF_PG2_RTDD).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

OrderDTO orderDTO = new OrderFactory.Native(Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    initTxnDTO.orderFromBody(), txnToken, PayMethodType.UPI)
    .setPayerAccount("test@paytm").build();

// FPO — paymentFlow should be NONE for UPI PCF merchant
JsonPath fpoJson = pcfHelpher.Validate_FetchPayInstrument(txnToken, initTxnDTO, "UPI", "false");
Assertions.assertThat(fpoJson.getString("body.paymentFlow")).isEqualTo("NONE");

// Validate PCF fee for UPI
pcfHelpher.validate_Fee_inPcfDetail(
    Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    PostCovEnhance.pcf_UPI_upTo10,
    "UPI",
    "BHIM UPI",
    null
);

checkoutPage.createNativeOrder(orderDTO, isNativePlus);
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validatePaymentMode("UPI").validateStatus("TXN_SUCCESS").AssertAll();
pcfHelpher.validatePCFTxn(txnStatus, 0.0, Double.parseDouble(PostCovEnhance.pcf_UPI_upTo10));
```

---

## WALLET / PPI — PCF Pattern

**Test:** `scripts.Native.PCFNative`
**Merchant:** `NETBANK_PCF_PG2_RTDD`
**Fee constant:** `PostCovEnhance.pcf_wallet = "3.00"`
**payMethod:** `"BALANCE"` (for FetchPcfDetail); `PayMethodType.BALANCE` (for OrderFactory)

```java
// Wallet PCF — PPI/Paytm wallet convenience fee test pattern
double txnAmount = 200.0;
User user = userManager.getForWrite(Label.BASIC);

// Pre-load wallet with txnAmount + convFee
double convFee = convenienceFeeCalculatorOld(txnAmount, 0.0,
    Double.parseDouble(PostCovEnhance.pcf_wallet), "PPI");
WalletHelpers.modifyBalance(user,
    Double.valueOf(CommonHelpers.doubleToTwoDigitAfterDecimalPoint(txnAmount + convFee)));

InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.NETBANK_PCF_PG2_RTDD)
    .setTxnValue(String.valueOf(txnAmount)).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

OrderDTO orderDTO = new OrderFactory.Native(Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    initTxnDTO.orderFromBody(), txnToken, PayMethodType.BALANCE).build();

// FPO — check wallet balance shown correctly
JsonPath fpoJson = pcfHelpher.Validate_FetchPayInstrument(txnToken, initTxnDTO, "BALANCE", "false");
Assertions.assertThat(fpoJson.getDouble(
    "body.merchantPayOption.paymentModes[0].payChannelOptions[0].balanceInfo.accountBalance.value"))
    .isEqualTo(WalletHelpers.getWalletBalance(user));

// Validate PCF fee for BALANCE (Paytm Balance)
pcfHelpher.validate_Fee_inPcfDetail(
    Constants.MerchantType.NETBANK_PCF_PG2_RTDD,
    PostCovEnhance.pcf_wallet,
    "BALANCE",
    "Paytm Balance",
    null
);

checkoutPage.createNativeOrder(orderDTO, isNativePlus);
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateGatewayName("WALLET").validateBankName("WALLET")
    .validateStatus("TXN_SUCCESS").AssertAll();
pcfHelpher.validatePCFTxn(txnStatus, 0.0, Double.parseDouble(PostCovEnhance.pcf_wallet));
```

---

## EMI — PCF Pattern

**Test:** `scripts.MDRPCF.PCFMDRNative`
**Merchant:** `PCF_MDR` (NOT `PCF_MDR_PG2_RTDD` — EMI uses separate merchant)
**Fee constant:** `PostCovEnhance.pcf_EMI_HDFC = "7.00"` (flat)
**payMode string:** `"EMI"`

```java
// EMI PCF — EMI convenience fee test pattern
String payMode = "EMI";
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.PCF_MDR)
    .setTxnValue(String.valueOf(txnAmount)).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

// BinDetail with EMI type
JsonPath binResponse = PcfHelpher.fetchBinDetails(initTxnDTO, txnToken,
    new PaymentDTO().getCreditCardNumber().substring(0, 6), payMode, "CC_EMI");
Double chargeAmountBin = PcfHelpher.fetchTotalConvenienceChargesBIN(binResponse);

OrderDTO orderDTO = new OrderFactory.Native(Constants.MerchantType.PCF_MDR,
    initTxnDTO.orderFromBody(), txnToken, paymentDTO, PayMethodType.EMI)
    .setTXN_AMOUNT(initTxnDTO.txnAmountFromBody()).build();
checkoutPage.createNativeOrder(orderDTO, isNativePlus);

PcfHelpher.validateSuccessResponsePCFTxn(orderDTO, Constants.MerchantType.PCF_MDR, payMode, chargeAmountBin);
TxnStatus txnStatus = PcfHelpher.validateSuccessTxnStatusPCFTxn(orderDTO, payMode, chargeAmountBin);
Assertions.assertThat(CommonHelpers.getFeeFactorAsList(
    PcfHelpher.searchTxnPgPlusBO(txnStatus).jsonPath().getString("result.feeFactor[0]")))
    .containsExactlyInAnyOrder("EMI", "HDFC", "HDFC", "API");
```

---

## PAYTM_DIGITAL_CREDIT (Postpaid) — PCF Pattern

**Test:** `scripts.MDRPCF.PCFMDRNative`
**Merchant:** `PCF_MDR_PG2_RTDD`
**payMode for fetchPCF:** `"PAYTM_DIGITAL_CREDIT"` / `instId: ""`

```java
// Postpaid PCF — Paytm Postpaid convenience fee test pattern
String payMode = "PAYTM_DIGITAL_CREDIT";
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.PCF_MDR_PG2_RTDD)
    .setTxnValue(String.valueOf(txnAmount)).build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);

JsonPath pcfJson = PcfHelpher.fetchPCFDetailsNative("PAYTM_DIGITAL_CREDIT", "", txnToken, initTxnDTO);
Double chargeAmount = PcfHelpher.fetchTotalConvenienceChargesPCF(pcfJson, "PAYTM_DIGITAL_CREDIT");

OrderDTO orderDTO = new OrderFactory.Native(Constants.MerchantType.PCF_MDR_PG2_RTDD,
    initTxnDTO.orderFromBody(), txnToken, paymentDTO, PayMethodType.PAYTM_DIGITAL_CREDIT)
    .setTXN_AMOUNT(initTxnDTO.txnAmountFromBody()).build();
checkoutPage.createNativeOrder(orderDTO, isNativePlus);

PcfHelpher.validateSuccessResponsePCFTxn(orderDTO, Constants.MerchantType.PCF_MDR_PG2_RTDD, payMode, chargeAmount);
TxnStatus txnStatus = PcfHelpher.validateSuccessTxnStatusPCFTxn(orderDTO, payMode, chargeAmount);
Assertions.assertThat(CommonHelpers.getFeeFactorAsList(
    PcfHelpher.searchTxnPgPlusBO(txnStatus).jsonPath().getString("result.feeFactor[0]")))
    .containsExactlyInAnyOrder("PAYTM_DIGITAL_CREDIT", "PAYTMCC", "PAYTMCC", "API");
```

---

## UPI PSP DQR — PCF via payerPaymentInstrumentFee

**Test:** `scripts.api.UPI.UpiPspProcessorTests`
**Merchant:** `PCF_FEE_ON_UPI_SUBTYPE`
**Fee:** passed as `payerPaymentInstrumentFee` field in StaticQrUpiPSPRequest
**Important:** txnAmountinUpiPspRequest = txnAmount + payerPaymentInstrumentFee (must add up)

```java
// UPI PSP DQR PCF — payerPaymentInstrumentFee in StaticQrUpiPSPRequest
String txnAmount = "200";
String txnAmountinUpiPspRequest = "204.72";  // 200 + 4.72
String payerPaymentInstrumentFee = "4.72";
Constants.MerchantType merchant = Constants.MerchantType.PCF_FEE_ON_UPI_SUBTYPE;

OrderDTO orderDTO = new OrderFactory.PGOnly(merchant, "enhancedweb")
    .setTXN_AMOUNT(txnAmount).build();
CheckoutPage checkoutPage = new CheckoutPage();
checkoutPage.createOrder(orderDTO);
String orderId = orderDTO.getORDER_ID();

StaticQrUpiPSPRequest.Builder builder = new StaticQrUpiPSPRequest.Builder(
    merchant.getId(), orderId,
    txnAmountinUpiPspRequest,          // total = base + fee
    "paytm-9759417322@ptybl",          // payerVPA
    "paytmTest@ptys",                  // payeeVPA
    "UPI_CREDIT_CARD",                 // payerPaymentInstrument
    payerPaymentInstrumentFee          // convenience fee
);
StaticQrUpiPSPRequest request = new StaticQrUpiPSPRequest(builder, "UPI_CREDIT_CARD", orderId);
UpiPspProcessor upiPspProcessor = new UpiPspProcessor(request);
Response response = upiPspProcessor.execute();
response.then()
    .statusCode(200)
    .body("body.resultCode", Matchers.equalToIgnoringCase("SUCCESS"))
    .body("body.txnAmount", Matchers.equalTo(txnAmountinUpiPspRequest));

StaticQrUpiPSPResponse pspResponse = response.as(StaticQrUpiPSPResponse.class);
String externalSerialNo = pspResponse.getBody().getExternalSerialNo();
String bankRrn = CommonHelpers.generateOrderId();

// Callback
InstaproxyPtybliResponse callback = new InstaproxyPtybliResponse(
    txnAmountinUpiPspRequest, externalSerialNo, bankRrn, "CREDIT_CARD", "upiCcBin");
JsonPath callbackRes = callback.execute().jsonPath();
Assertions.assertThat(callbackRes.getString("body.resultCode")).isEqualTo("SUCCESS");

TxnStatus txnStatus = new TxnStatus(merchant.getId(), orderId);
txnStatus.executeUntilNotPending();
txnStatus.validateTxnAmount(txnAmount)  // base amount, NOT total
    .validateStatus("TXN_SUCCESS")
    .validatePaymentMode("UPI")
    .AssertAll();
Assertions.assertThat(txnStatus.execute().getBody().prettyPrint()).contains("UPICC");
```

**UPI Subtype PCF instrument variants:**

| payerPaymentInstrument | callbackInstrument | paymentType | feeFactor suffix |
|---|---|---|---|
| `"UPI_CREDIT_CARD"` | `"CREDIT_CARD"` | `"upiCcBin"` | `"UPICC"` |
| `"CREDITLINE_CREDITLINE01"` | `"CREDITLINE_CREDITLINE01"` | `"CREDITLINE"` | — |
| `"PPI_WALLET"` | `"PPI_WALLET"` | — | `"UPI_PPIWALLET"` |
| `"UPI_SAVINGS"` | `""` (empty) | `"UPI"` | — |

---

## VALIDATION CHECKLIST

- [ ] **Amount split:** txnAmount (base) + payerPaymentInstrumentFee = txnAmountinUpiPspRequest — never swap these
- [ ] **fetchPCFDetailsNative instId:** CC/DC → card network (`"VISA"/"MASTER"`); NB → bank code (`"ICICI"`); UPI → `""` (empty); Wallet → `null`
- [ ] **BinDetail PCF cross-check:** chargeAmountBin == chargeAmountPCF — always assert these match
- [ ] **Merchant type:** PCF tests need PCF-enabled merchant — `NETBANK_PCF_PG2_RTDD` (general), `PCF_FEE_ON_UPI_SUBTYPE` (UPI PSP DQR)
- [ ] **Wallet balance pre-load:** wallet PCF tests must load wallet with txnAmount + convFee before test
- [ ] **TxnStatus validateTxnAmount:** use base txnAmount (NOT total) — fee is separate in chargeAmount field
- [ ] **NB PCF ICICI via Hybrid:** use `tabNetBanking().click()` + `dropdownNB().selectByValue("ICICI")` — NOT `payBy(PayMode.NB, ...)`
- [ ] **MDR+PCF merchant:** requires `DYNAMIC_CHARGE_TARGET=Y` pref — assert with `PcfHelpher.assertDynamicChargeTarget(merchant, "Y")`
- [ ] **EMI merchant:** use `PCF_MDR` not `PCF_MDR_PG2_RTDD` for EMI PCF tests
- [ ] **validatePCFTxn:** validates `FEE_AND_TAX_CHARGE_CHANNEL_INFO` in BizOrderSearch — always call after TxnStatus
