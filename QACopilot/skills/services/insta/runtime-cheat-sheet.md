# Instaproxy (insta) — Runtime cheat sheet (impl prompts)

Use full `cookbook.md` on disk for edge cases; this file is the token-efficient subset.

## UPICreateOrder
- `buildRequest` → `encryptRequest(getRequest())` → `setBody(encrypted)` → `executeAndReturn()`
- Key: `LocalConfig.INSTA_CREATE_ORDER_KEY` only — never hardcode

## ReqVal
- `new ReqVal().buildRequest(vpa, "V")` → `executeAndReturn()`, status 200

## BankResponseServiceAPI
- Callback params: `PAYMENTMODE` = `"NB"` for NB (not `"NET_BANKING"`)
- HTTP: `assertThat(resp.getStatusCode()).isIn(200, 302, 500)` — never bare `isEqualTo(200)`
- `ORDERID` = ESN; real orderId in `UDF_1`

## Constants
- ProcessTxnV1 bank channel: `Constants.Bank.ICICI`
- ResponsePage NB bank label: `Constants.Bank.ICICINB`
- TxnStatus gateway: `Constants.Gateway.ICICI`
- Merchant for PCF ICICI NB suites: `Constants.MerchantType.PPBL_NB_PCF` (Hybrid factory in `scripts.PGOnly` / `redirectionalflowP0NewCases`)

## Suites → entry points (NB / ICICI NB)
| XML (under `testsuite/`) | Notable `@Test` / class |
|---|---|
| `Passed_Suites/theia1.xml` | `scripts.api.theia.fetchNbPaymentChannels.*FetchNBPaymentChannelsV1Test` (NB channel APIs — owned by PG Theia skill; not Instaproxy) |
| `smoke_suite/SmokeSuites/PG2.xml` | `scripts.api.NetBanking.NBPG2#validateFullTrafficCOTPSuccessNBTxn` |
| `smoke_suite/SmokeSuites/checkoutjs_revamp.xml` | `UISanityCheckoutJS.ValidateSuccessTxnUsingNB`, `validatePCFforNB`; `UISanityJSonRedirection.NBSuccessTxn`; `PGOnly.PGP_174_successfulNBTxn` |
| `regression_service_suite/redirectional.xml`, `Pg2_Suite/redirectional.xml`, `Passed_Suites_UI_Module/redirectional.xml` | `PGOnly.validateSucessfullPCFTransactionviaICICINB` (typo intentional), `CorrectingNbDisplayNames` |

## Method spelling (compile traps)
- **`ValidateSuccessTxnUsingNB`** — capital `V`; class `UISanityCheckoutJS` / `CheckoutJsTests` (`smoke_suite/SmokeSuites/checkoutjs_revamp.xml`).
- **`validateSucessfullPCFTransactionviaICICINB`** — missing `s` in `Sucessfull`; **`PGOnly`**, **`redirectionalflowP0NewCases`**, **`ProcessTransactionTests`** — match XML/TestNG `@Test` exactly or compile fails.

## Themes (suite params)
| Flow | Typical `theme` / `@Optional` default |
|---|---|
| UISanity CheckoutJS NB | `checkoutjs_web_revamp` |
| PCF ICICI NB (`PGOnly` etc.) | `enhancedweb_revamp` |

## ICICI Corp NB Quick Checkout (QC)

### ExtendInfo — `com.paytm.dto.processTransactionV1.ExtendInfo` only (QC + ProcessTxnPath)
Two-step pattern; **`setAdditionalInfo` returns void** — do not chain on `new ExtendInfo()`:
```java
import com.paytm.dto.processTransactionV1.ExtendInfo;

ExtendInfo extendInfo = new ExtendInfo();
extendInfo.setAdditionalInfo("MD=QCOR&QC=Y&REG=REG_REGISTRATION");
// ProcessTxnV1Request.Builder#setExtendInfo(extendInfo)
```
Do **not** use `NativeDTO.InitTxn.ExtendInfo` for QC sections in cookbook — wrong type for ProcessTxn builders.

### QC flow params
| Flow | setAdditionalInfo |
|------|------------------|
| Registration | `"MD=QCOR&QC=Y&REG=REG_REGISTRATION"` |
| Subsequent bank OTP | `"MD=QCO&QC=Y&REG=REG_SUBSEQUENT&FEDID=MOCK_FED_ID_TEST&TOKEN=MOCK_TOKEN_TEST"` |
| Merchant OTP gen | `"MD=QCOTG&QC=Y&PAYER_MOBILE_NO=9999999999"` |
| Merchant OTP validate | `"MD=QCOTV&QC=Y&OTP=<otp>"` |
| Status query | `"MD=SQ&QC=Y"` |

### ResponsePage — never chain (waitUntilLoads returns void)
```java
ResponsePage responsePage = new ResponsePage();
responsePage.waitUntilLoads();
responsePage.validatePaymentMode("NB");
responsePage.validateGatewayName(Constants.Bank.ICICI.toString());
responsePage.validateBankName(Constants.Bank.ICICINB.toString());
responsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
responsePage.validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
responsePage.assertAll();
```

### BankResponseService QC callback (HashMap required — not forbidden when this pattern is used)
```java
import java.util.HashMap;
import java.util.Map;
import com.paytm.api.Instaproxy.BankResponseServiceAPI;
import io.restassured.response.Response;

Map<String, String> params = new HashMap<>();
params.put("ORDERID", esn);
params.put("UDF_1", orderId);
params.put("PAYMENTMODE", "NB");
params.put("STATUS", "TXN_SUCCESS");
params.put("TXNAMOUNT", "1.00");
params.put("QCSTATUS", "SUCCESS");
params.put("FEDID", "mockFedId123");
params.put("TOKEN", "mockToken456");
Response resp = BankResponseServiceAPI.postBankResponseGenericBankCode("ICICI", params);
softly.assertThat(resp.getStatusCode()).as("QC NB callback").isIn(200, 302, 500);
```

## Forbidden (quick)
- No `executePaymentFlow`, no `ms.pgp.model`, no hardcoded AES key
- No `postBankResponseGenericBankCode` + `.isEqualTo(200)` together
- No `new ExtendInfo().setAdditionalInfo(...)` as expression — void, must be two statements
- No `new ResponsePage().waitUntilLoads().validate...` — void chain, compile error
- No `ICICICorporateNBQCService` — service impl class, NOT in pgp_automation, compile error
- No `Constants.PayMode.NET_BANKING` — enum value doesn't exist; use `Constants.PayMode.NB` or string `"NET_BANKING"` in setPaymentMode()
- No `DriverManager.getDriver().getPageSource()` in InstaproxyValidation — not imported; use `logs` string assertions instead
- No multiple `@Owner` annotations on one method — `@Owner` is not `@Repeatable`; use exactly one
