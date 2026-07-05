# Business Flows: ADS (Affordability Discovery Service)

**Application:** `affordability-discovery-service`  
**Automation:** `pg2_settlements_automation`

---

## Core Flows

### Flow 1: Offer discovery / search

**Steps:** Build discovery request → search offers → assert offer list / eligibility.

**Test area:** `discoveryService/ApiNormalTestCase/`, `offerDetails/`

### Flow 2: Unlock offer

**Steps:** Search → unlock → assert unlock status.

**Test area:** `UnlockApi`, `UnlockApiParamExceptionCases`

### Flow 3: Apply offer at checkout

**Steps:** Apply promo/offer → assert applied state / benefit text.

**Test area:** `ApplyParamExceptionCases`, `benefitText/`, `prepromotext/`

---

## Related services

- **APS** — plans service (separate app repo, shared automation repo)
- **ATS/AVS** — transaction/validation (see `aoa-automation-qa` skills)
