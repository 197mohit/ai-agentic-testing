# Cookbook: AVS tests (`aoa-automation-qa`)

**Service:** Affordability Validation Service (AVS)  
**Application repo:** `~/Downloads/BitBucket/Application/affordability-validation-service` (branch: `release`)  
**Automation:** `aoa-automation-qa` (Java 11)

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Tests | `src/test/java/com/affordability/` (validation / discovery flows) |
| Smoke | `com/affordability/smoke/AVSSmoke.java` |
| Validation helpers | `com/paytm/apirequestbuilders/emi/ValidationServiceCommonHelper.java` |
| Discovery helpers | `OfferSearchHelper`, `OfferApplyHelper`, `OfferCheckoutHelper`, `UnlockOfferHelper` |
| Suite XML | `testsuite/temp/<JIRA>.xml` |

K8s service: `affordability-validation-service`.

---

## 2. Core patterns

- Validation runs before/after ATS checkout — offer search, apply, unlock, checkout validation.
- Use `ValidationServiceCommonHelper` for AVS-specific validation APIs.
- Pair with ATS tests when ticket spans full affordability journey.

---

## 3. VALIDATION CHECKLIST

- [ ] Use `ValidationServiceCommonHelper` or discovery helpers (not invented API clients)
- [ ] Constants from `com.paytm.constants.emi.Constants` for service names
- [ ] No pgp_automation imports
