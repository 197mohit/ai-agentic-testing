# Business Flows: COFT Center

**Application repo:** `coft-center` (Card-on-File Tokenization service)  
**Automation repo:** `pgp_automation` @ **`CoftServiceMaster`**  
**Jenkins deploy key:** `coft` (`Deploy-Coft-Center-e2e`)

---

## Service overview

COFT Center owns network/issuer tokenisation (PTS), saved-card vault operations, and Theia checkout integration for card-on-file flows. QACopilot diff/repo stages use the **application** clone; scaffold and regression use **pgp_automation** on the COFT automation branch.

---

## Core flows

### Flow 1: PTS — token lifecycle

**Tests:** `scripts.coft.pts.*` (fetch, generate, modify status, tokenize)  
**Priority:** P0 — covered in `COFT-Sanity.xml`

### Flow 2: Theia — PTC with COFT / TAVV validation

**Tests:** `scripts.coft.theia.PTCReqValidationTokenTavvTests`, `TheiaRiskIntegrationTests`  
**Priority:** P0

### Flow 3: Saved card service — fetch / delete by userId or mid+custId

**Tests:** `scripts.coft.savedCardService.*`  
**APIs:** `SavedCardByUserId`, `SavedCardByMidCustId`, `DeleteCardByMidCustId`  
**Priority:** P0

### Flow 4: Consent box / issuer control / global vault

**Tests:** `scripts.coft.theia.CoftConsentBox`, `IssuerControl`, `GlobalVaultAndLocalVault`  
**Priority:** P1

---

## Regression

| Suite | Path | When to use |
|-------|------|-------------|
| Sanity | `testsuite/COFT-Sanity.xml` | Smoke / post-deploy regression |
| Per Jira | `testsuite/temp/<JIRA>.xml` | QACopilot scaffold output |

---

## Related skills

Deep saved-card COFT flows: `skills/services/coft/flows.md` (legacy comprehensive doc) and `skills/services/savedcards/`.
