# Cookbook: ADS tests (`pg2_settlements_automation`)

**Service:** Affordability Discovery Service (ADS)  
**Application repo:** `~/Downloads/BitBucket/Application/affordability-discovery-service` (branch: `release`)  
**Automation:** `pg2_settlements_automation/test-automation` (Java 8)

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Tests | `test-automation/src/test/java/com/scripts/Affordability/discoveryService/` |
| API wrappers | `test-automation/src/main/java/com/paytm/pg2api/` |
| Base request | `com.paytm.core` (`ApiRequest`, `Reporter`) |
| Suite XML | `test-automation/testsuites/temp/<JIRA>.xml` |

K8s service name: `affordability-discovery-service` (see aoa/pg2 constants).

---

## 2. Core patterns

- Discovery flows: offer search, unlock, apply, offer details, offer checkout.
- Tests grouped under `discoveryService/` (e.g. `ApiNormalTestCase/UnlockApi`, `offerDetails/`).
- Use existing `ApiRequest` subclasses — do not invent new HTTP clients.
- DB / Kafka assertions via pg2 test-automation helpers and `Reporter`.

---

## 3. VALIDATION CHECKLIST

- [ ] Test class under `com.scripts.Affordability.discoveryService.*`
- [ ] Use pg2 `ApiRequest` pattern (extends `ApiRequest`, implement path + payload)
- [ ] No pgp_automation imports (`PGPBaseTest`, `OrderFactory`, `TxnStatus`)
- [ ] Suite XML path relative to `test-automation/testsuites/`
