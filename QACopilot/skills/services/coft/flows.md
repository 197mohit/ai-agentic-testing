# Business Flows: COFT / Saved Card Service

**Service:** `savedcardservice` (also called COFT — Card on File Token)
**Bitbucket repos:** `savedcardservice`, `savedcardservice-facade`
**Purpose:** Stores, retrieves, and manages tokenised card references (TINs) on behalf of users and merchants. Acts as the wallet of card tokens for the entire PG ecosystem — used by Theia (checkout), BillProxy, and internal services to show saved cards, validate card-on-file eligibility, and execute tokenised payments.

---

## Architecture Position

```
User/Merchant
      │
      ▼
[Theia / BillProxy / Checkout]
      │
      ├──► savedcardservice         ← fetch saved cards (by userId / by mid+custId / by tokenType)
      │         │
      │         ├──► ASSET_CENTER_SERVICE (OCL vault — default)
      │         ├──► PPBL vault (Paytm Payments Bank Ltd — separate vault)
      │         └──► user/cards/v2/fetch-all  (platform endpoint, FF4J gated)
      │
      ├──► savedcardservice-facade  ← logs, audit, routing
      │
      └──► PTS (Platform Token Service) ← network/issuer tokenisation
```

**TIN (Token Identification Number):** the saved-card identifier that flows from card save → FPO → PTC.
- OCL vault TIN: returned from `SavedCardHelpers.addCard()`, stored in `ASSET_CENTER_SERVICE`
- PPBL vault TIN: returned from `SavedCardHelpers.addCardInOtherVaults(..., VAULTIDENTIFIER.PPBL.get())`

---

## Terminology

| Term | Meaning |
|------|---------|
| TIN | Token Identification Number — opaque card reference |
| OCL | One Click Login vault (default Paytm vault) |
| PPBL | Paytm Payments Bank Ltd vault (separate, different token space) |
| ONUS | Merchant is Paytm itself (global vault = OCL) |
| OFFUS | Third-party merchant (local vault tied to mid+custId) |
| COFT | Card on File Token — the RBI mandate for tokenisation |
| PTS | Platform Token Service — tokenises card with network (Visa/MC) or issuer |
| FPO | FetchPaymentOptions — checkout API that returns available saved cards |
| PTC | ProcessTransactionV1 — the payment submission API |
| subAssetType | `CARD_ISSUER` or `CARD_NETWORK` — type of token provider |
| subAssetCode | Issuer or network code (e.g., `HDFC`, `VISA`) |

---

## Core Flows

### Flow 1: Save Card During Payment (Card Tokenisation at Payment Time)

**Preconditions:**
- User is logged in (SSO token available)
- Merchant is COFT-eligible (BIN is eligible, merchant has TRID configured or uses global vault)
- Card BIN has `isEligibleForCoft=true` and `IS_COFT_BIN_ELIGIBLE=true`

**Steps:**
1. User enters card number on checkout page
2. Theia calls FetchBinDetails to check COFT eligibility of the BIN
3. If eligible, consent box (save card checkbox) is shown to the user
4. User checks "Save Card" and submits payment
5. During PTC processing, PG tokenises the card with the network/issuer (via PTS)
6. TIN is created and stored in the appropriate vault (OCL for onus / mid+custId for offus)

**Expected outcome:**
- Card appears in subsequent `FetchSavedCards` calls with the TIN
- `SavedCardHelpers.getTin()` returns the newly created TIN
- Token status is active (not INIT)

**Test type:** API + E2E
**Priority:** P0

**Consent Box Eligibility Matrix (CoftConsentBox.java):**

| `OnPaytm` | `isEligibleForCoft` | `IS_COFT_BIN_ELIGIBLE` | TRID configured | Global Vault | Checkbox visible? |
|-----------|---------------------|------------------------|-----------------|--------------|-------------------|
| true | true | true | N/A | N/A | YES |
| true | true | false | N/A | N/A | NO |
| true | false | true | N/A | N/A | NO |
| false | true | true | N/A | Y (GVE) | YES |
| false | true | false | N/A | Y (GVE) | NO |
| false | false | true | N/A | Y (GVE) | NO |
| false | true | true | YES | N/A | YES |
| false | true | false | YES | N/A | NO |
| false | false | true | YES | N/A | NO |
| false | true | true | NO | N/A | NO |

**Merchant Types used in consent-box tests:**
- `CCB_ONUS` — onus merchant
- `CCB_OFFUS_GVE` — offus + global vault enabled
- `CCB_OFFUS_TRID_CONFIGURED` — offus + TRID configured
- `CCB_OFFUS_TRID_NOT_CONFIGURED` — offus + no TRID (checkbox must NOT show)

**BINs used:**
- `PaymentDTO.CCB_SUCCESS` — all eligibility flags true → checkbox shows
- `PaymentDTO.CCB_FAILURE1` — `IS_COFT_BIN_ELIGIBLE=false` → checkbox hidden
- `PaymentDTO.CCB_FAILURE2` — `isEligibleForCoft=false` → checkbox hidden

---

### Flow 2: Fetch Saved Cards by userId (SavedCardByUserId)

**API class:** `com.paytm.api.coft.saveCard.SavedCardByUserId`

**Preconditions:**
- User has at least one active OCL card saved
- Valid JWT created with `userId` claim

**Steps:**
1. Delete existing saved cards: `SavedCardHelpers.deleteSavedCard(user)`
2. Add a card: `SavedCardHelpers.addCard(user, EXP_MONTH, EXP_YEAR, VISA_COFT_CARD_NUMBER)`
3. Retrieve TIN: `SavedCardHelpers.getTin()`
4. Build JWT: `PGPHelpers.createJsonWebToken(tokenMap, ISSUER.ts, VALID_VAULT_JWT_KEY)` with `userId` claim
5. Call: `savedCardByUserId.buildRequest(clientId, "JWT", jwt, user.custId())`
6. Execute and assert

**JWT Issuers:**
- `VALID_VAULT_JWT_KEY` — valid vault key, requests succeed
- `CLIENTID_VAULT_JWT_KEY` — alternate valid key for specific clientIds
- `INVALID_VAULT_JWT_KEY` — invalid key, triggers JWT validation failure
- `PG_JWT_KEY` — PG-side JWT key (used for non-vault clients)

**Assertion patterns — Success:**
```
responseStatus  → "SUCCESS"
httpCode        → "200"
httpSubCode     → "200"
codeDetail      → "Success"
response        → contains(tin)
response.savedCardId → containsPattern(tin)
```

**Assertion patterns — No cards:**
```
responseStatus  → "SUCCESS"
httpCode        → "200"
httpSubCode     → "204"
codeDetail      → "Card does not exist for given parameters"
response.size() → 0
```

**Mandatory request fields:**
| Field | Path | Error if missing |
|-------|------|-----------------|
| clientId | `head.clientId` | httpCode=400, httpSubCode=410, codeDetail="Mandatory fields missing" |
| tokenType | `head.tokenType` | httpCode=200, httpSubCode=1400, codeDetail="Token Type is invalid" |
| token (JWT) | `head.token` | httpCode=400, httpSubCode=410, codeDetail="Mandatory fields missing" |
| userId | `body.userId` | httpCode=400, httpSubCode=410, codeDetail="Mandatory fields missing" |

**Optional fields:**
| Field | Path | Behaviour if missing |
|-------|------|----------------------|
| filterTokenCards | `body.filterTokenCards` | Treated as false; cards returned normally |

**filterTokenCards behaviour:**
- `filterTokenCards=true` → token cards are filtered OUT; if only token cards exist, returns httpSubCode=204
- `filterTokenCards=false` (or absent) → all active cards returned
- `filterTokenCards` missing → treated as false (no error; cards still returned)

**PPBL token visibility (SavedCardByUserId):**
- Active PPBL tokens → NOT returned (httpSubCode=204)
- Pending PPBL tokens (TokenStatus=INIT) → NOT returned
- Pending OCL tokens (TokenStatus=INIT) → NOT returned
- Active OCL tokens → returned

**FF4J dependency:** `returnSavedCardsFromPlatformForUserId` — must be enabled for platform fetch-all to serve results.

**v2/fetch-all log validation (PGP-50508):**
```java
// When FF4J theia.migrateFetchAllToV2 is ON:
String logs = LogsValidationHelper.verifyLogsOnPod(setEnvService.savedcard_service_facade, pgpid, "REQUEST");
Assertions.assertThat(logs).contains("user/cards/v2/fetch-all");
Assertions.assertThat(logs).contains("ASSET_CENTER_SERVICE");
// Response logs:
Assertions.assertThat(fetchallResponseLogs).contains("status\":\"SUCCESS");
Assertions.assertThat(fetchallResponseLogs).contains("cardInfos");
Assertions.assertThat(fetchallResponseLogs).contains("binInfo");
```

**Test type:** API
**Priority:** P0

---

### Flow 3: Fetch Saved Cards by mid+custId (SavedCardByMidCustId)

**API class:** `com.paytm.api.coft.saveCard.SavedCardByMidCustId`
**Merchant type used:** `Constants.MerchantType.COFT_MERCHANT_3P`

**Preconditions:**
- FF4J flag `returnSavedCardsFromPlatformForMidCustId` enabled
- Card saved via `SavedCardHelpers.addCardOnMidCustId(coftMerchant, custId, EXP_MONTH, EXP_YEAR, VISA_COFT_CARD_NUMBER)`

**Steps:**
1. Build JWT with claims: `tokenType`, `mid`, `custId`, `filterTokenCards`
2. Call: `new SavedCardByMidCustId().buildRequest(mid, custId, filterTokenCards, "JWT", jwt)`
3. Assert response

**JWT key:** `VALID_VAULT_JWT_KEY` for valid requests; `AUTCOF25834699562781_JET_KEY` for card-specific operations

**Assertion patterns — Success:**
```
responseStatus  → "SUCCESS"
response.savedCardId[0] → equals(tin)
```

**Security — tokenType validation:**
- Only `"JWT"` is accepted as tokenType value
- Sending `tokenType="test"` → `responseStatus="F"`, `httpSubCode="1400"`, `codeDetail="Token Type is invalid"`
- Sending empty tokenType → `responseStatus="F"`, `httpCode="400"`, `httpSubCode="410"`, `codeDetail="Mandatory fields missing"`
- Sending empty token value → `responseStatus="F"`, `httpCode="400"`, `httpSubCode="410"`, `codeDetail="Mandatory fields missing"`
- Sending incorrect JWT value → `responseStatus="F"`, `codeDetail="Jwt Validation Failure"`

**subAssetType/subAssetCode validation:**
```java
// Helper method pattern in SavedCardByMidCustIdTests:
// Iterates response list, matches by providerType (CARD_ISSUER or CARD_NETWORK) + tin
// Asserts subAssetType and subAssetCode match expected values
validateSubAssetTypeAndSubAssetCode(jsonPath, tin, "CARD_ISSUER", "HDFC")
validateSubAssetTypeAndSubAssetCode(jsonPath, tin, "CARD_NETWORK", "VISA")
```

**Redis FF4J cache:**
- Key: `FF4J_FEATURE_returnSavedCardsFromPlatformForMidCustId`
- After enabling, must delete redis key so the flag is not cached: `redisHelper.delete("FF4J_FEATURE_...")`
- Same pattern for `returnSavedCardsFromPlatformForUserId` and `sc_returnSavedCardFromPlatformForUserId`

**Test type:** API
**Priority:** P0

---

### Flow 4: Fetch Saved Cards by TokenType (SavedCardByTokenType / BillProxy)

**API class:** `com.paytm.api.billproxy.SavedCardByTokenType`
**Route:** This is the BillProxy-facing API

**Token types:**
| tokenType | When used | userId mandatory? |
|-----------|-----------|-------------------|
| SSO | User logged in with SSO token | No (SSO implicitly identifies user) |
| JWT | JWT-authenticated flow | Yes (`body.userId` required) |

**Mandatory fields:**
- `head.tokenType` — mandatory; missing → `resultStatus=F`, `resultCode=00000002`, `resultMsg="One or more mandatory parameters is/are missing."`
- `head.token` — mandatory; missing → same error as above

**Optional fields (non-mandatory):**
- `head.version`, `head.requestTimestamp`, `head.requestId`, `head.channelId` — all optional; missing does NOT cause failure

**Success response fields:**
```
body.resultInfo.resultStatus → "S"
body.resultInfo.resultCode   → "00000000"
body.resultInfo.resultMsg    → "Success"
body.savedCardDetails.cardId → containsPattern(tin)
body.savedCardDetails.maskedCardNumber → not null
body.savedCardDetails.cardType         → not null
body.savedCardDetails.cardExpiry       → not null
body.savedCardDetails.cardScheme       → not null
body.savedCardDetails.bankName         → not null
```

**No cards response:**
```
body.resultInfo.resultStatus → "S"
body.resultInfo.resultCode   → "2789"
body.resultInfo.resultMsg    → "Card does not exist for given parameters"
body.savedCardDetails.size() → 0
```

**JWT error:**
```
body.resultInfo.resultStatus → "F"
body.resultInfo.resultMsg    → "Invalid data entered by user"
body.resultInfo.resultCode   → "9163"
body.savedCardDetails.size() → 0
```

**userId missing with JWT:**
```
body.resultInfo.resultStatus → "F"
body.resultInfo.resultMsg    → "Invalid data entered by user"
body.resultInfo.resultCode   → "9163"
body.savedCardDetails.size() → 0
```

**Pending token visibility:**
- Pending OCL token (TokenStatus=INIT) → NOT returned (resultCode=2789)
- Pending PPBL token (TokenStatus=INIT) → NOT returned (resultCode=2789)
- Active PPBL token → NOT returned (resultCode=2789) — BillProxy API only returns OCL cards

**Security — wrong HTTP method test (VULN-24740):**
```java
// GET on a POST-only endpoint should return generic error, not stack trace:
assertThat(jsonResponse.getString("responseStatus")).isEqualTo("FAILURE");
assertThat(jsonResponse.getInt("httpCode")).isEqualTo(500);
assertThat(jsonResponse.getInt("httpSubCode")).isEqualTo(500);
assertThat(jsonResponse.getString("codeDetail")).isEqualTo("System Error");
assertThat(jsonResponse.getString("response")).isEqualTo("System Error");
```

**v2/fetch-all migration (PGP-50508):**
- When `theia.migrateFetchAllToV2` FF4J is ON, calls route to `user/cards/v2/fetch-all`
- Log path: `PG2LogsValidationHelper.setEnvService.savedcard_service_facade`
- pgpid extracted from logs: `logs.substring(logs.indexOf("PGP-ID")+7, logs.indexOf("X-APP-RID")-2)`

**Test type:** API
**Priority:** P0

---

### Flow 5: Delete Saved Card by mid+custId (DeleteCardByMidCustId)

**API class:** `com.paytm.api.coft.saveCard.DeleteCardByMidCustId`

**Preconditions:**
- FF4J flags enabled: `returnSavedCardsFromPlatformForMidCustId`, `returnSavedCardsFromPlatformForUserId`, `sc_returnSavedCardFromPlatformForUserId`
- Card saved via `SavedCardHelpers.addCardOnMidCustId(...)`
- savedCardId fetched from `savedCardResponse.getString("response.savedCardId[0]")`

**JWT claims for delete:**
```
mid        → merchant ID
custId     → customer ID
cardId     → savedCardId (TIN) to delete
requestedBy → "CARDHOLDER"
reason      → "Customer wants to delete the token"
reasonCode  → "CUSTOMER_CONFIRMED"
```

**Delete call:**
```java
new DeleteCardByMidCustId(mid, custId).buildRequest(mid, custId, savedCardId, "JWT", jwtDelete)
```

**Success response:**
```
resultStatus → "SUCCESS"
resultMsg    → "Card deactivated successfully"
```

**After delete — verify card gone:**
```
responseStatus → "SUCCESS"
codeDetail     → "Card does not exist for given parameters"
response.size() → 0
```

**Retry pattern (eventual consistency):**
- After delete, fetching saved cards may still return the deleted card briefly
- Test loops up to 5 times waiting for propagation:
```java
int count = 5;
while (savedCardListsize != 0 && count > 0) {
    afterCardDeleteSavedCardResponseJsonPath = SavedCardHelpersNew.savedCardbyMidCustId(jwt, mid, custId);
    savedCardListsize = afterCardDeleteSavedCardResponseJsonPath.getList("response").size();
    count--;
}
```

**Alternate auth method — CHECKSUM:**
```java
TreeMap<String,String> treeMap = new TreeMap();
treeMap.put("mid", mid);
treeMap.put("custId", custId);
treeMap.put("cardId", savedCardId);
treeMap.put("requestedBy", "CARDHOLDER");
treeMap.put("reason", "Customer wants to delete the token");
treeMap.put("reasonCode", "CUSTOMER_CONFIRMED");
String token = PGPUtil.getChecksum(coftMerchant.getKey(), treeMap);
new DeleteCardByMidCustId(mid, custId).buildRequest(mid, custId, savedCardId, "CHECKSUM", token)
```

**Invalid JWT delete:**
```
resultStatus → "FAIL"
resultMsg    → "Jwt Validation Failure"
```

**Bulk delete pattern:**
```java
// Iterates backwards through all cards and deletes each
List<Object> list = savedCardResponse.getList("response");
int size = list.size();
while (size != 0) {
    String savedCardId = savedCardResponse.getString("response.savedCardId[" + (size - 1) + "]");
    // delete call
    size--;
}
```

**Test type:** API
**Priority:** P0

---

### Flow 6: HandlerInternal BIN Info (Internal API for OCL/PPBL vault inspection)

**API class:** `com.paytm.api.coft.saveCard.HanlerInternalBinInfo` (note: typo in class name — "Hanler" not "Handler")
**Auth:** SSO token (not JWT)

**Constructors:**
```java
new HanlerInternalBinInfo(sso, returnToken)                        // no vaultIdentifier — returns OCL
new HanlerInternalBinInfo(sso, returnToken, vaultIdentifier)       // PPBL or OCL
new HanlerInternalBinInfo(sso, returnToken, vaultIdentifier, xAppRid) // with X-APP-RID for log correlation
```

**VaultIdentifier enum values:**
- `VAULTIDENTIFIER.OCL.get()` — One Click Login (default Paytm vault)
- `VAULTIDENTIFIER.PPBL.get()` — Paytm Payments Bank Ltd vault

**returnToken parameter:**
- `true` → tokens returned in `BIN_DETAILS`
- `false` → `BIN_DETAILS` list is empty (size=0)
- not sent → `BIN_DETAILS` list is empty (only platform cards, no token cards)

**Response fields:**
```
SIZE                      → String representation of count
BIN_DETAILS[0].CARDLASTDIGIT → last 4 digits (e.g., VISA_COFT_CARD_LAST_FOUR_NUMBER)
BIN_DETAILS[0].CARDBIN        → 6-digit BIN (e.g., "476136" for VISA_COFT_CARD_NUMBER)
BIN_DETAILS[0].SAVE_CARD_ID   → TIN (used as input for delete)
BIN_DETAILS[0].tokenStatus    → "INIT" for pending tokens, "ACTIVE" for active
BIN_DETAILS                   → contains(tin) or doesNotContain(tin)
```

**Error response (invalid SSO):**
```
ErrorCode → "OAUTH-ERR"
ErrorMsg  → "SSO ID is not found from Oauth"
```

**Vault isolation rules:**
- `vaultIdentifier=PPBL` → returns PPBL tokens ONLY; OCL tokens are excluded
- `vaultIdentifier=OCL` → returns OCL tokens ONLY; PPBL tokens are excluded
- No vaultIdentifier → returns only OCL active tokens

**Pending token visibility:**
- OCL pending token (status=INIT) WITH `vaultIdentifier=OCL` → IS returned (visible for consent/delete flows)
- PPBL pending token (status=INIT) WITH `vaultIdentifier=PPBL` → IS returned
- OCL pending WITH `vaultIdentifier=PPBL` → NOT returned
- PPBL pending WITH `vaultIdentifier=OCL` → NOT returned

**Token status manipulation (for test setup):**
```java
SavedCardHelpers.deleteCardOnUser(user, tin, VAULTIDENTIFIER.OCL.get());  // removes from user's active list
SavedCardHelpers.updateTokenStatus(tin, TokenStatus.INIT);                // sets token to pending state
```

**ASSET_CENTER_SERVICE log validation:**
```java
String cmd = "grep \"" + X_APP_RID + "\" /paytm/logs/savedcardservic_facade.log | grep \"ASSET_CENTER_SERVICE\"";
String savedCardLogger = Awaitility.await().until(() ->
    LogsValidationHelper.getLogsOnServer(SERVICE.SAVEDCARDSERVICE, cmd), s -> !"".equals(s));
Assertions.assertThat(savedCardLogger.contains(expectedVault));
```

**Test type:** API
**Priority:** P1

---

### Flow 7: HandlerInternal Delete BIN User (Internal OCL/PPBL card deletion via SSO)

**API class:** `com.paytm.api.coft.saveCard.HandlerInternalDeleteBinUser`
**Auth:** SSO token
**Constructor:** `new HandlerInternalDeleteBinUser(sso, savedCardId)`
- `savedCardId` = `BIN_DETAILS[0].SAVE_CARD_ID` from HandlerBinInfo response

**Success response:**
```
STATUS            → "SUCCESS"
NUMBER_OF_RECORDS → "1"   (card deleted)
NUMBER_OF_RECORDS → "0"   (card not found — no error thrown, just 0 records)
```

**Invalid SSO error:**
```
ErrorCode → "OAUTH-ERR"
ErrorMsg  → "SSO ID is not found from Oauth"
```

**Cross-vault deletion behaviour:**
- Deleting OCL token for card X → PPBL token for the SAME card X is ALSO deleted automatically
- Deleting PPBL token for card X → OCL token for the SAME card X is ALSO deleted automatically
- Deleting OCL token for card X → PPBL token for a DIFFERENT card Y is NOT deleted
- Deleting PPBL token for card X → OCL token for a DIFFERENT card Y is NOT deleted

**Pattern to verify cross-vault deletion:**
```java
// After deleting PPBL token for VISA_COFT_CARD_NUMBER:
HanlerInternalBinInfo ppblBinInfo = new HanlerInternalBinInfo(sso, true, VAULTIDENTIFIER.PPBL.get());
HanlerInternalBinInfo oclBinInfo = new HanlerInternalBinInfo(sso, true, VAULTIDENTIFIER.OCL.get());
// Both must show SIZE=0 and neither contains the respective token
```

**Retry pattern after delete:**
```java
int size = Integer.parseInt(binInfoResponse.getString("SIZE"));
int count = 0;
while (count < 5 && size != 0) {
    Thread.sleep(5000);
    binInfoResponse = binInfo.execute().jsonPath();
    size = Integer.parseInt(binInfoResponse.getString("SIZE"));
    count++;
}
softly.assertThat(size).isEqualTo(0);
```

**Test type:** API
**Priority:** P1

---

### Flow 8: Global Vault vs Local Vault (Onus vs Offus)

**Test class:** `GlobalVaultAndLocalVault`
**Merchant types:**
- `COFT_THEIA_ONUS` — Paytm-side merchant (onus); user's OCL cards = global vault
- `COFT_THEIA_OFFUS` — Third-party merchant (offus); cards tied to mid+custId = local vault

**Setup pattern:**
```java
// Global vault card (OCL — tied to Paytm userId):
SavedCardHelpers.deleteSavedCard(user);
SavedCardHelpers.addCard(user, expMonth, Tokenization_Year, creditCardNumber);
String onusCardId = SavedCardHelpers.getTin();

// Local vault card (mid+custId — tied to specific merchant):
String CUST_ID = RandomStringUtils.randomAlphabetic(4) + Instant.now().toEpochMilli();
SavedCardHelpers.addCardOnMidCustId(offusMID, CUST_ID, expMonth, Tokenization_Year, creditCardNumber);
String offusCardId = SavedCardHelpers.getTin();
```

**Onus logged-in flow:**
```
InitTxn with ssoToken + CUST_ID → txnToken → FetchPaymentOptionV2
body.merchantPayOption.savedInstruments[0].cardDetails.cardId == onusCardId  (global vault card)
```

**Offus logged-in flow:**
```
InitTxn with custId=CUST_ID (no SSO) → FetchPaymentOptionV2
body.merchantPayOption.savedInstruments[0].cardDetails.cardId == offusCardId  (local vault card)
```

**Offus non-logged-in flow:**
```
FF4JFlags.enable("returnSavedCardsFromPlatformForMidCustId")
InitTxn with custId=CUST_ID only (no ssoToken) → FetchPaymentOptionV2
body.merchantPayOption.savedInstruments[0].cardDetails.cardId == offusCardId
```

**Key rule:**
- Onus MID → uses OCL (global vault) — cards tied to Paytm userId
- Offus MID → uses local vault — cards tied to mid+custId pair
- Offus logged-in → shows local vault cards in `merchantPayOption`

**FF4J dependency:** `returnSavedCardsFromPlatformForMidCustId` for offus non-logged-in flow

**Test type:** API
**Priority:** P0

---

### Flow 9: Card Sorting / Ranking

**Test class:** `CardSorting`
**Merchant types:** `COFT_THEIA_ONUS`, `COFT_THEIA_OFFUS`

**Setup:**
```java
// Multiple cards added — both onus (OCL) and offus (mid+custId)
for (String card : PaymentDTO.cardSortingList) {
    SavedCardHelpers.addCard(user, expMonth, Tokenization_Year, card);
    SavedCardHelpers.addCardOnMidCustId(offusMID, custId, expMonth, Tokenization_Year, card);
}
```

**Rank fetched from FetchAllV2:**
```java
// Onus:
FetchAllV2 onusFetchAll = new FetchAllV2().buildRequest("PAYTM_USER_CARD", alipayUserId, user.custId(), onusMID.getId(), onusMID.getId());
// Offus:
FetchAllV2 fetchAll = new FetchAllV2().buildRequest("MERCHANT_USER_CARD", offusMID.getId(), custId);

// Rank stored in map:
onusRankMap.put(
    Integer.parseInt(response.getString("cardInfos[i].assetDisplayStrategy.rank")),
    response.getString("cardInfos[i].cardId")
);
```

**FPO validation:**
```java
// Cards in FPO must appear in rank order:
Assert.assertEquals(
    fetchPaymentOptionV2Response.getString("body.merchantPayOption.savedInstruments[i].cardDetails.cardId"),
    rankMap.get(i + 1),
    "Cards are not sorted"
);
```

**Scenarios:**
1. `onusSorting` — logged-in onus: cards sorted by rank from FetchAllV2 (OCL vault)
2. `offusLoggedInSorting` — logged-in offus: local vault cards sorted by rank
3. `offusNonLoggedInSorting` — non-logged-in offus: local vault cards sorted by rank

**alipayUserId lookup:**
```java
String alipayUserId = PGPHelpers.getFromALIPAY_USER(user.custId()).get("oldpg_id").toString();
```

**FF4J for card sorting tests:**
```java
FF4JFlags.enable("returnSavedCardsFromPlatformForMidCustId");
redisHelper.delete("FF4J_FEATURE_returnSavedCardsFromPlatformForMidCustId");
FF4JFlags.enable("returnSavedCardsFromPlatformForUserId");
redisHelper.delete("FF4J_FEATURE_returnSavedCardsFromPlatformForUserId");
```

**Test type:** API
**Priority:** P1

---

### Flow 10: Issuer Control (MID-level BIN allow/block list)

**Test class:** `IssuerControl`
**Merchant type:** `Constants.MerchantType.ISSUER_CONTROL_MERCHANT`
**Cards:**
- `PaymentDTO.ISSUER_HDFC_CC` — allowed card (HDFC CC)
- `PaymentDTO.ISSUER_ICICI_CC` — blocked card (ICICI CC)

**Setup:**
```java
SavedCardHelpers.addCardOnMidCustId(mid, custId, expMonth, Tokenization_Year, allowedCard);
String allowedTin = SavedCardHelpers.getTin();
SavedCardHelpers.addCardOnMidCustId(mid, custId, expMonth, Tokenization_Year, blockedCard);
String blockedTin = SavedCardHelpers.getTin();
```

**FetchBin blocked:**
```java
FetchBinDetail fetchBinDetail = new FetchBinDetail(txnToken, mid.getId(), orderId, blockedCard.substring(0,9), "false");
// body.resultInfo.resultStatus == "F"
```

**FetchBin allowed:**
```java
FetchBinDetail fetchBinDetail = new FetchBinDetail(txnToken, mid.getId(), orderId, allowedCard.substring(0,9), "false");
// body.resultInfo.resultStatus == "S"
```

**FPO blocked card invisible:**
```java
FPOResponse.getString("body.merchantPayOption.savedInstruments[0].cardDetails.cardId") != blockedTin
```

**FPO allowed card visible (FF4J dependency):**
```java
FF4JFlags.enable("returnSavedCardsFromPlatformForMidCustId");
redisHelper.delete("FF4J_FEATURE_returnSavedCardsFromPlatformForMidCustId");
FF4JFlags.enable("theia.allowIssuerOnMid");
redisHelper.delete("FF4J_FEATURE_theia.allowIssuerOnMid");
FPOResponse.getString("body.merchantPayOption.savedInstruments[0].cardDetails.cardId") == allowedTin
```

**PTC blocked card (fresh card number):**
```java
ProcessTxnV1Request.Builder(mid, txnToken, orderId)
    .setPaymentMode("CREDIT_CARD")
    .setCardNum(blockedCard)
    .setAuthMode("otp")
// body.resultInfo.resultStatus == "F"
// body.txnInfo.RESPMSG == "Payment not allowed presently on your card. Please try paying using other cards/options"
```

**PTC blocked saved card (using TIN):**
```java
.setCardInfo(blockedTin + "||123|")  // TIN||CVV| format
// Same failure message as above
```

**PTC allowed saved card:**
```java
.setCardInfo(allowedTin + "||123|")
// body.resultInfo.resultStatus == "S"
```

**Test type:** API
**Priority:** P1

---

### Flow 11: CVV-less Transaction (Alternate ID / Network Token)

**Test class:** `CVV_Less_transaction`
**Merchant type:** `Constants.MerchantType.CVV_LESS_MID`
**Card:** `PaymentDTO.AlternateID_VISA_CARD`

**Prerequisites:**
```java
FF4JFlags.enable("returnSavedCardsFromPlatformForMidCustId");
redisHelper.delete("FF4J_FEATURE_returnSavedCardsFromPlatformForMidCustId");
FF4JFlags.enable("returnSavedCardsFromPlatformForUserId");
redisHelper.delete("FF4J_FEATURE_returnSavedCardsFromPlatformForUserId");
```

**Flow:**
```java
String custId = RandomStringUtils.randomAlphabetic(10) + Instant.now().toEpochMilli();
SavedCardHelpers.addCardOnMidCustId(merchantType, custId, EXP_MONTH, EXP_YEAR, AlternateID_VISA_CARD);
String tin = SavedCardHelpers.getTin();

// InitTxn with custId (not SSO — non-logged-in offus):
InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(merchantType, user.ssoToken(), orderID)
    .setCustId(custId)
    .setTxnValue("100")
    .setSsoToken("")    // explicitly empty — non-logged-in
    .build();

// FPO — verify saved card appears:
fetchPaymentOptionsJson.getString(
    "body.merchantPayOption.savedInstruments.findAll { it.channelCode=='VISA'}.cardDetails.cardId"
).replaceAll("\\[|\\]", "") == tin

// PTC — CVV-less format: TIN + "|||" (empty CVV, empty expiry):
ProcessTxnV1Request.Builder(mid, txnToken, orderId)
    .setCardInfo(tin + "|||")
    .setPaymentMode("CREDIT_CARD")
// body.resultInfo.resultStatus == "S"
```

**CVV-less format decoded:**
```
cardInfo = "{tin}|||"        → CVV-less (CVV=empty, expiry=empty)
cardInfo = "{tin}||123|"     → with CVV (standard saved card)
cardInfo = "{tin}||123|0101" → with CVV + expiry
```

**Test type:** API + E2E
**Priority:** P1

---

### Flow 12: International Saved Card

**Interface:** `scripts.InternationalSavedCard` (abstract interface, implemented per theme)
**Jira:** PGP-26960

**Test scenarios defined (all abstract — implemented per checkout theme):**

| Test method | Description |
|-------------|-------------|
| `internationalCardNonLoggedInFlowPGSide` | International card visible on cashier (PG side) for non-logged-in user, international MID |
| `internationalCardNonLoggedInFlowPPlusSide` | International card visible (P+ side) for non-logged-in |
| `internationalCardLoggedInFlowPGSide` | International card visible (PG side) for logged-in user |
| `internationalCardLoggedInFlowPPlus` | International card visible (P+ side) + SUCCESS txn using International Card CIN |
| `internationalCardNotVisibleLoggedInFlowPGSide` | International card NOT visible on non-international MID (both logged-in and non-logged-in) |
| `internationalCardNotVisibleLoggedInFlowPPlus` | Same for P+ side |
| `bajajFinservFilteringAlipay` | Bajaj Finserv card filtered from both PG and P+ sides |
| `prepaidCardNotVisibleUnsupportedMidPG` | Prepaid card hidden on MIDs that don't support it (PG side) |
| `prepaidCardNotVisibleUnsupportedMid` | Same for P+ |
| `prepaidCardVisibleSupportedMidPG` | Prepaid card shown on supporting MIDs (PG side) |
| `prepaidCardVisibleSupportedMid` | Same for P+ |

**Key rules:**
- International cards only visible on international-supported MIDs
- Bajaj Finserv (corporate) cards always filtered
- Prepaid cards filtered by MID capability
- Tests are parameterised by `theme` (TestNG `@Parameters`)

**Test type:** UI
**Priority:** P1

---

### Flow 13: Guest Checkout / FetchBin (No Saved Card)

**Test class:** `GuestCheckoutNative`
**Merchant types:** `Alternate_ID_Offus`, `Alternate_ID_Onus`

**FetchBin for Alt ID eligibility (VISA, PGP-45606):**
```java
FetchBinDetailsRequest request = new FetchBinDetailsRequest.Builder(txnToken, "489538011").build();
FetchBinDetail fetchBinDetail = new FetchBinDetail(request, mid, orderId);
// Assertions:
body.resultInfo.resultCode         → "0000"
body.binDetail.binTokenization     → "true"
body.binDetail.isEligibleForCoft   → "true"
body.binDetail.isCoftPaymentSupported → "true"
body.binDetail.channelName         → "VISA"
body.binDetail.channelCode         → "VISA"
body.binDetail.isEligibleForAltId  → "true"
```

**FetchBin for RUPAY Alt ID:**
- Same assertions but `channelName/channelCode` = `"RUPAY"`, BIN `608041000`

**LPV (Light Pay View) log validation:**
```java
String logs = LogsValidationHelper.verifyLogsOnPod(
    setEnvService.payment_option_facade, orderId, "CHECKOUT_LITE_PAYVIEW_CONSULT");
Assertions.assertThat(logs).contains("CREDIT_CARD_VISA");
Assertions.assertThat(logs).contains("DEBIT_CARD_RUPAY");
```

**Test type:** API
**Priority:** P1

---

### Flow 14: FetchBinDetails (BIN validation and eligibility)

**Test class:** `FetchBinDetails`
**API class:** `FetchBinDetail`
**API path used by:** InitTxn → FetchBinDetail → card entry validation

**Standard success pattern:**
```java
body.resultInfo.resultCode → "0000"
body.resultInfo.resultMsg  → "Success"
body.binDetail.channelName → "VISA" / "MASTER" / "AMEX" / "DINERS" / "RUPAY"
```

**Common error codes:**
| Condition | resultCode | resultMsg |
|-----------|------------|-----------|
| Empty/null txnToken | "1006" | "Your Session has expired." |
| BIN < 6 digits | "1003" | "Bin number is not valid" |
| Missing mid (query param) | "1007" | "Mid and OrderId are mandatory in query parameter" |
| Mid in body != mid in query | "2013" | "Mid in the query param doesn't match with the Mid send in the request" |
| BIN not configured on merchant | "2011" | "{SCHEME} {TYPE} card is not allowed for this payment. Please try paying using other cards/options." |
| AMEX BIN on non-AMEX MID | "2011" | "AMEX Credit card is not allowed for CC payment. Please try paying using other cards/options." |
| Maestro BIN wrong payment mode | "2011" | "MAESTRO Debit card is not allowed for {mode} payment. Please try paying using other cards/options." |

**GUEST type FetchBin (no txnToken required, PGP-45606):**
```java
FetchBinDetailsRequest request = new FetchBinDetailsRequest.Builder(binNumber, MerchantType, null, "false").build();
FetchBinDetail fetchBinDetail = new FetchBinDetail(request, mid, true);  // true = GUEST mode
// Works without txnToken; session key stored in Redis as: MID + "_GUEST"
```

**Guest mode caching:**
```java
// After FetchBin in GUEST mode, verify Redis key:
CommonHelpers.validateCacheFromSessionRedis(mid + "_GUEST");
```

**BinTokenization flag:**
- BIN `444433` → `binTokenization="true"` (COFT eligible)
- BIN `613033` → `binTokenization="false"` (not COFT eligible)

**PCF (Payment Convenience Fee) in FetchBin response:**
```java
body.pcf.feeAmount.value              → String.format("%.2f", flatCommission)
body.pcf.taxAmount.value              → String.format("%.2f", flatCommission * 0.18)
body.pcf.totalTransactionAmount.value → txnAmount + feeAmount + taxAmount
```

**AMEX card specifics:**
```java
body.binDetail.cvvL → "4"    // AMEX CVV length = 4
body.binDetail.cvvR → "true"
body.binDetail.cnMin → "15"  // AMEX card number min = 15
```

**nativeOtpEligible (PGP-46375, FF4J: `theia.enableFetchBinDetailsFromBinCenterForNativeOtpEligibility`):**
- Present when FF4J enabled AND `nativeOTPDetailRequired=true` in request
- Value mirrors `binInfo.isNativeOtpEligible` from `bin-center/v1/card/bin`
- Returns `"false"` when: FF4J off, `nativeOTPDetailRequired=false`, or `nativeOTPDetailRequired=null`
- BIN can be 6-digit, 9-digit, or full card number → response always shows 6-digit BIN in `body.binDetail.bin`

**Bin-center API hit vs cache (PGP-55308):**
```java
// Log validation for direct bin-center call:
String theia_facade = verifyLogsOnPod(setEnvService.payment_option_facade, orderId, "BIN_CENTER");
softAssertions.assertThat(theia_facade).contains("https://qa-pg-int.paytm.com/bin-center/v1/bin/" + binNumber + "/query");

// Log validation for cache hit (second call):
String theia = verifyLogsOnPod(setEnvService.payment_option, orderId1, " binInfoMap from cache :: ");
softAssertions.assertThat(theia).contains(binNumber);
```

**Redis cache keys for BIN data:**
```java
RedisAPI.deleteKey("BIN_DB_CACHE:" + binNumber);
RedisAPI.deleteKey("BIN_DB_DIGITAL_ASSETS_CACHE:" + binNumber);
```

**Test type:** API
**Priority:** P0

---

### Flow 15: GetGcinV1 (Get Card Identifier by card number)

**API class:** `com.paytm.api.coft.saveCard.SavecardServicegetGcinV1`
**Auth:** Access token (`CoftHelper.getAccessToken(userId)`)

**Request:**
```java
savecardServicegetGcinV1.buildRequest(accessToken, userId, cardNumber)
```

**Error responses:**
| Condition | responseStatus |
|-----------|---------------|
| Wrong accessToken (append "1") | "FAILURE" |
| Wrong tokenType in `head.tokenType` | "FAILURE" |
| Wrong userId (append "1") | "FAILURE" |
| Empty card number | `body.resultInfo.resultStatus = "FAIL"` |

**Note:** Error responses use `responseStatus` at root level except for missing card (uses nested `body.resultInfo.resultStatus`).

**Test type:** API
**Priority:** P2

---

## Token Status State Machine

```
[Card tokenised at payment time]
         │
         ▼
      ACTIVE  ──── deleteCardOnUser() ────► [removed from user's active list]
         │                                            │
         │                                   updateTokenStatus(INIT)
         │                                            │
         │                                            ▼
         │                                          INIT   ← "pending" state
         │                                            │
         │                               HandlerInternalDeleteBinUser()
         │                                            │
         ▼                                            ▼
      DELETED ◄──────────────────────────────────  DELETED
```

**Visible to fetch APIs:**
| Status | ACTIVE | INIT | DELETED |
|--------|--------|------|---------|
| SavedCardByUserId | YES | NO | NO |
| SavedCardByMidCustId | YES | NO | NO |
| SavedCardByTokenType (SSO) | YES | NO | NO |
| HanlerInternalBinInfo (returnToken=true) | YES | YES | NO |

---

## Vault Scope Matrix

| API | OCL | PPBL | Scope |
|-----|-----|------|-------|
| SavedCardByUserId | YES | NO | Only OCL active tokens returned |
| SavedCardByMidCustId | YES | NO | Only local-vault (OCL) active tokens |
| SavedCardByTokenType | YES | NO | BillProxy — only OCL |
| HanlerInternalBinInfo (no vaultId) | YES | NO | OCL only |
| HanlerInternalBinInfo (vaultId=OCL) | YES | NO | OCL only |
| HanlerInternalBinInfo (vaultId=PPBL) | NO | YES | PPBL only |
| HandlerInternalDeleteBinUser | BOTH | BOTH | Deletes cross-vault for same card |

---

## Feature Flags (FF4J)

| Flag | Effect | Tests that depend on it |
|------|--------|------------------------|
| `returnSavedCardsFromPlatformForMidCustId` | Enables mid+custId fetch from platform (vs legacy DB) | SavedCardByMidCustId, DeleteCardbyMidCustIdTest, CardSorting, CVV_Less, GlobalVaultAndLocalVault, IssuerControl |
| `returnSavedCardsFromPlatformForUserId` | Enables userId fetch from platform | SavedCardByUserId, CardSorting, CVV_Less |
| `sc_returnSavedCardFromPlatformForUserId` | Secondary flag for userId platform fetch | DeleteCardbyMidCustIdTest (@BeforeSuite) |
| `theia.migrateFetchAllToV2` | Routes fetch-all to `user/cards/v2/fetch-all` endpoint | SaveCardByTokenTypeTest, SavedCardByUserIdTests |
| `theia.allowIssuerOnMid` | Enables issuer control on merchant | IssuerControl.fpoAllowed() |
| `theia.enableFetchBinDetailsFromBinCenterForNativeOtpEligibility` | Enables nativeOtpEligible field in FetchBin response | FetchBinDetails (nativeOTP tests) |

**Critical gotcha:** After `FF4JFlags.enable()`, always call `redisHelper.delete("FF4J_FEATURE_<flagName>")` to bust the Redis cache — otherwise the flag change won't propagate and tests will fail intermittently.

---

## Assertion Patterns Reference

### Response envelope variants

**savedcardservice envelope (internal/B2B):**
```
responseStatus   → "SUCCESS" / "F" / "FAILURE"
httpCode         → "200" / "400" / "500"
httpSubCode      → "200" (ok) / "204" (no cards) / "410" (mandatory missing) / "1400" (invalid token type)
codeDetail       → "Success" / "Card does not exist for given parameters" / "Mandatory fields missing" / "Token Type is invalid" / "Jwt Validation Failure"
response         → list/array of token objects
response.savedCardId → TIN
```

**BillProxy / theia envelope:**
```
body.resultInfo.resultStatus → "S" / "F"
body.resultInfo.resultCode   → "00000000" (ok) / "2789" (no cards) / "00000002" (missing param) / "9163" (JWT invalid) / "2011" (BIN blocked)
body.resultInfo.resultMsg    → "Success" / "Card does not exist for given parameters" / "One or more mandatory parameters is/are missing." / "Invalid data entered by user"
body.savedCardDetails        → list/object
body.savedCardDetails.cardId → TIN
body.savedCardDetails.maskedCardNumber → not null on success
```

**HandlerInternalBinInfo envelope:**
```
SIZE             → String (e.g., "0", "1", "2")
BIN_DETAILS      → array
BIN_DETAILS[0].CARDLASTDIGIT → last 4 digits
BIN_DETAILS[0].CARDBIN       → 6-digit BIN
BIN_DETAILS[0].SAVE_CARD_ID  → TIN (used for deletion)
BIN_DETAILS[0].tokenStatus   → "ACTIVE" / "INIT"
ErrorCode / ErrorMsg → on SSO error
```

**HandlerInternalDeleteBinUser envelope:**
```
STATUS            → "SUCCESS"
NUMBER_OF_RECORDS → "1" (deleted) / "0" (not found)
ErrorCode / ErrorMsg → on SSO error
```

**DeleteCardByMidCustId envelope:**
```
resultStatus → "SUCCESS" / "FAIL"
resultMsg    → "Card deactivated successfully" / "Jwt Validation Failure"
```

---

## Test Data Constants

| Constant | Value | Usage |
|----------|-------|-------|
| `PaymentDTO.VISA_COFT_CARD_NUMBER` | VISA card eligible for COFT | Standard OCL/PPBL card add |
| `PaymentDTO.VISA_COFT_CARD_LAST_FOUR_NUMBER` | Last 4 digits | BIN_DETAILS assertion |
| `PaymentDTO.VISA_COFT_CARD` | Different VISA card (used in cross-card tests) | HandlerInternalDeleteBinUser different-card tests |
| `PaymentDTO.EXP_MONTH` | Standard expiry month | Card add calls |
| `PaymentDTO.EXP_YEAR` | Standard expiry year | Card add (active tokens) |
| `PaymentDTO.Tokenization_Year` | Tokenization-specific year | Card add for tokenized cards |
| `PaymentDTO.AlternateID_VISA_CARD` | VISA card for CVV-less | CVV_Less_transaction |
| `PaymentDTO.ISSUER_HDFC_CC` | HDFC CC (allowed by issuer control) | IssuerControl |
| `PaymentDTO.ISSUER_ICICI_CC` | ICICI CC (blocked by issuer control) | IssuerControl |
| `PaymentDTO.cardSortingList` | Array of cards for rank testing | CardSorting setup |
| `LocalConfig.VALID_VAULT_JWT_KEY` | Valid vault JWT signing key | JWT creation for valid requests |
| `LocalConfig.INVALID_VAULT_JWT_KEY` | Invalid JWT key | Negative JWT tests |
| `LocalConfig.CLIENTID_VAULT_JWT_KEY` | Vault JWT key for specific clientId | PGP-42626 tests |
| `LocalConfig.AUTCOF25834699562781_JET_KEY` | Key for DeleteCard + SavedCardByMidCustId | DeleteCardbyMidCustIdTest |
| `LocalConfig.PG_JWT_KEY` | PG-side JWT key | Non-vault client tests |

---

## Known Gotchas

1. **Pending tokens (INIT status):** HandlerInternalBinInfo returns INIT tokens so the UI can show consent re-acceptance, but ALL public-facing APIs (SavedCardByUserId, SavedCardByMidCustId, SavedCardByTokenType) suppress them — only active tokens are returned.

2. **PPBL token visibility:** The BillProxy and userId APIs (SavedCardByUserId, SavedCardByTokenType) do NOT return PPBL tokens even when active. Only HanlerInternalBinInfo with `vaultIdentifier=PPBL` exposes them. Cross-vault deletion still works — deleting one vault's token removes the counterpart from the other vault for the SAME card.

3. **FF4J cache busting is mandatory:** `FF4JFlags.enable()` writes to the FF4J store, but Redis caches the old value. Always call `redisHelper.delete("FF4J_FEATURE_<flag>")` immediately after enabling. Without this, tests fail intermittently depending on cache TTL.

4. **custId generation for offus tests:** `RandomStringUtils.randomAlphabetic(10) + Instant.now().toEpochMilli()` — must be unique per test or test suite to avoid card data contamination between parallel runs.

5. **Eventual consistency on delete:** After `DeleteCardByMidCustId`, the card may still appear in fetch responses for a short time. Tests poll up to 5 times with no sleep (or with `Thread.sleep(5000)`) until `response.size() == 0`. Do not assert immediately after delete.

6. **filterTokenCards=true vs PPBL card distinction:** `filterTokenCards=true` filters network/issuer tokens (COFT tokens); unrelated to PPBL vault separation. PPBL tokens are suppressed regardless of this flag in the userId API.

7. **CHECKSUM auth for delete:** Delete supports both `JWT` and `CHECKSUM` tokenTypes. For CHECKSUM, fields must be in a `TreeMap` (sorted alphabetically) before calling `PGPUtil.getChecksum(merchantKey, treeMap)`.

8. **v2/fetch-all migration (PGP-50508):** When `theia.migrateFetchAllToV2` is ON, logs will show `user/cards/v2/fetch-all` in savedcard_service_facade logs. pgpid for log correlation is extracted from the first log hit: `logs.substring(logs.indexOf("PGP-ID")+7, logs.indexOf("X-APP-RID")-2)`.

9. **BIN digit handling in FetchBin:** API accepts 6-digit BIN, 9-digit BIN, or full card number. Response always normalises to 6-digit BIN in `body.binDetail.bin`. 9-digit BIN → strip last 3 digits before asserting.

10. **HanlerInternalBinInfo typo:** The class is named `HanlerInternalBinInfo` (missing 'd') — this is in production code, not a test typo. Use this exact spelling.

---

## Regression Risk Areas

- Any change to OCL/PPBL vault routing: breaks `HandlerInternalBinInfoTests` vault-isolation tests
- Changes to FF4J flag evaluation caching: breaks all tests with the `enable() + delete()` pattern
- Changes to token status lifecycle: affects pending-token visibility in all `SavedCard*` APIs
- Changes to FetchBin response schema: breaks `GuestCheckoutNative` and `FetchBinDetails` tests
- Changes to delete propagation timing: breaks eventual-consistency retry loops in `DeleteCardbyMidCustIdTest` and `HandlerInternalDeleteBinUserTests`
- Any change to JWT validation logic: breaks all security group tests (`groups = "Security"`)
- Changes to card ranking algorithm: breaks `CardSorting` tests (rank map vs FPO order)
