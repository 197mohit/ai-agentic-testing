# Business Flows: ATS (Affordability Transaction Service)

**Application:** `affordability-transaction-service`  
**Automation:** `aoa-automation-qa` (branch: `EMI-QA-MASTER`)

---

## Core Flows

### Flow 1: EMI order checkout (online / offline)

**Tests:** `transaction/emi/OrderCheckoutOnline`, `OrderCheckoutOffline`  
**Helper:** `OrderCheckoutHelper`

### Flow 2: Cardless EMI (HDFC / ICICI)

**Tests:** `transaction/cardlessEmi/`  
**Helper:** `PaytmEMIHelper`

### Flow 3: Post-checkout block / order query

**Tests:** `AcerChanges/ATSPostCheckoutBlockTest`, `OrderQuery/AtsV2OrderQueryTest`  
**Helper:** `ATSPostCheckoutHelper`, `AtsV2OrderQuery`

### Flow 4: Refund / reversal checkout

**Helper:** `ReversalCheckoutHelper`

---

## Upstream / downstream

- **ADS/APS** — discovery and plans (pg2 automation)
- **AVS** — validation service (paired skill)
