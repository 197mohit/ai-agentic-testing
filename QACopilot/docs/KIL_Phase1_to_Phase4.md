# QACopilot — Knowledge Intelligence Layer
## Phase 1 → Phase 9 Complete Reference

**Purpose:** Reduce LLM hallucination in test generation by injecting structured knowledge — framework APIs, golden test patterns, behavioral intent, and domain rules — directly into QA plan and scaffold prompts.

> **2026-06-29 update:** The embedding model was migrated `all-MiniLM-L6-v2` (384-dim) →
> `jinaai/jina-embeddings-v2-base-code` (768-dim) — see `new_doc/Semantic_RAG_QACopilot_Integration_Plan.md`.
> This required a full ES index recreate (dims can't be resized in-place), which wiped all 5
> indices, including everything in this doc that lives in ES. Disk files under `knowledge/`
> were never touched. Three separate restoration commands were needed (a regular
> `skill reindex --all` does **not** cover any of these — found by checking live ES counts
> against this doc's documented numbers, not assumed intact):
> - `skill index-framework` — re-indexed existing `knowledge/framework/*.yaml` (no re-scan
>   needed, source YAMLs untouched) → 1433 chunks restored, matches Phase 1's original count exactly
> - `skill index-golden-tests` — re-indexed Phase 3's approved golden tests → 28 chunks
>   (`run_id=golden_v1`), 1 pre-existing method-not-found skip (unrelated to this migration)
> - `knowledge build-coverage` — rebuilt `knowledge/coverage/*.yaml` from business invariants
>   and re-indexed → 32/31/1/0 (total/covered/partial/missing), identical to Phase 7's
>   documented state
>
> `coverage_graph` now also holds 126 separate "auto-discovered" scenario nodes from an
> unrelated session (flows.md LLM-extraction for 3 services, no overlap with the 32
> business-invariant nodes above — different `node_id` scheme, both coexist in the same index).
> Current ES counts are in the "ES Index State" section below.

---

## Architecture Overview

```
pgp_automation Java source
        ↓
Phase 1 — Framework Intelligence    → knowledge/framework/*.yaml     → ES: java_api_chunks
        ↓
Phase 2 — Test Scorer               → knowledge/golden_tests/         → top 50 candidates
        ↓
Phase 3 — Human Review UI           → candidates approved             → ES: example_testcases
        ↓
Phase 4 — Behavioral Extraction     → knowledge/golden_tests/behavioral/GT-*.yaml
        ↓
Phase 5 — Provider Intelligence     → skills/providers/netbanking/icici_nb.yaml (S2S ESN quirk)
        ↓
Phase 6 — Provider Intelligence KIL → knowledge/providers/*.yaml (7 files, match_keywords auto-discovery)
        ↓                              → _provider_kil_section() in prompt_builder.py (400 tok budget)
Phase 4b — Business Knowledge YAMLs → knowledge/business/**/*.yaml (32 invariants)
        ↓
Phase 7 — Coverage Ontology         → knowledge/coverage/ontology.yaml + gaps.yaml + scenario_matrix.yaml
        ↓
Phase 8 — Retrieval Routing Refactor → assemble_for_phase() in context_assembler.py
        ↓
Phase 9 — QA Plan Reasoning Chain   → REASONING block in _OUTPUT_FORMAT Section 5
        ↓
QA Plan Prompt (prompt_builder.py)  → GAP 1–10 injected automatically + 6-field reasoning before test cases
```

---

## Directory Layout

```
QACopilot/
├── knowledge/
│   ├── framework/
│   │   ├── api_surface.yaml          ← 865 classes, priority classes fully extracted
│   │   ├── constants_map.yaml        ← 34 enums (MerchantType, TXNSTATUS, PayMode...)
│   │   ├── compile_traps.yaml        ← 15 known compile error patterns
│   │   ├── assertion_patterns.yaml   ← 7 standard assertion patterns
│   │   ├── test_architecture.yaml    ← inheritance chain, TestNG lifecycle
│   │   └── merchant_type_guide.yaml  ← 19 scenario → MerchantType mappings (GAP 3)
│   ├── providers/
│   │   ├── icici.yaml                ← S2S ESN, QC vs S2S, ResponsePage vs TxnStatus constants
│   │   ├── hdfc.yaml                 ← validateGatewayName + validateBankName both mandatory
│   │   ├── axis.yaml                 ← dual-validation (ProcessTxnV1 + ResponsePage)
│   │   ├── ptybli.yaml               ← externalSerialNo reuse, convenienceFeeValidation=MATCH
│   │   ├── bajaj_finserv.yaml        ← CVV=null, child browser window for OTP
│   │   ├── punjab_national_bank.yaml ← REMITTER_BANK_NAME mandatory, GATEWAYNAME=PTYBLI
│   │   └── amex.yaml                 ← raw card for tenure, COFT token for payment
│   ├── business/
│   │   ├── payment_modes/
│   │   │   ├── card_acquiring.yaml   ← 10 CC/DC invariants (P0: STATUS, TXNID, CHECKSUM, GATEWAY, BANK)
│   │   │   ├── net_banking.yaml      ← 6 NB invariants (P0: executeUntilNotPending mandatory)
│   │   │   └── upi.yaml              ← 7 UPI invariants (P0: poll mandatory, dual-validation for collect)
│   │   ├── post_transaction/
│   │   │   └── refund_rules.yaml     ← 4 refund invariants (P0: both initiate+getStatus mandatory)
│   │   └── special_flows/
│   │       └── callback_semantics.yaml ← 5 callback invariants (P0: ESN=ORDERID, UDF_1=orderId)
│   ├── coverage/
│   │   ├── ontology.yaml             ← 32 scenarios, 31 covered, 1 partial (CB-INV-005)
│   │   ├── gaps.yaml                 ← CB-INV-005 (QC callback) — remaining P0 gap
│   │   └── scenario_matrix.yaml      ← provider × paymode × lifecycle matrix
│   └── golden_tests/
│       ├── candidates_top50.yaml     ← 51 candidates (24 approved including rank 51)
│       ├── score_report.yaml         ← full 3697-method scored list
│       └── behavioral/
│           ├── GT-005.yaml
│           ├── GT-006.yaml
│           └── ... (23 files total, including GT-051 callback_semantics)
└── platform/
    └── tools/knowledge/
        ├── scan_framework.py
        ├── score_tests.py
        └── extract_behavioral.py
```

---

## Phase 1 — Framework Intelligence

**Goal:** Give LLM the exact API surface of pgp_automation + autumn framework to eliminate hallucinated method names.

**What it scans:**
- `pgp_automation/src/main/java/` — framework utility classes
- `autumn/` — base test classes, lifecycle annotations
- Priority classes (from `context_loader._JAVA_API_FILES`) — fully extracted, no method cap
- All other classes — capped at 40 methods each

**Output files:**

| File | Content |
|---|---|
| `knowledge/framework/api_surface.yaml` | 865 classes, method signatures |
| `knowledge/framework/constants_map.yaml` | 34 enums with all values |
| `knowledge/framework/compile_traps.yaml` | 15 compile error patterns |
| `knowledge/framework/assertion_patterns.yaml` | 7 assertion patterns |
| `knowledge/framework/test_architecture.yaml` | TestNG lifecycle + inheritance |

**ES index:** `qacopilot.java_api_chunks` (9421 chunks total as of 2026-07-05, 768-dim embeddings — includes Phase 1 framework chunks + pg2/aoa services indexed 2026-07-05)

### Commands

```bash
# Full scan + ES index (run when framework source changes)
python main.py skill scan-framework

# Scan only — write YAMLs, skip ES indexing (ES not running)
python main.py skill scan-framework --no-index

# Custom pgp_automation path
python main.py skill scan-framework --pgp-root /path/to/pgp_automation

# Index existing YAMLs into ES (scan already done, ES was down)
python main.py skill index-framework
```

**When to re-run:** When autumn or pgp_automation framework source changes — new utility class added, method signatures changed.

---

## Phase 2 — Test Scorer

**Goal:** Score all 3697 stable test methods across 7 quality dimensions, select top 50 candidates for human review.

**Input:**
- `testsuite/Passed_Suites/*.xml` — 40 XMLs, 4295 stable methods (primary stability signal)
- `testsuite/smoke_suite/**/*.xml` — P0 bonus (+3)
- `src/test/java/scripts/**/*.java` — quality scoring

**7 Scoring Dimensions:**

| Dimension | Max | Signal |
|---|---|---|
| Business Depth | 5 | Lifecycle steps, failure handling, PENDING state |
| Assertion Quality | 5 | Field-level assertions, SoftAssertions, assertAll() |
| Provider Coverage | 3 | HDFC/ICICI/AXIS named, field assertions |
| Callback Validation | 3 | BankResponseService, ESN mapping |
| Refund Coverage | 2 | Both initiate + getRefundStatus present |
| Maintainability | 3 | MerchantType enum used, no Thread.sleep, no hardcoded MIDs |
| Location Bonus | 3 | Passed_Suites (+2), smoke suite (+3) |

**Total max score: 24**

**Output files:**
- `knowledge/golden_tests/candidates_top50.yaml` — top 50 with diversity constraint (max 6 per domain)
- `knowledge/golden_tests/score_report.yaml` — all 3697 scored methods

**Score distribution:**
```
High   (≥16):  149 methods
Medium (10-15): 946 methods
Low    (<10): 2602 methods
Total scored:  3697
```

### Commands

```bash
# Score all tests, write top 50
python main.py skill score-tests

# Score and write custom top N
python main.py skill score-tests --top 100

# Custom pgp_automation path
python main.py skill score-tests --pgp-root /path/to/pgp_automation
```

**When to re-run:** Quarterly, or when new test files are added to pgp_automation.

---

## Phase 3 — Human Review UI + ES Indexing

**Goal:** Human QA engineer reviews top 50 candidates, approves ≥20. Approved tests are indexed into ES as golden test examples.

### Step 1 — Human Review

**URL:** `http://localhost:5173/ui/knowledge`

**Process:**
1. **(Since 2026-06-29) Enter your name/email at the top of the page first** — persisted in
   browser localStorage, only needed once. Approve/Reject/Skip buttons are disabled until this
   is filled in.
2. Each card shows: class/method, domain, score breakdown (7 bars), scoring notes
3. Click Approve / Reject / Skip
4. Reason field is **optional** (verified in code — `GoldenTestReview.tsx` labels it
   "Reason (optional)"; no validation blocks an empty reason on any decision). An earlier version
   of this doc said reason was mandatory for rejections — that was never actually enforced.
5. Progress bar shows approved count — "Ready for Phase 4 ✓" appears at 20+

**Since 2026-06-29:** every approve/reject/skip action is also auto-logged to
`knowledge/golden_tests/review_log.yaml` (`golden_id`, `class`, `method`, `notes`, `reviewed_by`,
`reviewed_at`) — no manual step needed. See `docs/GoldenTest_Update_Guide.md` for the full audit
trail design.

**Current state:** 24/50 approved (threshold met)

### Step 2 — Index Approved Tests into ES

After review is complete, run:

```bash
# Index all approved candidates into ES
python main.py skill index-golden-tests
```

**What it does:**
- Reads `review_status: approved` entries from `candidates_top50.yaml`
- Finds Java method body from pgp_automation source
- Handles `"(all methods)"` — indexes every @Test in that class
- Indexes into `qacopilot.example_testcases` with `run_id=golden_v1`, `compile_success_weight=1.0`

**Current ES state (2026-06-29, post Jina migration + restore):**
```
qacopilot.example_testcases  →  12770 total chunks (768-dim)
                                  28 with run_id=golden_v1 (golden tests)
```

**Verify in ES:**
```bash
curl "http://localhost:9200/qacopilot.example_testcases/_count?q=run_id:golden_v1"
```

### Notes on YAML data fixes

Two class path errors were corrected in `candidates_top50.yaml` during Phase 3:

| Rank | Wrong class | Correct class |
|---|---|---|
| 5 | `scripts.EMI` | `scripts.Native.checkoutjs.CheckoutJsTests` |
| 13 | `scripts.Native.subscription.NativeProcessSubscription` | `scripts.UpiQrFlow` |

**Known skips (unfixable):**
- Rank 4: method prefixed with `x` in Java (disabled test) — cannot be indexed
- Rank 46 method name corrected from `...COFTOfHDFCCard` → `...COFTOfSameCard`

---

## Phase 4 — Behavioral Extraction

**Goal:** For each approved golden test, extract semantic intent (not Java code) as a structured YAML. These YAMLs are then injected into QA plan prompts as reference patterns.

**Output per file (`knowledge/golden_tests/behavioral/GT-XXX.yaml`):**

```yaml
golden_id: GT-005
rank: 5
class: scripts.Native.checkoutjs.CheckoutJsTests
method: ValidateSuccessTxnUsingCC
domain: EMI
scenario_type: positive
lifecycle_steps:
  - "Initialize transaction using InitTxnDTO with NATIVE_HYBRID merchant type"
  - "Assert CheckoutJS V5 FPO callback fired before payment"
  - "Select CC via CashierPage, submit payment"
  - "Assert full response field set via ResponsePage"
mandatory_assertions:
  - "STATUS == TXN_SUCCESS"
  - "bankTxnId — NON_EMPTY"
  - "gatewayName — HDFC"
  - "checkSum validated"
api_classes_used:
  - InitTxnDTO
  - TxnStatus
  - SoftAssertions
providers:
  - HDFC
merchant_type: NATIVE_HYBRID
key_insight: "FPO callback must be asserted before payment proceeds — silent integration contract"
extracted_on: "2026-06-06"
```

**Current state:** 22 behavioral YAMLs extracted (23 approved − 1 disabled/x-prefixed test)

### Commands

```bash
# Extract behavioral YAMLs for all approved candidates
python main.py knowledge extract-behavioral --all-approved

# Extract for all, with specific LLM
python main.py knowledge extract-behavioral --all-approved --llm claude

# Re-extract a single candidate (e.g. rank 5)
python main.py knowledge extract-behavioral --rank 5

# Force overwrite existing YAML
python main.py knowledge extract-behavioral --rank 5 --force

# Re-extract all (e.g. after source code changes)
python main.py knowledge extract-behavioral --all-approved --force
```

**When to re-run:**
- New candidates approved in review UI → run `--all-approved --force`
- Java source of a golden test changed → run `--rank N --force` for that rank
- LLM output quality was poor for a specific rank → `--rank N --force`

---

## QA Plan Prompt Gaps Fixed (GAP 1, 3, 5, 6, 7, 8)

These fixes are in `platform/qacopilot/core/prompt_builder.py` and activate automatically on every QA plan run. No command needed.

### GAP 1 — Golden Test Behavioral Patterns

**What:** Injects top 2 behavioral YAMLs matched by domain keywords against the issue summary.

**Matching:**
```
Issue mentions "upi", "intent", "vpa"   → inject UPI golden patterns (GT-016, GT-017)
Issue mentions "emi", "bajaj"           → inject EMI golden patterns (GT-005, GT-006)
Issue mentions "refund"                 → inject Refund patterns (GT-038, GT-039)
Issue mentions "promo", "cashback"      → inject Promo patterns (GT-009, GT-031)
```

**Budget:** 800 tokens. Included: lifecycle steps, mandatory assertions, key insight, merchant type.

### GAP 3 — MerchantType Guidance

**What:** Injects `knowledge/framework/merchant_type_guide.yaml` as a compact scenario → MerchantType table.

**Sample output in prompt:**
```
### MERCHANT TYPE GUIDE
  CC/DC basic payment           → MerchantType.PGOnly
  CC/DC with refund flow        → MerchantType.PGOnly_PG2_Refund
  Native checkout (app/webview) → MerchantType.NATIVE_HYBRID
  UPI intent                    → MerchantType.UPI_INTENT
  EMI standard                  → MerchantType.EMI
  BajajFN EMI                   → MerchantType.BAJAJFN_MID
```

**Budget:** 200 tokens.

**To update guide:** Edit `knowledge/framework/merchant_type_guide.yaml` directly — changes reflect on next QA plan run.

### GAP 5 — Provider Detection Scoped to Production Files

**What:** Provider detection (which bank/gateway pack to load) now ignores:
- `issue_description` (removed — historical context causes false positives)
- Test Java files (`*Test.java`, `*Tests.java`, `/test/` paths)
- Config/XML files

Only matches against: `issue_summary` + production Java file diff hunks.

**Savings:** Up to 1200 tokens per false positive trigger eliminated.

**Correction (2026-07-01):** the above was the *intent*, and was true for `build_retrieval_grounded_prompt()`, but `build()` (the default, ES-OFF path) had a one-line ordering bug — `prompt_builder.py:288` called `detect_providers()` with `self._mine_changed` before that attribute was assigned (assignment was at the old `:300`, after the call). Since it was always `[]` at call time, `_prod_java_diff_corpus()` silently returned the **full, unscoped diff** — the prod-Java-only scoping described above was a no-op on this path. Fixed by moving the `self._mine_diff`/`self._mine_changed` assignment above the `detect_providers()` call (now `prompt_builder.py:285-300`), matching the order `build_retrieval_grounded_prompt()` already used. Verified directly: a diff touching only `FooTest.java` now correctly yields an empty `_prod_java_diff_corpus()` result (previously it leaked the test file's content into provider detection).

### GAP 6 — Memory Section: Known Good Patterns Stripped

**What:** `## Known Good Patterns` block removed from QA plan memory section. Scaffold-level code examples are noise during planning.

**Savings:** ~500–700 tokens per run. Known Bad Patterns (the useful part) now has full budget.

### GAP 7 — Existing Coverage Shows Method Names + Descriptions

**What:** Instead of just file paths, the coverage section now shows:
```
scripts.Refund:
  - successfulPGOnlyCCRefund    "Verify successful CC refund with whole number amount"
  - verifyRefundFailureOfFailedPGOnlyTxn  "Refund on failed txn → INVALID_REFUND_REQUEST"
```

LLM no longer suggests duplicate scenarios that already exist.

### GAP 8 — Valid API Symbol List in Output Format

**What:** `API Under Test:` field in QA plan output format now lists valid class names explicitly. Forbidden helpers listed (e.g. `executePaymentFlow`, `validateResponse`, `User.getCreditCard`).

---

## Full Pipeline — When to Run What

### First Time Setup (or after fresh clone)

```bash
cd /Users/mohitkhare/pg_automation/QACopilot

# 1. Start services
colima start
docker start qacopilot-kafka qacopilot-elasticsearch

# 2. Start orchestrator + workers + UI
nohup .venv/bin/python main.py serve > /tmp/qacopilot-orchestrator.log 2>&1 &
nohup .venv/bin/python main.py workers start > /tmp/qacopilot-workers.log 2>&1 &
cd frontend && nohup node node_modules/vite/bin/vite.js > /tmp/qacopilot-ui.log 2>&1 &
cd ..

# 3. Phase 1 — scan framework
python main.py skill scan-framework

# 4. Phase 2 — score tests
python main.py skill score-tests

# 5. Phase 3 — review UI
# Open http://localhost:5173/ui/knowledge and approve ≥20 candidates

# 6. Phase 3 — index approved tests
python main.py skill index-golden-tests

# 7. Phase 4 — extract behavioral YAMLs
python main.py knowledge extract-behavioral --all-approved --llm claude
```

### Quarterly Refresh (new tests added to pgp_automation)

```bash
# Re-score (generates new candidates_top50.yaml)
# BACKUP first — re-score overwrites candidates file
cp knowledge/golden_tests/candidates_top50.yaml \
   knowledge/golden_tests/candidates_top50_backup_$(date +%Y%m%d).yaml

python main.py skill score-tests

# Review new candidates at http://localhost:5173/ui/knowledge

# Re-index and re-extract
python main.py skill index-golden-tests
python main.py knowledge extract-behavioral --all-approved --force
```

### After Framework Source Changes (new utility class / changed API)

```bash
python main.py skill scan-framework        # re-scan + re-index java_api_chunks
```

### After Approving New Candidates in Review UI

```bash
python main.py skill index-golden-tests    # index new approved tests
python main.py knowledge extract-behavioral --all-approved --force  # regenerate all YAMLs
```

### Re-extract a Single Behavioral YAML (LLM quality was poor)

```bash
python main.py knowledge extract-behavioral --rank 16 --force
```

---

## Phase 5 — Provider Intelligence

**Goal:** Document provider-specific quirks and mandatory assertion rules that are non-obvious and a known source of test bugs.

### Decision: why `skills/providers/` and not `knowledge/providers/`

`skills/providers/` already exists and is injected into every prompt via `_provider_section()`. Creating a parallel `knowledge/providers/` layer would inject the same provider content twice. To avoid duplication, Phase 5 adds directly to the existing provider pack files.

`knowledge/providers/` will be revisited in Phase 8 (Retrieval Routing Refactor) when QA plan and scaffold phases use different context — at that point a lightweight knowledge layer for QA plan makes sense without duplication.

### What was added

**File:** `skills/providers/netbanking/icici_nb.yaml`

**S2S Callback ESN quirk** — new section added:

```
CRITICAL: S2S Callback — ORDERID = ESN, NOT orderId

For standard S2S callback (non-QC flow):
  ORDERID param = externalSerialNo (ESN) — the bank's serial number, NOT pgp orderId
  UDF_1 param   = orderId

This is a known test bug source. Confusing orderId with ESN causes callback validation failure.
```

| Flow | ORDERID value | UDF_1 value |
|---|---|---|
| S2S callback (standard) | `externalSerialNo` (ESN) | `orderId` |
| QC callback | `orderId` | `orderId` |

Also added to the assertion checklist in `icici_nb.yaml`:
```
- [ ] S2S callback (non-QC): ORDERID = externalSerialNo (ESN), NOT orderId — orderId goes in UDF_1
```

### What was NOT built (and why)

| What | Why skipped |
|---|---|
| `scan_providers.py` scanner tool | Behavioral YAMLs (curated, approved) are the right signal — not raw test file scan |
| `skills/providers/upi/axis_upi.yaml` | Would duplicate GT-016 via GAP 1 — AXIS UPI already covered |
| Prompt injection for `knowledge/providers/` | Deferred to Phase 8 (Retrieval Routing Refactor) |

### When to update provider packs

**For scaffold-level patterns** (code templates, constants, forbidden patterns):
→ Update the relevant file under `skills/providers/`

**For QA plan-level rules** (quirks, assertion obligations):
→ Update the relevant file under `knowledge/providers/`

Both layers coexist — `skills/providers/` is injected now, `knowledge/providers/` injected in Phase 8.

---

## Phase 6 — Provider Intelligence KIL Layer

**Goal:** Structured, machine-readable provider quirks and assertion obligations in `knowledge/providers/`. Separate from `skills/providers/` (which has code templates for scaffold).

### Files created

| File | Quirks | Key content | Source |
|---|---|---|---|
| `knowledge/providers/icici.yaml` | 4 | S2S ESN rule, QC vs S2S difference, ResponsePage vs TxnStatus constants, ICICINB bank name | architecture_doc + icici_nb.yaml |
| `knowledge/providers/hdfc.yaml` | 1 | Both validateGatewayName + validateBankName mandatory together | Refund.java + cc.yaml |
| `knowledge/providers/axis.yaml` | 2 | Dual-validation (ProcessTxnV1 + ResponsePage), AxisVPAs.validVpa | GT-016 |
| `knowledge/providers/ptybli.yaml` | 3 | externalSerialNo reuse for callback + UpiPspConsultFee, convenienceFeeValidation=MATCH, async refund=PENDING | GT-020, GT-029 |
| `knowledge/providers/bajaj_finserv.yaml` | 2 | CVV must be null, OTP opens child browser window (not inline) | GT-006, GT-008 |
| `knowledge/providers/punjab_national_bank.yaml` | 2 | REMITTER_BANK_NAME mandatory in TxnStatus, GATEWAYNAME=PTYBLI (not PNB) | GT-028 |
| `knowledge/providers/amex.yaml` | 1 | EMI tenure uses raw card; payment uses COFT token — different identifiers | GT-046 |

### YAML schema (consistent with `compile_traps.yaml` pattern)

```yaml
_meta:
  provider: ICICI
  description: ...
  payment_modes: [NB, CC]
  match_keywords: [icici, icicinb]   # ← REQUIRED — drives auto-discovery in _provider_kil_section()
  source: ...

quirks:
  - id: ICICI-Q-001
    title: S2S Callback ORDERID = ESN, not orderId
    rule: ...
    wrong: ...
    correct: ...
    flows: [S2S callback]
    priority: P0

mandatory_assertions:
  - flow: NB
    on: TxnStatus
    assertions:
      - validateGatewayName(Constants.Gateway.ICICI.toString())
      - validateBankName(Constants.Bank.ICICINB.toString())
```

### Data sources — no assumptions used

| Provider | Source |
|---|---|
| ICICI | architecture_doc + `skills/providers/netbanking/icici_nb.yaml` |
| HDFC | `pgp_automation/src/test/java/scripts/Refund.java` lines 95-96 + `skills/providers/cards/cc.yaml` |
| AXIS | `knowledge/golden_tests/behavioral/GT-016.yaml` |
| PTYBLI | `knowledge/golden_tests/behavioral/GT-020.yaml` + `GT-029.yaml` |
| BAJAJ_FINSERV | `knowledge/golden_tests/behavioral/GT-006.yaml` + `GT-008.yaml` |
| Punjab National Bank | `knowledge/golden_tests/behavioral/GT-028.yaml` |
| AMEX | `knowledge/golden_tests/behavioral/GT-046.yaml` (shallow — only 1 quirk confirmed) |

**Not created:** `ppsl.yaml` — PPSL callback rules already fully covered in `knowledge/business/special_flows/callback_semantics.yaml`. Creating it would duplicate CB-INV-001/002/003.

### What's done (2026-06-07)

- **Prompt injection** — ✅ DONE. `_provider_kil_section()` added to `prompt_builder.py`. Injects into QA plan prompt (both `build()` and `build_retrieval_grounded_prompt()` paths) after `_provider_section()`. Budget: 400 tokens. Injects P0 quirks + mandatory assertions for detected providers.
- **Auto-discovery** — ✅ No hardcoded map. Each YAML's `_meta.match_keywords` field drives detection. Adding a new provider = create YAML with `match_keywords` only — zero code change.
- **ES indexing** — still NOT indexed. `knowledge/providers/*.yaml` are disk-read only. ES indexing deferred — Phase 10+ if needed.
- **AXIS UPI pending poll** — architecture doc mentions this as a key AXIS insight but GT-016 does not confirm `executeUntilNotPending` for AXIS collect. Not documented until verified from actual test file.

### When to add a new provider

1. Create `knowledge/providers/<name>.yaml` using the schema above
2. Add `match_keywords: [keyword1, keyword2]` to the `_meta` section
3. Populate quirks and mandatory_assertions — sourced facts only, no invention
4. Add to this doc
5. **No code change needed** — `_provider_kil_section()` auto-discovers all `*.yaml` files in `knowledge/providers/`

---

## Phase 4b — Business Knowledge YAMLs

**Goal:** Payment domain rules as structured YAML — mandatory assertion obligations and known anti-patterns.

**Owner:** Derived from approved golden tests + assertion_patterns.yaml + provider quirks. No invention.

### Files created

| File | P0 | P1 | Total | Key rules |
|---|---|---|---|---|
| `knowledge/business/payment_modes/card_acquiring.yaml` | 6 | 4 | 10 | CHECKSUM mandatory, GATEWAY+BANK both required |
| `knowledge/business/payment_modes/net_banking.yaml` | 6 | 0 | 6 | executeUntilNotPending() mandatory for NB |
| `knowledge/business/payment_modes/upi.yaml` | 5 | 2 | 7 | poll mandatory, dual-validation for UPI collect |
| `knowledge/business/post_transaction/refund_rules.yaml` | 3 | 1 | 4 | both initiateRefundRequest + getRefundStatus required |
| `knowledge/business/special_flows/callback_semantics.yaml` | 5 | 0 | 5 | S2S: ORDERID=ESN, UDF_1=orderId, isIn(200,302,500) |

**Total: 32 invariants (19 P0, 13 P1)**

### YAML schema

```yaml
_meta:
  domain: card_acquiring
  source: GT-005 + GT-038 + knowledge/providers/hdfc.yaml

invariants:
  - id: CA-INV-001
    rule: "STATUS must equal TXN_SUCCESS"
    assert_method: validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
    priority: P0
    source: GT-005, GT-038, GT-039

test_obligations:
  to_claim_full_coverage:
    - "Assert STATUS + TXNID + BANKTXNID + CHECKSUM + GATEWAYNAME + BANKNAME"
  common_missing_assertions:
    - "CHECKSUM skipped — silent security gap"
```

---

## Phase 7 — Coverage Ontology Builder

**Goal:** Automated detection of what is tested vs what is missing across all 32 business invariants.

### Files created

| File | Purpose |
|---|---|
| `platform/tools/knowledge/build_coverage.py` | 3-step builder: domain match → keyword match → write YAMLs |
| `knowledge/coverage/ontology.yaml` | All 32 scenarios with coverage status |
| `knowledge/coverage/gaps.yaml` | Remaining gaps sorted by priority |
| `knowledge/coverage/scenario_matrix.yaml` | Provider × paymode × lifecycle grid |
| `platform/qacopilot/retrieval/coverage_graph.py` | Added `populate_from_ontology()` for ES indexing |

### Command

```bash
python main.py knowledge build-coverage
```

### How coverage is determined

**Step 1 — Domain match:** Behavioral YAML `domain` field maps to business invariant domain via `_BEHAVIORAL_DOMAIN_TO_BUSINESS`.

**Step 2 — Explicit `covers_business`:** Behavioral YAMLs can list exact invariant IDs they cover. Takes priority over domain match.

**Step 3 — Keyword match:** @Test descriptions from pgp_automation scanned for invariant rule keywords. Marks as `partial` if ≥2 keywords match.

### Current results

```
32 total scenarios
31 covered    ← domain match + covers_business field
 1 partial    ← CB-INV-005 (QC callback ORDERID=orderId — different flow)
 0 missing
 1 P0 gap     ← CB-INV-005
```

### What fixed CB-INV-001/002/003/004

| Invariant | Fixed by |
|---|---|
| CB-INV-001 (ESN=ORDERID) | GT-051 `covers_business` — `BankResponseServiceCoverageTest.testPPSLDirectResponse_CC` |
| CB-INV-002 (UDF_1=orderId) | GT-051 `covers_business` |
| CB-INV-003 (isIn 200,302,500) | GT-051 `covers_business` |
| CB-INV-004 (TxnStatus after callback) | GT-020, GT-028, GT-029 `covers_business` |

### What's still partial

**CB-INV-005** (QC callback `ORDERID = orderId`) — QC flow uses `QC=Y`, `FEDID`, `TOKEN` params. No existing golden test covers QC-specific callback. A test from `InstaproxyCorporateNBQCTests` would resolve this.

### Rank 51 — manually added golden test

`BankResponseServiceCoverageTest` was manually added to `candidates_top50.yaml` as rank 51:
- **Why:** Scorer missed it (shallow HTTP-only assertions) but architecturally critical for ESN contract
- **Source:** `Passed_Suites/instaproxy.xml` — human-validated stable test
- **Covers:** CB-INV-001, CB-INV-002, CB-INV-003

---

## Phase 9 — QA Plan Reasoning Chain

**Goal:** Force LLM to explicitly commit to domain, invariants, golden pattern, coverage gap, and provider quirk before generating test cases in Section 5.

**What was NOT done (and why):**
- `semantic_coverage_reasoning` Opus phase — registered in `llm-routing.yaml` but not used. Opus adds cost per ticket; diff_worker (Haiku) already provides Step 1 pre-analysis via `diff_summary`. Not needed now.
- Multi-step pipeline — would fragment context across LLM calls. All knowledge (cookbook, invariants, golden patterns, provider packs) must be visible at test-generation time. Single call preserves full context.

**What was implemented:**

**File:** `platform/qacopilot/agents/context_test_agent.py` — `_OUTPUT_FORMAT`

A 6-field `REASONING` block added inside Section 5, after `{TEST_COUNT_HINT}` and before `CRITICAL FORMAT RULES`:

```
**REASONING — fill this before writing test cases:**
- Domain:         [detect from diff + Jira — e.g. UPI collect / CC refund / Net Banking]
- P0 invariants:  [from ASSERTION OBLIGATIONS section if present above, else "not injected — infer from diff"]
- Golden pattern: [GT-ID from GOLDEN TEST PATTERNS section if present above, else "none matched"]
- Coverage gap:   [from EXISTING AUTOMATION COVERAGE if present above, else "coverage not scanned"]
- Provider quirk: [from RUNTIME PROVIDER PACKS section if present above, else "none detected"]
- Test count:     [N tests — X P0, Y P1]
```

**Why "if present" on each field:**
`ASSERTION OBLIGATIONS`, `GOLDEN TEST PATTERNS`, `EXISTING AUTOMATION COVERAGE`, and `RUNTIME PROVIDER PACKS` are all conditional sections — they only appear when keywords match or data exists. If the LLM is told to read from a section that isn't in the prompt, it hallucinates. The "if present" fallback handles all cases gracefully.

**Parser impact — zero. Verified:**
`test_parser.py` splits Section 5 body on `**Class:**`. The REASONING block has no `**Class:**` — it lands in the pre-split prefix and is filtered out. Test case parsing is unaffected.

**No new LLM calls. No architecture change. No new files.**

---

## GAP 2 — Payment Mode Assertion Strategy

**Goal:** Tell the LLM exactly which fields must be asserted for each payment mode. Prevents the most common QA plan failure — shallow assertions (STATUS only, missing BANKNAME/CHECKSUM/TXNID).

**File modified:** `platform/qacopilot/core/prompt_builder.py` — new `_payment_mode_section()` method

**How it works:**
- Detects payment mode from issue summary + diff keywords (`_PAYMODE_KEYWORD_MAP`)
- Reads matching files from `knowledge/business/payment_modes/` and `special_flows/`
- Injects only P0 invariants (most critical), compact format
- Budget: 600 tokens

**Sample output for a UPI ticket:**
```
### ASSERTION OBLIGATIONS (P0 mandatory for detected payment mode)
UPI:
  [UPI-INV-001] executeUntilNotPending() mandatory — UPI is async, never single execute()
    → txnStatus.executeUntilNotPending()
  [UPI-INV-002] STATUS must equal TXN_SUCCESS
  [UPI-INV-005] For UPI collect — validate ProcessTxnV1 AND ResponsePage (dual-validation)
```

**Keyword detection map:**

| File | Keywords that trigger it |
|---|---|
| `upi.yaml` | upi, intent, collect, vpa, npci, psp |
| `card_acquiring.yaml` | emi, credit card, debit card, cc, dc, bajaj |
| `net_banking.yaml` | net banking, netbanking, nb |
| `refund_rules.yaml` | refund, reversal, syncrefund |
| `callback_semantics.yaml` | callback, bankresponse, s2s, peon |

---

## GAP 10 — Regression Critical Flag on Coverage Gaps

**Goal:** When a P0 coverage gap appears in the QA plan prompt, flag it explicitly as `[REGRESSION_CRITICAL]` so the LLM prioritises it above other gaps.

**File modified:** `platform/qacopilot/agents/context_test_agent.py` — `_format_coverage_gaps()`

**Before:**
```
- [CRITICAL] callback_semantics: CB-INV-005 — QC callback ORDERID = orderId
```

**After:**
```
- [REGRESSION_CRITICAL] callback_semantics: CB-INV-005 — QC callback ORDERID = orderId
```

**Logic:** `CoverageNode.business_importance == "critical"` (mapped from `priority = P0` in `populate_from_ontology()`) → tag becomes `[REGRESSION_CRITICAL]`. All other importance levels unchanged.

---

## Phase 8 — Retrieval Routing Refactor

**Goal:** Phase-specific ES retrieval routing — QA plan and scaffold get different context. Also fixes 4 context drops that existed when ES was ON.

### Part 1 — Bug fix: 4 context drops in `build_retrieval_grounded_prompt()`

When ES was enabled, `build_retrieval_grounded_prompt()` was silently dropping 4 sections that `build()` (ES OFF path) correctly included:

| Section dropped | Fix |
|---|---|
| `_payment_mode_section()` (GAP 2) | Added to retrieval path sections list |
| `_merchant_type_section()` (GAP 3) | Added to retrieval path sections list |
| `_golden_patterns_section()` (GAP 1 KIL) | Added to retrieval path sections list |
| GAP 5 not applied — `issue_description` still in corpus | Applied `issue_description=""` + `_prod_java_diff_corpus()` |

**After fix:** ES ON and ES OFF paths produce identical section sets.

### Part 2 — `assemble_for_phase()` in `context_assembler.py`

New method added to `RetrievalContextAssembler`:

```python
assembler.assemble_for_phase(phase, query_text, compile_errors=None)
```

| Phase | Retrieves from ES | Skips | Reason |
|---|---|---|---|
| `qa_plan` | cookbook + provider + forbidden | java_api, examples | QA plan sections list never injects these — retrieving them wasted 2 ES queries |
| `scaffold` | all (delegates to `assemble()`) | nothing | scaffold needs all 3: cookbook, java_api, examples |
| `compile_repair` | all + compile_errors targeted | nothing | same as scaffold with error-targeted java_api lookup |

### Part 3 — Callers updated

| File | Before | After |
|---|---|---|
| `prompt_builder.py` | `assembler.assemble(query_text)` | `assembler.assemble_for_phase("qa_plan", query_text)` |
| `impl_prompt_prefix.py` | `assembler.assemble(query, compile_errors=...)` | `assembler.assemble_for_phase("scaffold"/"compile_repair", query, compile_errors=...)` |

### Context drop verification

All 11 checks passed before implementation:
- `_keyword_corpus` available before sections list ✅
- All 3 new sections are disk-read (no ES dependency) ✅
- Scaffold has file-based fallback for all 3 retrieval sections ✅
- QA plan never used java_api/example chunks — skipping retrieval = no output change ✅
- compile_repair compile_errors behaviour preserved ✅

---

## ES Index State (as of 2026-07-05 — verified live, post pg2/aoa incremental index)

```
Index                         Chunks   Notes
──────────────────────────────────────────────────────────────────────
qacopilot.java_api_chunks      9421    768-dim; +173 from pg2/aoa services (2026-07-05)
qacopilot.example_testcases   13548    768-dim; +778 examples from pg2/aoa (2026-07-05)
qacopilot.skill_chunks          933    768-dim; cookbook/compile_traps(27)/assertions(7)/
                                        architecture(9)/constants(35)/domain YAMLs(119)
qacopilot.coverage_graph        158    32 business-invariant (Phase 7) + 126 auto-discovered
                                        (separate, unrelated flows.md-extraction session)
qacopilot.repair_patterns         0    runtime-only, unchanged
```

> Phase 1 loose ends (repo clones, 6-service index, A/B eval): `docs/Phase1_Loose_Ends_2026-07-05.md`

**Prior state (2026-06-06), for reference:** 8608 / 8032 / 836 / 15 / 0. All ES data was wiped
and restored 2026-06-25–29 due to the 384→768 dim change (see the note at the top of this doc).
Dimension change aside, counts are higher mainly because of incremental indexing additions in
the same window (2 new service repos cloned, `promo`/`promo-web` — see
`new_doc/Semantic_RAG_QACopilot_Integration_Plan.md` Appendix C).

**Verify ES health:**
```bash
curl http://localhost:9200/_cat/indices/qacopilot*?v&h=index,docs.count
curl "http://localhost:9200/qacopilot.example_testcases/_count?q=run_id:golden_v1"
```

---

## Phase Roadmap

```
Phase 1 — Framework Intelligence     ✅ DONE  (scan-framework, index-framework)
Phase 2 — Test Scorer                ✅ DONE  (score-tests)
Phase 3 — Human Review UI            ✅ DONE  (24/50 approved, 28 indexed in ES as of 2026-06-29)
Phase 4 — Behavioral Extraction      ✅ DONE  (23 YAMLs incl. GT-051, GAP 1/3/4/5/9 wired in prompt)
Phase 4b — Business Knowledge YAMLs  ✅ DONE  (5 files, 32 invariants, 19 P0)
Phase 5 — Provider Intelligence      ✅ DONE  (ICICI S2S ESN quirk in icici_nb.yaml)
Phase 6 — Provider Intelligence KIL  ✅ DONE  (7 provider YAMLs + prompt injection via _provider_kil_section() — 2026-06-07)
Phase 7 — Coverage Ontology          ✅ DONE  (31/32 covered, CB-INV-005 partial — build-coverage CLI)
Phase 8 — Retrieval Routing Refactor ✅ DONE  (assemble_for_phase() + 4 context drops fixed in retrieval path)
Phase 9 — QA Plan Reasoning Chain    ✅ DONE  (6-field REASONING block in Section 5 of _OUTPUT_FORMAT)
Phase 10 — Learning Loop             ⏳ Gap draft queue
```

---

## QA Plan Gaps — Status

| Gap | What | Status |
|---|---|---|
| GAP 1 | Golden test behavioral patterns in QA plan | ✅ `_golden_patterns_section()` in `prompt_builder.py` |
| GAP 2 | Assertion strategy per payment mode | ✅ `_payment_mode_section()` in `prompt_builder.py` |
| GAP 3 | MerchantType guidance | ✅ `_merchant_type_section()` in `prompt_builder.py` |
| GAP 4 | Method naming hint (auto-updates from golden tests) | ✅ One line added to `_golden_patterns_section()` |
| GAP 5 | Provider detection scoped to prod Java diff only | ✅ `_prod_java_diff_corpus()` applied in both — but `build()` had an ordering bug that made it a no-op until fixed 2026-07-01 (see GAP 5 section above) |
| GAP 6 | Known Good Patterns stripped from QA plan memory | ✅ `_memory_section()` regex strip |
| GAP 7 | Existing coverage shows method names + descriptions | ✅ `_extract_test_descriptions()` in `context_test_agent.py` |
| GAP 8 | Valid API symbol list in output format | ✅ `_OUTPUT_FORMAT` updated |
| GAP 9 | Test Java file hunks stripped from diff | ✅ `_strip_test_java_hunks()` in `prompt_builder.py` |
| GAP 10 | Regression critical flag on P0 coverage gaps | ✅ `[REGRESSION_CRITICAL]` tag in `_format_coverage_gaps()` |

**All 10 QA plan gaps implemented. Both ES ON and ES OFF prompt paths are now identical.**

**Remaining for Phase 10+:**
- `knowledge/providers/*.yaml` — injected into QA plan prompt ✅ (2026-06-07). ES indexing still deferred — disk-read is sufficient.
- ES-retrieved business knowledge (currently disk-read + keyword-matched via GAP 2). Sufficient for now.

---

*Created: 2026-06-06 | Last updated: 2026-06-29 (Jina embedding migration — all ES data wiped + restored: `skill index-framework`, `skill index-golden-tests`, `knowledge build-coverage`; see top-of-doc note for what required restoring and what didn't)*
*Prior update: 2026-06-07 (Phase 6 injection complete — _provider_kil_section() wired in prompt_builder.py; auto-discovery via match_keywords in YAML _meta; no hardcoded map)*
*Owner: QA Automation Team*
*Reference: `docs/QAPlan_Context_Gaps_Analysis.md`, `docs/GoldenTest_Scoring_Logic.md`*
