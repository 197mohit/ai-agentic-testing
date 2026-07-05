# Cookbook: promo-web tests (`promotions-client`)

**Audience:** LLM or human adding API client wrappers / tests for promo-web (storefront, widget, admin clients).

**Automation repo:** `promotions-client` (Java 21) — request models and HTTP client layer.

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Request models | `src/main/java/com/paytm/promotions/model/` |
| Request registry | `com.paytm.promotions.requestList.PromotionsRequestList` |
| Service URIs | `com.paytm.promotions.model.uri.ServiceUri` |
| Tests (when added) | `src/test/java/` |

Full E2E suites often live in `promotions-automation-suite`; this repo holds **client DTOs and request builders**.

---

## 2. Patterns

- Use typed request classes under `model/type/` (widget, promolookup, prime, etc.).
- `PromotionsRequestList` enumerates callable APIs — prefer existing entries over new raw URLs.
- Hostnames for staging are defined in `ServiceUri` (storefront, widget-admin, widget-serv).

---

## 3. VALIDATION CHECKLIST

- [ ] Request class matches the service endpoint package (`widgetServ`, `widgetAdmin`, `promolookup`, …)
- [ ] Do not import pgp_automation or TestNG base from promotions-automation-suite unless test module depends on it
- [ ] Suite XML under `suiteXmls/temp/` if running via Maven `-DsuiteXmlFile`
