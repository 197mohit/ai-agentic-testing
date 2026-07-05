# Cookbook: APS tests (`pg2_settlements_automation`)

**Service:** Affordability Plans Service (APS)  
**Application repo:** `~/Downloads/BitBucket/Application/affordability-plans-service` (branch: `release`)  
**Automation:** `pg2_settlements_automation/test-automation` (Java 8)

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Tests | `test-automation/src/test/java/com/scripts/Affordability/planService/` (and related) |
| Shared smoke | `com/scripts/Affordability/smoke/ADSAPSSmoke.java` |
| API layer | `com/paytm/pg2api/` |

K8s service name: `affordability-plans-service`.

---

## 2. Core patterns

- EMI / plan consultation and plan listing flows.
- Reuse pg2 `ApiRequest` subclasses and affordability test data patterns from ADS where applicable.
- Coordinate with ADS tests when flow spans discovery → plan selection.

---

## 3. VALIDATION CHECKLIST

- [ ] Test under `com.scripts.Affordability` package tree
- [ ] No pgp_automation symbols
- [ ] Suite XML under `test-automation/testsuites/temp/`
