# Cookbook: ATS tests (`aoa-automation-qa`)

**Service:** Affordability Transaction Service (ATS)  
**Application repo:** `~/Downloads/BitBucket/Application/affordability-transaction-service` (branch: `release`)  
**Automation:** `aoa-automation-qa` (Java 11)

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Tests | `src/test/java/com/affordability/transaction/` |
| Smoke | `com/affordability/smoke/ATSSmoke.java` |
| API builders | `src/main/java/com/paytm/apirequestbuilders/emi/` |
| Base API | `com/paytm/apirequestbuilders/emi/BaseApi` (via helpers) |
| Suite XML | `testsuite/temp/<JIRA>.xml` |

K8s service: `affordability-transaction-service`.

---

## 2. Core patterns

- Order checkout (EMI, cardless EMI, ICB, deals, Bajaj Finserv, Samsung).
- Use `OrderCheckoutHelper`, `EmiPhase2Helper`, `ATSPostCheckoutHelper` — extend `BaseApi`.
- DB validation via `com.paytm.database.emi.*` helpers.
- Constants in `com.paytm.constants.emi.Constants` for service names.

---

## 3. VALIDATION CHECKLIST

- [ ] Test under `com.affordability.transaction.*`
- [ ] Use `*Helper` classes extending `BaseApi`, not raw RestAssured in new tests
- [ ] No pgp_automation imports
- [ ] Suite XML under `testsuite/temp/`
