# Business Flows: AVS (Affordability Validation Service)

**Application:** `affordability-validation-service`  
**Automation:** `aoa-automation-qa`

---

## Core Flows

### Flow 1: Offer search + apply + checkout validation

**Helpers:** `OfferSearchHelper`, `OfferApplyHelper`, `OfferCheckoutHelper`  
**Test data:** `com.paytm.testdata.affordability.discovery.*`

### Flow 2: Unlock offer

**Helper:** `UnlockOfferHelper`

### Flow 3: Validation service common checks

**Helper:** `ValidationServiceCommonHelper`

### Flow 4: Smoke

**Reference:** `AVSSmoke.java`

---

## Related

- **ATS** — transaction checkout after validation passes
- **ADS** — discovery in pg2 automation (overlapping domain)
