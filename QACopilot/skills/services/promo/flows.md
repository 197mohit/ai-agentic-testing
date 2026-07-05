# Business Flows: Promo

**Service:** Promo / offers (Jira component: Promo)  
**Application repo:** TBD — not yet under `~/Downloads/BitBucket/Application/`  
**Automation:** `promotions-automation-suite`

---

## Core Flows

### Flow 1: Promo lookup / search (API)

**Steps:** Build lookup request → call promo search/grid API → assert offer list / promo id.

**Test area:** `promolookup/` (e.g. `PromoGrid`, `V2PromoGrid`, `PaymentOffersTest`)

**Priority:** P0

### Flow 2: Loyalty points debit / credit

**Steps:** Consult balance → debit/credit → passbook / refund API validation.

**Test area:** `LoyaltyPoints/`

**Priority:** P1

### Flow 3: Validate / apply promo (payment context)

**Steps:** Create cart/order context → apply promo → assert discount / promoStatus.

**Priority:** P0

---

## Existing test packages (reference)

- `com.paytm.promotionsAutomationSuite.promolookup`
- `com.paytm.promotionsAutomationSuite.LoyaltyPoints`
