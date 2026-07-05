# Cookbook: Settlement tests (`pg2_settlements_automation`)

**Service:** PG2 Settlement  
**Application repos** (branch: `release`):
- Primary diff clone: `~/Downloads/BitBucket/Application/pgsettlement-biz`
- Related: `pgsettlement-core`, `pgsettlement-gateway` (same component; diff separately if ticket touches them)

**Automation:** `pg2_settlements_automation/test-automation` (Java 8)

---

## 1. Where code lives

| Layer | Path |
|-------|------|
| Tests | `test-automation/src/test/java/com/scripts/SettlementsPG2/` |
| Real-time settlement APIs | `com/paytm/pg2api/realtimesettlements/` |
| Settlement biz APIs | `com/paytm/pg2api/settlement_biz/` |
| Suite XML | `test-automation/testsuites/temp/<JIRA>.xml` |

---

## 2. Core patterns

- Settlement consult → create/withdraw → query by request ID.
- DTO validation tests assert Kafka topic names (e.g. `pgsettlement_delay_retry_topic`).
- Use `PreReqClass` shared setup where existing tests do.
- Payment setup often via `pg2api/paymentAdapter/` or theia APIs before settlement assertions.

---

## 3. VALIDATION CHECKLIST

- [ ] Test under `com.scripts.SettlementsPG2.*`
- [ ] Use `com.paytm.pg2api.realtimesettlements.*` request classes
- [ ] No pgp_automation imports
- [ ] If ticket spans core/gateway, verify changes in sibling app repos manually
