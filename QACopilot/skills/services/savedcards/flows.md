# Saved Cards — Test Flows

## Flow 1: Add Cards + Fetch by JWT — FF4J ON (cardNoLength present)

**Test:** `SavedCardOpenAPI.cardNoLengthOpenType`

```java
User user = userManager.getForWrite(Label.BASIC);
SavedCardHelpers.deleteSavedCard(user);               // cleanup first
FF4JFlags.enable(FF4JFeatures.SC_PLATFORMSAVEDCARDUSERID);
try {
    SavedCardHelpers.addCard(user, expMonth, expYear, paymentDTO.getCreditCardNumber());
    SavedCardHelpers.addCard(user, expMonth, expYear, paymentDTO.getDebitCardNumber());
    Response response = savedCardApi.getSavedCardTokenTypeJWT(user.custId()).execute();
    response.then().assertThat()
        .root("body.savedCardDetails")
        .body("cardNoLength", hasItems(String.valueOf(16)))
        .body("maskedCardNumber", contains(
            equalTo(masked(paymentDTO.getDebitCardNumber())),
            equalTo(masked(paymentDTO.getCreditCardNumber()))
        ));
} finally {
    FF4JFlags.disable(FF4JFeatures.SC_PLATFORMSAVEDCARDUSERID);
}
```

---

## Flow 2: Fetch by JWT — FF4J OFF (cardNoLength null)

**Test:** `SavedCardOpenAPI.cardNoLengthFF4jOff`

```java
SavedCardHelpers.deleteSavedCard(user);
SavedCardHelpers.addCard(user, expMonth, expYear, creditCard);
SavedCardHelpers.addCard(user, expMonth, expYear, debitCard);
FF4JFlags.disable(FF4JFeatures.SC_PLATFORMSAVEDCARDUSERID);  // flag OFF

Response response = savedCardApi.getSavedCardTokenTypeJWT(user.custId()).execute();
response.then().assertThat()
    .root("body.savedCardDetails")
    .body("cardNoLength", hasItems(nullValue(), nullValue()));  // null when flag OFF
```

---

## Flow 3: AMEX Card — cardNoLength = 15

**Test:** `SavedCardOpenAPI.cardNoLengthAmex`

```java
paymentDTO.setCreditCardNumber(PaymentDTO.AMEX_CARD_NUMBER);
SavedCardHelpers.addCard(user, expMonth, expYear, paymentDTO.getCreditCardNumber());
SavedCardHelpers.addCard(user, expMonth, expYear, paymentDTO.getDebitCardNumber());
FF4JFlags.enable(FF4JFeatures.SC_PLATFORMSAVEDCARDUSERID);
try {
    response.then().assertThat()
        .body("cardNoLength", hasItems(String.valueOf(16), String.valueOf(15)));  // DC=16, AMEX=15
} finally {
    FF4JFlags.disable(FF4JFeatures.SC_PLATFORMSAVEDCARDUSERID);
}
```

---

## Flow 4: Fetch by SSO Token — FF4J ON

**Test:** `SavedCardOpenAPI.cardNoLengthOpenTypeSSO`

```java
Response response = savedCardApi.getSavedCardTokenTypeJWT(user.custId())
    .setContext("head.tokenType", "SSO")
    .setContext("head.token", user.ssoToken())
    .execute();
// Same assertions as JWT path
```

---

## Flow 5: COFT — SavedCardByMidCustId (JWT only, security gate)

**Test:** `SavedCardByMidCustIdTests.VerifyOnlyJWTSupported`

```java
Constants.MerchantType coftMerchant = Constants.MerchantType.COFT_MERCHANT_3P;
Map<String, String> tokenMap = new HashMap<>();
tokenMap.put("tokenType", "JWT");
tokenMap.put("mid", coftMerchant.getId());
tokenMap.put("custId", custId);
tokenMap.put("filterTokenCards", "false");
String jwt = PGPHelpers.createJsonWebToken(tokenMap, PGPHelpers.ISSUER.ts,
    LocalConfig.VALID_VAULT_JWT_KEY);
SavedCardByMidCustId savedCards = new SavedCardByMidCustId()
    .buildRequest(coftMerchant.getId(), custId, false, "test", jwt);
JsonPath resp = savedCards.execute().jsonPath();

// Invalid tokenType test:
// tokenMap.put("tokenType", "SSO") → expects responseStatus=F, httpSubCode=1400
SoftAssertions softly = new SoftAssertions();
softly.assertThat(resp.getString("responseStatus")).isEqualTo("F");
softly.assertThat(resp.getString("httpSubCode")).isEqualTo("1400");
softly.assertThat(resp.getString("codeDetail")).isEqualTo("Token Type is invalid");
softly.assertAll();
```

---

## Flow 6: COFT — subAssetType + subAssetCode Validation

```java
// Validate CARD_ISSUER and CARD_NETWORK tokens by TIN:
List<Map<String, Object>> tokenInfos = jsonPath.getList("response");
for (Map<String, Object> tokenInfo : tokenInfos) {
    String subAssetType = (String) tokenInfo.get("subAssetType");   // "CARD_ISSUER" or "CARD_NETWORK"
    String savedCardId = (String) tokenInfo.get("savedCardId");     // TIN
    SoftAssertions softly = new SoftAssertions();
    if (subAssetType.equals("CARD_ISSUER") && savedCardId.equals(tin)) {
        softly.assertThat(subAssetType).isEqualTo(tokenInfo.get("subAssetType"));
        softly.assertThat(subAssetCode).isEqualTo(tokenInfo.get("subAssetCode"));
        softly.assertAll();
    }
}
```

---

## Flow 7: UPI Saved VPA — SaveVPACommand Log Validation

**Test:** `UPISavedVPA.savedVPA_localCustomerId001`

```java
// Merchant: OTP_INJECT, custId: "VPA_11005"
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.OTP_INJECT)
    .setCustId("VPA_11005").build();
// ... pay via UPI ...

// Verify SaveVPACommand request log:
String req = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.instaproxy, orderId, "SaveVPACommand request body:");
Assertions.assertThat(req).contains("\"subAssetType\":\"VPA\"");
Assertions.assertThat(req).contains("\"targetType\":\"LOCAL\"");
Assertions.assertThat(req).contains("\"assetType\":\"VPA\"");
Assertions.assertThat(req).contains("\"supportedTransactionTypes\":[\"PAYMENT\",\"SUBSCRIPTION\"]");

// Verify SaveVPACommand response log:
String resp = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.instaproxy, orderId, "SaveVPACommand response:");
Assertions.assertThat(resp).contains("\"status\":\"SUCCESS\"");
Assertions.assertThat(resp).contains("\"responseCode\":\"BE1400001\"");
```

---

## Flow 8: PG GetSavedCard FlagOn / FlagOff Pattern

```java
// FlagOn test: redis key set → platform returns cards
// FlagOff test: redis key deleted → legacy store returns cards

// For FlagOn:
// FF4J key in Redis: FF4J_FEATURE_returnSavedCardsFromPlatformForMidCustId
// modifyTokenMidCustId(coftMerchant.getId(), custId, tin) → changes token association
```

---

## Notes for QA

1. Always `deleteSavedCard(user)` before `addCard` — prior test cards pollute response order.
2. FF4J flags must ALWAYS be in `try-finally` — flag leak = flaky suite.
3. AMEX = 15 chars, all other cards = 16 — hardcode the right constant.
4. COFT tokenType must be "JWT" exactly — any other value is rejected with `1400`.
5. UPI Saved VPA: uses `setCustId()` in InitTxnDTO, not `userManager.getForWrite()`.
6. `savedCardId` in COFT response = TIN (Token Identification Number).
