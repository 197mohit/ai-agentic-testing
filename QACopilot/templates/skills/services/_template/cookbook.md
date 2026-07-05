# Cookbook: {SERVICE_NAME} tests (`pgp_automation`)

**Audience:** Anyone (human or LLM) adding TestNG tests for the `{SERVICE_NAME}` service.

**Read this before writing code.** Ticket text and high-level specs are not enough — they
often omit classpath details, JSON shapes, and base-class APIs.

---

## 1. Where code lives

- Tests: `pgp_automation/src/test/java/scripts/`
- Base: `com.paytm.base.test.PGPBaseTest`
- Service API wrapper: `com.paytm.api.{ServiceApiClass}`
- Do **not** assume types from the service repo exist on the `pgp_automation` test classpath.

---

## 2. Key API classes for this service

| Concern | Class | Package |
|---------|-------|---------|
| (fill in) | (fill in) | (fill in) |

---

## 3. Core test patterns

### Happy path

```java
// TODO: Add minimal happy-path example for this service
```

### Negative path

```java
// TODO: Add negative-case example (invalid input, error response)
```

---

## 4. Response JSON shapes

```
// TODO: Document actual JSON shape for this service's API responses
// Include field paths used in assertions (e.g., body.resultInfo.resultStatus)
```

---

## 5. Known correct setter / constructor signatures

```java
// TODO: List exact constructors and builder patterns for service-specific DTOs
```

---

## 6. Assertions and reporting style

- Prefer **AssertJ** `SoftAssertions` for multiple checks; call `assertAll()`.
- Logging: `com.paytm.framework.reporting.Reporter.report.info|warn|error(...)`

---

## 7. TestNG / DataProvider rules

- If the test method takes `Constants.MerchantType merchant`, supply a `@DataProvider`.
- If the suite lists the method without a provider, use a fixed merchant inside the test.

---

## 8. VALIDATION CHECKLIST

- [ ] Every test MUST have at least one assertion
- [ ] Assertions MUST reference actual response fields, not invented paths
- [ ] All DTO setters MUST use the exact method names shown in section 5
- [ ] NEVER use symbols from the forbidden-tokens.yaml list

---

## 9. Quick reference

| Concern | Types / packages |
|---------|-----------------|
| Base test | `com.paytm.base.test.PGPBaseTest`, `Label`, `userManager` |
| Order | `com.paytm.dto.OrderDTO`, `com.paytm.dto.OrderFactory` |
| Card data | `com.paytm.dto.PaymentDTO` (constants + setters) |
| PG txn status | `com.paytm.api.TxnStatus` |
| Payment UI | `com.paytm.pages.CheckoutPage`, `CashierPageFactory`, `CashierPage`, `ResponsePage` |

---

*Keep this file focused on compile-safe patterns. For full framework narrative, see PROJECT_CONTEXT.md.*
