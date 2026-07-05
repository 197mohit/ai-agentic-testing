# Cookbook: STS tests (`pg2_settlements_automation`)

**Service:** Settlement Transfer Service (STS)  
**Application repo:** Not yet under `~/Downloads/BitBucket/Application/` — add when available.  
**Automation:** `pg2_settlements_automation/test-automation` (Java 8)

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Tests | `test-automation/src/test/java/com/scripts/STSPG2/` |
| STS APIs | `com/paytm/pg2api/sts/` |
| Runtime path prefix | `/sts-biz/` (see `CallBack`, `FundTransfer`) |

---

## 2. Core patterns

- Fund transfer, routing, priority rule mapping, callback handling (Axis / PPBL).
- Extend existing STSPG2 test classes for routing and notification flows.
- Use `ApiRequest` subclasses under `com.paytm.pg2api.sts`.

---

## 3. VALIDATION CHECKLIST

- [ ] Test under `com.scripts.STSPG2.*`
- [ ] API classes from `com.paytm.pg2api.sts.*`
- [ ] No pgp_automation imports
