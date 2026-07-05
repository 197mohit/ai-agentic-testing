# Business Flows: APS (Affordability Plans Service)

**Application:** `affordability-plans-service`  
**Automation:** `pg2_settlements_automation`

---

## Core Flows

### Flow 1: EMI plan fetch / consult

**Steps:** Request plans for SKU/merchant → assert plan list, tenure, interest.

### Flow 2: Plan mapping / bank details integration

**Test area:** `discoveryService/apsMapping/` (cross-service with ADS)

### Flow 3: Smoke regression

**Reference:** `ADSAPSSmoke.java`

---

## Related

- **ADS** — offer discovery upstream
- **ATS** — order checkout after plan selection (`aoa-automation-qa`)
