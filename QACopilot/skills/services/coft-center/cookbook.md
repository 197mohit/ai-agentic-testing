# Cookbook: COFT Center tests (`pgp_automation`)

**Application:** `coft-center` → `~/Downloads/BitBucket/Application/coft-center` (branch: `release`)  
**Automation:** default `pgp_automation` on branch **`CoftServiceMaster`** (not `sdlc_automation_branch`)  
**Sanity suite:** `testsuite/COFT-Sanity.xml` → Jenkins param `COFT-Sanity.xml`

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| PTS tests | `src/test/java/scripts/coft/pts/` |
| Theia COFT tests | `src/test/java/scripts/coft/theia/` |
| Saved-card COFT tests | `src/test/java/scripts/coft/savedCardService/` |
| API wrappers | `src/main/java/com/paytm/api/coft/` |
| Per-ticket suite | `testsuite/temp/<JIRA>.xml` |
| Regression sanity | `testsuite/COFT-Sanity.xml` (on `CoftServiceMaster`) |

---

## 2. Branch and suite rules

- Git automation base: **`CoftServiceMaster`** (`automation_base_branch` in `services.yaml`).
- Do not scaffold against `sdlc_automation_branch` for this service.
- Manual / regression Jenkins run when no ticket-specific suite:
  ```bash
  python main.py deploy PG-xxxx --service coft-center --suite COFT-Sanity.xml
  ```

---

## 3. Core test packages (COFT-Sanity.xml on CoftServiceMaster)

| Class | Area |
|-------|------|
| `scripts.coft.pts.FetchTokenDetailsTests` | PTS token fetch |
| `scripts.coft.pts.FetchPendingTokensTests` | Pending tokens |
| `scripts.coft.pts.MerchantOnboardingTest` | Merchant onboarding |
| `scripts.coft.pts.DeleteTridTest` | TRID cleanup |
| `scripts.coft.theia.PTCReqValidationTokenTavvTests` | Theia PTC + token |
| `scripts.coft.theia.TheiaRiskIntegrationTests` | Risk integration |
| `scripts.coft.pts.GenerateTokenDataUniqueIdTest` | Token data generation |

---

## 4. Key API / helper classes

- **Saved card COFT:** `com.paytm.api.coft.saveCard.SavedCardByUserId`, `SavedCardByMidCustId`, `DeleteCardByMidCustId`
- **Helpers:** `SavedCardHelpers` (card add/delete/TIN), `CoftHelper`
- **Theia:** `ProcessTxnV1Request`, `FetchBinDetail`, `FetchPaymentOptionV2`
- **PTS:** tests under `scripts.coft.pts.*`

See also `skills/services/savedcards/` for saved-card-specific patterns (overlapping domain).

---

## 5. VALIDATION CHECKLIST

- [ ] Automation git branch is `CoftServiceMaster`
- [ ] New tests under `scripts/coft/{pts,theia,savedCardService}/`
- [ ] COFT card constants from `PaymentDTO` (e.g. `VISA_COFT_CARD_NUMBER`)
- [ ] JWT uses `LocalConfig.VALID_VAULT_JWT_KEY` for vault APIs
- [ ] FF4J: `enable()` then `redisHelper.delete("FF4J_FEATURE_...")` to bust cache
- [ ] Ticket suite in `testsuite/temp/`; sanity regression uses `COFT-Sanity.xml`
