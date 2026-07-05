# Business Flows: Settlement (PG2)

**Application:** `pgsettlement-biz` (+ `pgsettlement-core`, `pgsettlement-gateway`)  
**Automation:** `pg2_settlements_automation`

---

## Core Flows

### Flow 1: Real-time settlement consult + withdraw

**APIs:** `Consult`, `CreateAndWithdrawSettlementService`, `QueryByRequestID`  
**Test area:** `SettlementsPG2/online/`, `realtimesettlements/`

### Flow 2: Settlement freeze / account query

**APIs:** `SettleFreezeService`, `QueryAccountInfo`, `BwBalanceDetails`

### Flow 3: DTO / Kafka validation

**Tests:** `dtoValidation.java` — assert retry topic and response shape.

---

## Related repos

When Jira mentions settlement core or gateway logic, also check:
- `~/Downloads/BitBucket/Application/pgsettlement-core`
- `~/Downloads/BitBucket/Application/pgsettlement-gateway`
