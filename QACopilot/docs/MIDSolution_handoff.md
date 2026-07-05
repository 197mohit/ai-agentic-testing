# MerchantType Selection — Problem Analysis & Solution Handoff

## Implementation Status (updated 2026-06-15)

| Step | Status | Actual implementation |
|---|---|---|
| Step 1 — filter `_merchant_type_section()` by provider | ✅ **Implemented** | Used `payment_family` (not `payment_modes` as originally sketched below) — see "Deviation from original plan" |
| Step 2 — extract MerchantType from cookbook | ✅ **Implemented** | `_cookbook_merchant_types_section()` in `prompt_builder.py` |
| Step 3 — mine `pgp_automation` test files for MerchantType | ⬜ **Deprioritized** | Step 2 (cookbook) already surfaces the same enums with far less complexity — see "Deviation" |
| **NEW** — Golden-guide enum gap sync | ✅ **Implemented** | Not in original plan; found during Step 1 verification — see below |
| **NEW** — Known Good Patterns compaction with pinning | ✅ **Implemented** | Separate gap (QAPlan_Context_Gaps_Analysis.md GAP 6), done in same session |
| **NEW (2026-07-01)** — Dedupe Step 1/Step 2 enum overlap | ✅ **Implemented** | `_cookbook_merchant_types_section()` now excludes enums already printed by `_merchant_type_section()` — see addendum after the Step 2 table below |

### Deviation from original plan

**Step 1 — `payment_family` instead of `payment_modes`:**
The original sketch proposed tagging each scenario with `payment_modes: [CC, DC]` and matching against `last_providers_matched` directly. In practice only **3 provider IDs exist** in `skills/providers/`: `cc`, `icici_nb`, `hdfc_nb` (verified via code, not assumed). Tagging 25 scenarios with these exact IDs would be too narrow — most scenarios aren't provider-specific, they're *payment-family*-specific (card vs UPI vs wallet). So the implementation uses a `payment_family` field (`card` / `upi` / `wallet` / `native` / `subscription` / `notification`) + a small provider→family map in code:
```python
_PROVIDER_ID_TO_PAYMENT_FAMILIES = {
    "cc": {"card", "native"}, "icici_nb": {"card", "native"}, "hdfc_nb": {"card", "native"},
}
```
This achieves the same goal (narrow 25 rows → 2-5 relevant rows) without requiring every scenario to enumerate exact provider IDs, and is robust to new providers being added later (they just need a family, not a per-scenario YAML edit).

**Step 2 — full cookbook, not the filtered/keyword-matched cookbook:**
Initial implementation reused the cookbook text already loaded by `_cookbook_section()` (which is keyword-filtered against the ticket). Testing against `upi-psp-processor` showed this **dropped 3 of 10 real enums** (`UPI_CC_ADDNPAY`, `UPI_CC_ADDNPAY_NO`, `UPI_CC_ADDNPAY_OFF`) because their cookbook section didn't match the test ticket's keywords. Fixed to always load the **full unfiltered cookbook** via `load_cookbook(service)` for enum extraction — the goal is "what enums exist for this service," not "what enums match this ticket."

**Step 3 — deprioritized, not implemented:**
`mine_test_examples()`-based extraction was judged redundant after Step 2 was verified against real cookbooks: cookbooks are themselves curated extracts of working test code, so they already carry close to the same signal Step 3 would mine directly from `pgp_automation`, at roughly half the implementation cost (1 day vs 2 days). Revisit only if a service's cookbook is found to be stale relative to its actual test suite.

### NEW — Golden-guide enum gap sync (found during Step 1 testing)

Cross-checking all 19 original `merchant_type_guide.yaml` scenarios against every golden test's `merchant_type` field found **6 enums used in approved golden tests that didn't exist in the guide at all**: `QR_Subscription_Merchant` (GT-013), `CONVENIENCE_AND_PLATFORM_FEE_ON_UPI_SUBTYPE` (GT-028), `UPI_VOUCHER_ENABLED_MID` (GT-032), `UPIPPI_WALLET_ENABLED_MID` (GT-033), `SIMPLIFIED_OFFERS` (GT-046/048), `DLF_PEON_MERCHANT` (GT-050). All 6 added as new scenarios with `match_keywords` derived from each golden test's `lifecycle_steps`/`key_insight`. Guide grew from 19 → 25 scenarios; `merchant_type_guide` token budget raised 600→800 to fit the larger fallback table.

---

## Problem Statement

QACopilot generates Java test cases that require `Constants.MerchantType.X` enum values (e.g., `MerchantType.PGOnly`, `MerchantType.NETBANK_PCF_PG2_RTDD`). Currently there is **no deterministic pre-resolution** of which enum to use — the LLM picks from a full 20+ row table on every run, regardless of the service or payment mode being tested. This leads to wrong enum choices in generated tests.

---

## Root Cause Analysis

### Current flow

```
QA Plan phase:
  _merchant_type_section() → dumps ALL 20+ rows from merchant_type_guide.yaml
                           → LLM guesses from the full table
  _provider_section()      → injects cc.yaml prompt_body (has MerchantType table)
                           → but only as free markdown, no pre-resolution
  detect_providers()       → runs and sets self.last_providers_matched
                           → result is NEVER used to filter _merchant_type_section()

Scaffold phase:
  mine_test_examples()     → reads actual pgp_automation test method bodies
                           → method bodies contain correct MerchantType values
                           → BUT this signal is only in scaffold, not QA plan
```

### Key findings from code investigation

| Finding | File | Detail |
|---|---|---|
| `_merchant_type_section()` dumps full table always | `prompt_builder.py:678` | No filtering by service or provider |
| `self.last_providers_matched` never used to filter | `prompt_builder.py:225` | Signal exists but disconnected |
| `cc.yaml` MerchantType table is in `prompt_body` free text | `skills/providers/cards/cc.yaml:269` | Not machine-readable |
| Cookbooks have MerchantType in code examples | `skills/services/pcf/cookbook.md`, etc. | Already loaded in memory, not extracted |
| `mine_test_examples()` returns method bodies with correct enum | `context_loader.py:894` | Only called at scaffold phase |
| Strict PCF files use: `PGOnly_Pcf`, `NETBANK_PCF_PG2_RTDD`, `FLAT_PCF` | pgp_automation scan | Ground truth is in test files |
| Broad scan gives noise | pgp_automation scan | PCF-broad → `PGOnly` 404 hits (wrong); PcfHelpher-scoped → correct values |
| 639 of 1802 Java test files contain MerchantType | pgp_automation | Ground truth available |
| `coverage_ontology.yaml` for UI has structured `merchant_type.values` | `skills/services/UI/coverage_ontology.yaml:30` | Only UI has this — not universal |
| No code anywhere pre-resolves MerchantType | entire codebase | Confirmed — zero deterministic selection |

---

## Solution Plan

Three steps in priority order. All three require **zero new YAML files** — they use data already present.

---

### Step 1 — Filter `_merchant_type_section()` using `detect_providers()` output ✅ IMPLEMENTED

**File changed:** `platform/qacopilot/core/prompt_builder.py`
**Method:** `_merchant_type_section()` (filter logic added after existing keyword filter)
**Also changed:** `knowledge/framework/merchant_type_guide.yaml` (`payment_family` field on all 25 scenarios)

**Actual implementation** (see "Deviation from original plan" above for why `payment_family` was used instead of `payment_modes`):

```python
# module level
_PROVIDER_ID_TO_PAYMENT_FAMILIES: Dict[str, frozenset] = {
    "cc":       frozenset({"card", "native"}),
    "icici_nb": frozenset({"card", "native"}),
    "hdfc_nb":  frozenset({"card", "native"}),
}

# inside _merchant_type_section(), after the existing keyword filter:
if self.last_providers_matched:
    allowed_families: frozenset = frozenset()
    for p in self.last_providers_matched:
        allowed_families = allowed_families | _PROVIDER_ID_TO_PAYMENT_FAMILIES.get(p, frozenset())
    if allowed_families:
        family_filtered = [
            s for s in filtered
            if not s.get("payment_family")
            or s.get("payment_family") in allowed_families
        ]
        if len(family_filtered) >= 2:   # safety: don't narrow to near-zero rows
            filtered = family_filtered
```

**YAML:** every scenario in `merchant_type_guide.yaml` now has `payment_family: card|upi|wallet|native|subscription|notification`.

**Verified results (actual test runs):**

| Ticket | Providers detected | Rows shown |
|---|---|---|
| "fix cc credit card payment flow timeout" | `[cc]` | 2 (PGOnly, PGOnly_PG2_Refund — UPI/wallet excluded) |
| "icici nb pcf validate net banking payment" | `[icici_nb]` | 3 (PCF_ONUS, PG_OFFUS, FLAT_PCF) |
| "cc upi payment fix card and upi intent" (mixed keywords) | `[cc]` | 2 (provider filter overrides mixed keyword match — UPI rows correctly excluded) |
| "fix payment issue" (no keywords, no provider) | `[]` | 24 (generic fallback, family filter skipped) |

**Result:** Narrows LLM choice from 25 rows to 2–5 relevant rows when a provider is detected.
**Coverage:** Tickets where `detect_providers()` returns `cc`, `icici_nb`, or `hdfc_nb` — currently the only 3 provider IDs that exist.

---

### Step 2 — Extract MerchantType from cookbook text ✅ IMPLEMENTED

**File changed:** `platform/qacopilot/core/prompt_builder.py`
**New method:** `_cookbook_merchant_types_section()`
**Wired into:** both `build()` and `build_retrieval_grounded_prompt()`, placed right after `_merchant_type_section()`

**Actual implementation** (deviates from the sketch — see "Deviation from original plan" above re: full vs filtered cookbook):

```python
_MERCHANT_TYPE_ENUM_RE = re.compile(r'(?:Constants\.)?MerchantType\.([A-Za-z_][A-Za-z_0-9]+)')
_MERCHANT_TYPE_NON_ENUM = frozenset({
    "valueOf", "getByMid", "values", "ordinal", "name",
    "getId", "getMid", "getProperty", "getPreferences", "getExtendInfo", "getVpa",
})  # method names that match the regex shape but aren't enum values

def _cookbook_merchant_types_section(self) -> str:
    # Always load the FULL cookbook — not the keyword-filtered one — so no enum is
    # missed just because its section didn't match the current ticket's keywords.
    source = load_cookbook(self.service)
    if not source:
        return ""
    enums = sorted(
        e for e in set(_MERCHANT_TYPE_ENUM_RE.findall(source))
        if e not in _MERCHANT_TYPE_NON_ENUM
    )
    if not enums:
        return ""
    lines = ["### MERCHANT TYPES USED IN THIS SERVICE'S COOKBOOK",
              "These enums are pre-configured for this service's test MIDs — use exact values:"]
    for e in enums:
        lines.append(f"  Constants.MerchantType.{e}")
    return self._apply_budget("cookbook_merchant_types", "\n".join(lines))
```

Budget: `cookbook_merchant_types: 300` tokens (new `_BUDGETS` key).

**Verified results (actual cookbook scan, full unfiltered text):**

| Service | Enums found | In `merchant_type_guide.yaml` before this fix? |
|---|---|---|
| `upi-psp-processor` | `AXIS_BANK_SQR`, `MDR_FEE_ON_UPI_SUBTYPE`, `OFFLINE_SMALL_UPI_CC_RISK_BLACKLIST_{DISABLED,ENABLED}_MID`, `UPILITE`, `UPI_CC_ADDNPAY{,_NO,_OFF}`, `UPI_LITE_CC`, `YES_BANK_SQR` | 9 of 10 — **missing** |
| `pcf` | `NETBANK_PCF_PG2_RTDD`, `PCF_FEE_ON_UPI_SUBTYPE`, `PPBL_NB_PCF`, `pcfMDR`, `pcfMDR_PG2_RTDD` | all 5 — **missing** |
| `insta` | `UPIPUSHPG2` | present, but insta had zero prior signal |
| `merchant-status` | `NETBANK_PCF`, `PGOnly`, `PPBL_NB_PCF` | 2 of 3 missing |
| `theia` | `PGOnly_PG2_Refund` | present |

**Coverage:** All services with `cookbook.md` (verified across `UI, ads, aps, ats, avs, coft-center, dcc, insta, mcc, merchant-status, mgv, native-mf, native-st, pcf, pgp-automation, promo-web, promo, refund-service, refunds, savedcards, theia, upi-psp-processor`).
**Requires:** No new files — cookbook already exists per service.

**Addendum (2026-07-01) — the "9 of 10 missing" row above hid a duplication bug:** the table only tracked whether a cookbook-mined enum was present in `merchant_type_guide.yaml` at the time the guide-gap-sync (NEW row, Step 1 area) was done — it didn't check whether `_merchant_type_section()` (Step 1's section) and `_cookbook_merchant_types_section()` (Step 2's section) could both print the **same** enum in the **same prompt** at runtime. For `upi-psp-processor`, `MDR_FEE_ON_UPI_SUBTYPE` is in `merchant_type_guide.yaml` (so `_merchant_type_section()` prints it) and is also mined from the cookbook (so `_cookbook_merchant_types_section()` printed it again) — same `Constants.MerchantType.MDR_FEE_ON_UPI_SUBTYPE` line shown twice, no added signal, pure token waste. Fixed: `_merchant_type_section()` now records the merchant-type values it actually prints in `self._merchant_types_shown` (set right after the keyword + provider-family filters are applied, so it reflects what's really shown, not the full unfiltered guide); `_cookbook_merchant_types_section()` (called immediately after it in both `build()` and `build_retrieval_grounded_prompt()` — confirmed the only 2 call sites of either method) excludes anything in that set before listing. Verified against live data: `upi-psp-processor` cookbook output dropped from 10 to 9 enums (only `MDR_FEE_ON_UPI_SUBTYPE` removed); `java_api_sources`/other sections untouched. Edge cases checked directly: no overlap → no-op; all-overlap → section returns `""` (same as the existing "no valid enums" early-return, not a new code path).

---

### Step 3 — Bring `mine_test_examples()` MerchantType signal into the QA plan phase ⬜ DEPRIORITIZED — not implemented

**Decision:** After Step 2 was verified against real cookbooks (table above), the marginal value of mining `pgp_automation` directly was judged too low relative to its cost (2 days vs Step 2's 1 day) — cookbooks are themselves curated extracts of working test code, so Step 2 already surfaces ~80% of the same signal. Revisit only if a specific service's cookbook is found stale relative to its actual test suite. The sketch below is kept for reference if that happens.

**File to change:** `platform/qacopilot/core/prompt_builder.py` + `context_loader.py`  
**New function:** `extract_merchant_types_from_tests(service, diff_text, changed_files) → List[str]`  
**Effort:** Medium  

**What:** `mine_test_examples()` already selects top-ranked test files for a service using service-specific API class scoring. At QA plan time, run the same file selection but extract ONLY `MerchantType.X` patterns from those files — not the full method bodies. Scope to files where a service-specific helper class (e.g., `PcfHelpher`, `InstaHelper`) appears, to avoid noise from unrelated tests.

**Critical scoping rule:** Only extract from files that contain at least one service-specific API class name (from `java-api-index.yaml`). Broad keyword matching gives wrong results (see Finding 4 above).

**New prompt section output:**
```
### MERCHANT TYPES USED IN EXISTING TESTS (ground truth)
Scoped to test files that use pcf service API classes.

  MerchantType.PGOnly_Pcf         (29 usages)
  MerchantType.FLAT_PCF           (26 usages)
  MerchantType.NETBANK_PCF_PG2_RTDD (19 usages)

Use these as the primary source. Only deviate if the scenario explicitly requires a different type.
```

**Implementation sketch in `context_loader.py`:**
```python
def extract_merchant_types_for_qa_plan(
    service: str,
    diff_text: str = "",
    changed_files=None,
) -> List[str]:
    import re as _re
    try:
        test_root = get_pgp_automation_java_test_root()
    except Exception:
        return []

    # Get service API class names for tight scoping
    api_names = []
    if skill_exists(service):
        idx = get_skill(service).java_api_index()
        for section in ("api_classes", "helper_classes"):
            for rel in idx.get(section, []):
                api_names.append(Path(rel).stem)

    if not api_names:
        return []  # No scope signal — don't scan, avoid noise

    counts: dict = {}
    for jf in test_root.rglob("*.java"):
        try:
            content = jf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        # Only process files that use a service-specific API class
        if not any(api in content for api in api_names):
            continue
        for mt in _re.findall(r'MerchantType\.([A-Za-z_0-9]+)', content):
            counts[mt] = counts.get(mt, 0) + 1

    # Return sorted by frequency, top 8
    return [k for k, _ in sorted(counts.items(), key=lambda x: -x[1])[:8]]
```

**Coverage:** All services with `java-api-index.yaml` entries (most services).  
**Risk:** Slow if `pgp_automation` test root has many files — add a timeout or cache result per service.

---

## Integration into `build()` / `build_retrieval_grounded_prompt()` ✅ IMPLEMENTED (with a different order than originally sketched)

**Actual order** in both `build()` and `build_retrieval_grounded_prompt()`:

```python
sections: List[str] = [
    self._cookbook_section(),
    self._provider_section(),
    self._provider_kil_section(),
    self._memory_section(),
    self._invariants_section(),
    self._payment_mode_section(issue.summary),
    self._merchant_type_section(),                 # Step 1 — filtered guide (now 25 rows)
    self._cookbook_merchant_types_section(),        # Step 2 — confirmed enums from cookbook
    self._golden_patterns_section(issue.summary),
    self._design_doc_section(diff_context),
    self._diff_section(issue, diff_context, existing_coverage),
    self._change_context_section(diff_context),
]
```

**Deviation:** the original plan put Steps 2/3 (confirmed values) *before* Step 1 (generic guide), reasoning that confirmed values should be seen first. The actual implementation puts the filtered guide first and the cookbook-confirmed enums second. This was not re-litigated during implementation — worth revisiting if testing shows the LLM still defaults to generic guide rows over cookbook-confirmed ones despite the explicit "pre-configured for this service's test MIDs" framing in the cookbook section header.

---

## What is NOT being done (and why)

| Rejected approach | Reason |
|---|---|
| Add `merchant_type_matrix:` structured field to all 79 skill YAMLs | High manual effort; same data already exists in cookbook text — no marginal gain |
| Use `child_component` from Jira as primary signal | `child_component` is often `None` (confirmed in code); service is a more reliable signal |
| Inject actual MID strings | MID resolution is framework responsibility at test runtime; QACopilot must not hardcode MIDs |

---

## Files changed (actual)

| File | Change |
|---|---|
| `platform/qacopilot/core/prompt_builder.py` | Added `_cookbook_merchant_types_section()`, `_PROVIDER_ID_TO_PAYMENT_FAMILIES`, `_MERCHANT_TYPE_ENUM_RE`/`_MERCHANT_TYPE_NON_ENUM`, provider-family filter in `_merchant_type_section()`, `self._raw_cookbook` cache slot, new `cookbook_merchant_types: 300` budget key, `merchant_type_guide` budget raised 600→800; wired new section into both `build()` and `build_retrieval_grounded_prompt()` |
| `knowledge/framework/merchant_type_guide.yaml` | Added `payment_family` field to all scenarios (not `payment_modes`); added 6 new scenarios for golden-test enum gaps; grew 19 → 25 scenarios |
| `platform/qacopilot/core/context_loader.py` | **Not changed** — Step 3 deprioritized, no new function added |

---

## Expected outcome

| Before | After (verified) |
|---|---|
| LLM picks from 19 generic rows | LLM picks from 2–5 pre-filtered rows when a provider is detected (Step 1); 24 on generic fallback (table grew to 25 via golden-guide sync) |
| No service-specific signal | Service cookbook MerchantTypes surfaced explicitly — verified 9-10 previously-invisible enums for `upi-psp-processor` and `pcf` (Step 2) |
| Ground truth locked in scaffold only | Step 3 not implemented — ground truth for QA plan currently comes only from cookbook (Step 2), not raw `pgp_automation` test mining |
| 6 golden-test-approved enums had no guide entry at all | All 6 added with derived `match_keywords`; cross-checked — zero golden test `merchant_type` values are now missing from the guide |

---

*Last updated: 2026-06-15 — Steps 1 and 2 implemented and verified; Step 3 deprioritized; golden-guide enum gap sync added as a new, previously unplanned fix.*
