# Saved Cards — QA Cookbook

Saved card tests cover: card add/delete, fetch by various keys, COFT (Card-on-File Token),
FF4J flag-gated responses, and payment via saved card.

Key helper: `SavedCardHelpers`. Key API class: `SavedCardApi`. COFT: `SavedCardByMidCustId`.

---

## Core Helper Methods

```java
// Add a card for a user:
SavedCardHelpers.addCard(user, paymentDTO.getExpMonth(), paymentDTO.getExpYear(),
                         paymentDTO.getCreditCardNumber());

// Delete all saved cards for a user (prerequisite cleanup):
SavedCardHelpers.deleteSavedCard(user);

// Add by userId:
SavedCardHelpers.addCardByUserId(userId, expMonth, expYear, cardNumber);
```

---

## SavedCardApi — Token Type Endpoints

```java
SavedCardApi savedCardApi = new SavedCardApi();

// JWT token type (default):
Response response = savedCardApi.getSavedCardTokenTypeJWT(user.custId()).execute();

// SSO token type override:
Response response = savedCardApi.getSavedCardTokenTypeJWT(user.custId())
    .setContext("head.tokenType", "SSO")
    .setContext("head.token", user.ssoToken())
    .execute();
```

### Response Assertions

```java
response.then().assertThat()
    .root("body.savedCardDetails")
    .body("cardNoLength", hasItems(String.valueOf(CARD_LENGTH)))           // 16 for regular, 15 for AMEX
    .body("maskedCardNumber", contains(
        equalTo(getEncryptedCardDetails(paymentDTO.getDebitCardNumber(), CARD_LENGTH)),
        equalTo(getEncryptedCardDetails(paymentDTO.getCreditCardNumber(), CARD_LENGTH))
    ));
```

### Masked Card Format

```java
// Format: first6 + "XXXXXX" + last4
// Example: 411111XXXXXX1111
String enc = cardNumber.substring(0, 6) + "XXXXXX" + cardNumber.substring(cardNumber.length() - 4);
```

### Card Length Constants

| Card Type | Length |
|-----------|--------|
| Regular CC/DC | 16 |
| AMEX | 15 |

---

## FF4J Flag Control

```java
// FF4J flags used in saved card tests:
String returnFromPlatformUserId = FF4JFeatures.SC_PLATFORMSAVEDCARDUSERID;
String returnFromPlatformMID    = FF4JFeatures.SC_FETCH_FROM_PLATFORM_FOR_MID;
String scAdditionalInfo         = FF4JFeatures.SC_ADDITIONALINFO;

// Always enable in try-finally to guarantee cleanup:
FF4JFlags.enable(returnFromPlatformUserId);
try {
    Response response = savedCardApi.getSavedCardTokenTypeJWT(user.custId()).execute();
    // ... assertions ...
} finally {
    FF4JFlags.disable(returnFromPlatformUserId);
}
```

### FF4J ON vs OFF behavior

| Flag | ON | OFF |
|------|-----|-----|
| `SC_PLATFORMSAVEDCARDUSERID` | `cardNoLength` = "16"/"15" in response | `cardNoLength` = null |
| `SC_FETCH_FROM_PLATFORM_FOR_MID` | Cards fetched from platform for MID | Cards from legacy store |

---

## COFT — SavedCardByMidCustId (coft package)

```java
// Package: com.paytm.api.coft.saveCard.SavedCardByMidCustId
// Merchant: MerchantType.COFT_MERCHANT_3P

// Build request with JWT:
Map<String, String> tokenMap = new HashMap<>();
tokenMap.put("tokenType", "JWT");
tokenMap.put("mid", coftMerchant.getId());
tokenMap.put("custId", custId);
tokenMap.put("filterTokenCards", "false");
String jwt = PGPHelpers.createJsonWebToken(tokenMap, PGPHelpers.ISSUER.ts,
    LocalConfig.VALID_VAULT_JWT_KEY);

SavedCardByMidCustId savedCards = new SavedCardByMidCustId()
    .buildRequest(coftMerchant.getId(), custId, false, "test", jwt);
JsonPath savedCardResponse = savedCards.execute().jsonPath();

// Success assertions:
softly.assertThat(savedCardResponse.getString("responseStatus")).isEqualTo("S");

// Security: invalid tokenType → rejected:
softly.assertThat(savedCardResponse.getString("responseStatus")).isEqualTo("F");
softly.assertThat(savedCardResponse.getString("httpSubCode")).isEqualTo("1400");
softly.assertThat(savedCardResponse.getString("codeDetail")).isEqualTo("Token Type is invalid");
```

### COFT Token Fields

```java
// subAssetType values: "CARD_ISSUER", "CARD_NETWORK"
// savedCardId = TIN (Token Identification Number)
List<Map<String, Object>> tokenInfos = jsonPath.getList("response");
for (Map<String, Object> tokenInfo : tokenInfos) {
    String subAssetType = (String) tokenInfo.get("subAssetType");
    String tin = (String) tokenInfo.get("savedCardId");
    // validate subAssetType and subAssetCode per TIN
}
```

---

## UPI Saved VPA — SaveVPACommand

```java
// Merchant: MerchantType.OTP_INJECT, custId = e.g. "VPA_11005"
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, Constants.MerchantType.OTP_INJECT)
    .setCustId("VPA_11005")
    .build();
String txnToken = NativeHelpers.Validate_InitTxn(initTxnDTO);
// ... pay via UPI ...

// Log validation (instaproxy):
String logs_req = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.instaproxy, orderId, "SaveVPACommand request body:");
Assertions.assertThat(logs_req).contains("\"subAssetType\":\"VPA\"");
Assertions.assertThat(logs_req).contains("\"assetType\":\"VPA\"");
Assertions.assertThat(logs_req).contains("\"targetType\":\"LOCAL\"");
Assertions.assertThat(logs_req).contains("\"supportedTransactionTypes\":[\"PAYMENT\",\"SUBSCRIPTION\"]");

String logs_resp = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.instaproxy, orderId, "SaveVPACommand response:");
Assertions.assertThat(logs_resp).contains("\"status\":\"SUCCESS\"");
Assertions.assertThat(logs_resp).contains("\"responseCode\":\"BE1400001\"");
```

---

## PG GetSavedCard (COFT platform APIs)

```java
// PGGetSavedCardByCustIdMId — fetches from platform for MID+custId:
// Flag: returnSavedCardsFromPlatformForMidCustId
// Redis key: FF4J_FEATURE_returnSavedCardsFromPlatformForMidCustId

// PGGetSavedCardByUserIdTokenIdTokenType — fetches by userId+tokenId+tokenType
// PGDeactivateSavedCard — deactivate a specific saved card

// Flag ON/OFF tests always use FlagOn/FlagOff/Base test class variants
// e.g. PGGetSavedCardByCustIdMIdFlagOnTest, PGGetSavedCardByCustIdMIdFlagOffTest
```

---

## Common Mistakes — DO NOT DO

- Forget `SavedCardHelpers.deleteSavedCard(user)` before adding cards → stale cards from previous runs pollute assertions on card count/order
- FF4J flag not reset in `finally` → flag state leaks across tests → flaky test suite
- AMEX card: length=15, not 16 — `hasItems(String.valueOf(AMEX_CARD_LENGTH))` not `CARD_LENGTH`
- COFT: tokenType must be "JWT" — any other value returns `httpSubCode=1400`
- Masked card format: `first6 + XXXXXX + last4` — don't use `first4` or `last6`
