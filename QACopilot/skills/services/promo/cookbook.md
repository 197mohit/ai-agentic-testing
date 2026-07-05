# Cookbook: Promo tests (`promotions-automation-suite`)

**Audience:** LLM or human adding TestNG tests for the Promo / offers service.

**Automation repo:** `promotions-automation-suite` (Java 21). Tests extend `TestBase`.

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Tests | `src/test/java/com/paytm/promotionsAutomationSuite/` |
| Base class | `com.paytm.promotionsAutomationSuite.testBase.TestBase` |
| DB helpers | `utils/dbhelper/PromoDBHelper.java` |
| Suite XML | `suiteXmls/temp/<JIRA>.xml` |

Do **not** assume `pgp_automation` types (`PGPBaseTest`, `OrderFactory`) exist here.

---

## 2. Core patterns

- Extend `TestBase` for JWT, DB, Aerospike, and promotions client wiring.
- Use `PromoDBHelper` / shard helpers for promo DB assertions.
- Promo lookup tests live under `promotionsAutomationSuite/promolookup/`.
- Loyalty points flows under `promotionsAutomationSuite/LoyaltyPoints/`.

---

## 3. Assertions

- Prefer explicit JSON field assertions on promo lookup / validate responses.
- Use `CompareValidateResponse` helpers when comparing validate API versions (V3/V4).

---

## 4. VALIDATION CHECKLIST

- [ ] Test extends `TestBase` (or documented suite base)
- [ ] JWT / auth setup matches the API under test (see `JWTUtils`)
- [ ] DB cleanup in `@AfterMethod` when tests mutate promo state
- [ ] Suite entry added under `suiteXmls/temp/` for Jenkins runs
