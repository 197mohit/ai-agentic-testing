# QACopilot Simplification Plan
**Date created:** 2026-05-27  
**Target work date:** Saturday (2026-05-30)  
**Goal:** System less complex, more productive, better E2E test quality

---

## Problem Statement

System bahut complex ho gaya hai:
- Context 8-10 files se aa raha hai per service
- Prompts 13,000–22,000 tokens tak bade ho rahe hain
- LLM confused ho jaata hai — tests generic aur shallow ban rahe hain
- Infrastructure (ES, retrieval, workers) add kiya but content quality nahi sudhra

**Core insight:**  
> Infrastructure se context quality nahi badhti. Ek well-structured file > 10 scattered files.

---

## What NOT to Touch

| Cheez | Reason |
|---|---|
| **Kafka** | Automation backbone hai — automatic E2E pipeline isi se chalta hai |
| **Core Workers** (Jira, Diff, Scaffold, PR, JiraCompletion) | Pipeline ke zaruri steps |
| **pgp_automation Java framework** | Nahi chhuna |
| **ES indices** (existing data) | Data preserve karo |

---

## Simplification Plan — 3 Steps

---

### STEP 1: Har Service Ke Liye 1 Master File Banao

**Abhi:** 8 files per service  
**New:** 1 file per service

```
skills/services/{service}/master_context.md
```

**Merge karna hai:**
- `cookbook.md` (compile-safe patterns)
- `flows.md` (business flows)
- `business_invariants.yaml` (must-assert rules) ← abhi bana hai
- `validation_hierarchy.yaml` (P0/P1/P2) ← abhi bana hai
- `coverage_ontology.yaml` (dimensions) ← abhi bana hai
- `forbidden-tokens.yaml` (key forbidden only)
- `runtime-cheat-sheet.md` (if exists)

**Target size:** Max 300 lines per service, ~3000 tokens

**Template for master_context.md:**

```markdown
# {Service} — QA Master Context

## 1. SERVICE PURPOSE (2-3 lines)
[What this service does in PG ecosystem]

## 2. CORE FLOWS TO TEST
### Flow 1: [Name] (P0)
Preconditions: ...
Steps: ...
Assert: ...

### Flow 2: [Name] (P1)
...

## 3. MUST ASSERT — P0 (har test mein hona ZAROOR)
- [Invariant 1]
- [Invariant 2]
...

## 4. STANDARD ASSERTIONS — P1 (happy path mein)
- [Assertion 1]
...

## 5. COMPILE-SAFE PATTERNS (3-4 most used)
\```java
// Pattern name
[code]
\```

## 6. FORBIDDEN — NEVER GENERATE
- [token 1]
- [token 2]
...

## 7. PROVIDER RULES (only active providers)
[Provider-specific rules]
```

**Services to do first:**
1. `insta` (most complex, most used)
2. `UI` (CheckoutJS — PG-6870 type tickets)
3. `merchant-status` (GetPaymentStatus)

---

### STEP 2: Prompt Assembly Simplify Karo

**File:** `platform/qacopilot/core/prompt_builder.py`

**Abhi:** 9 sections, multiple files, 22k tokens  
**New:** 3 sections, 1 master file, ~6k tokens

```
SECTION 1: TICKET + WHAT CHANGED     [~2000 tokens]
  - Jira summary + full description
  - Changed files list
  - Key diff (extracted method signatures, not raw patch)

SECTION 2: SERVICE CONTEXT           [~3000 tokens]  
  - master_context.md ONLY
  - No ES retrieval
  - No multiple file loading

SECTION 3: GENERATE INSTRUCTION      [~1000 tokens]
  - "Generate N Java test methods for the above ticket"
  - Output format (class name, package, TestNG annotations)
  - 10 key framework constraints (not full mdc)
```

**Code change needed in `prompt_builder.py`:**
```python
def build_simple(self, issue, diff_context, output_format=""):
    """Simplified 3-section prompt — master_context.md only."""
    master = self._load_master_context()   # new method
    diff = self._diff_section(issue, diff_context)
    
    sections = [diff, master, output_format, CONSTRAINTS_COMPACT]
    return "\n\n---\n\n".join(s for s in sections if s.strip())
```

**Diff budget badhao:** 4000 → 6000 tokens  
(Abhi 0.57% of 2.5MB diff survive karta hai — yeh fix karna hai)

---

### STEP 3: Optional Workers Disable Karo (Temporarily)

**Disable via `.env` flags:**

```env
# Add to .env — workers disabled for simplification phase
QACOPILOT_RETRIEVAL_ENABLED=false          # ES retrieval band
QACOPILOT_RETRIEVAL_ENRICHMENT_ENABLED=false  # RetrievalEnrichmentWorker skip
```

**Workers to keep running:**
```
✅ JiraWorker
✅ DiffWorker
✅ ScaffoldWorker  
✅ PRWorker
✅ JiraCompletionWorker
```

**Workers to disable for now:**
```
⏸ RetrievalEnrichmentWorker  (ES band toh ye useless)
⏸ ContextBarrierWorker       (sirf batch runs mein chahiye)
⏸ RegressionTriggerWorker    (later phase)
⏸ PRMergeWaitWorker          (manually merge karo abhi)
```

---

## E2E Cross-Service Flows (Bonus — if time permits Saturday)

**File to create:** `skills/e2e_flows.md`

Jab E2E ticket aaye (multiple services), yeh inject ho Section 2 mein instead of single-service master_context.

```markdown
# E2E Payment Flows

## E2E-1: UPI Collect Happy Path
Services: UI → insta → merchant-status

Step 1 (UI):     InitTxn + CheckoutJS UPI VPA enter
Step 2 (insta):  UPICreateOrder → VPA validate (ReqVal)
Step 3 (insta):  BankResponseService callback received
Step 4 (ms):     GetPaymentStatus → TXN_SUCCESS

Must assert at EACH step. Final TxnStatus is mandatory.

## E2E-2: ICICI NB Happy Path
Services: UI → insta → merchant-status
...

## E2E-3: Refund Flow
Services: merchant-status → refund-service
...
```

---

## Saturday Work Order

```
10:00 — insta/master_context.md banao (existing files merge)
11:30 — UI/master_context.md banao
12:30 — Lunch break
13:30 — merchant-status/master_context.md banao
14:00 — prompt_builder.py mein build_simple() add karo
15:00 — Ek real ticket pe test karo (old vs new prompt compare)
16:00 — Agar time ho: e2e_flows.md draft karo
```

---

## Files Created So Far (2026-05-27)

Already created — inhe master_context.md mein merge karna hai, phir archive:

```
skills/services/insta/business_invariants.yaml     ← merge into master
skills/services/insta/validation_hierarchy.yaml    ← merge into master
skills/services/insta/coverage_ontology.yaml       ← merge into master

skills/services/UI/business_invariants.yaml        ← merge into master
skills/services/UI/validation_hierarchy.yaml       ← merge into master
skills/services/UI/coverage_ontology.yaml          ← merge into master

skills/services/merchant-status/business_invariants.yaml   ← merge
skills/services/merchant-status/validation_hierarchy.yaml  ← merge
skills/services/merchant-status/coverage_ontology.yaml     ← merge
```

Code changes made (retrieval pipeline):
```
platform/qacopilot/retrieval/chunk_builder.py  ← chunk_yaml_domain_file() added
platform/qacopilot/retrieval/indexer.py        ← domain YAML indexing added
platform/qacopilot/retrieval/retriever.py      ← new chunk types in query
```

---

## Expected Outcome After Simplification

| Metric | Before | After |
|---|---|---|
| Context sources per prompt | 10+ files | 1 file |
| Prompt size | 13k–22k tokens | ~6k tokens |
| Relevant context % | ~30% | ~80% |
| Test quality | Generic, shallow | Business-aware, specific |
| System complexity | High | Medium |
| Maintenance effort | High | Low |

---

## Key Decisions Already Made

1. **Kafka rakhna hai** — automatic E2E pipeline ka backbone
2. **ES retrieval temporarily disable** — master_context.md se kaam chalao pehle
3. **1 file per service** — not 8 scattered files
4. **Prompt order change** — Ticket/diff FIRST (highest LLM attention), framework LAST
5. **Diff budget badhana** — 4000 → 6000 tokens

---

*Baaki koi notes Saturday se pehle yaad aaye toh is file mein add karo.*
