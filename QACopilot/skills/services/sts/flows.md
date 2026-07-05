# Business Flows: STS (Settlement Transfer Service)

**Automation:** `pg2_settlements_automation`  
**Application repo:** TBD

---

## Core Flows

### Flow 1: Fund transfer

**API:** `FundTransfer` — `/sts-biz/` endpoints

### Flow 2: Bank callback (Axis / PPBL)

**APIs:** `CallBack`, `CallBackAxis`

### Flow 3: Routing / priority rules

**APIs:** `RoutingService`, `addPriorityRuleMapping`, `deletePriorityRuleMapping`

### Flow 4: Redis / notification cache clear

**APIs:** `ClearStsRedisCacheService`, `DeleteStsNotificationMerchantPreferenceRedisCache`
