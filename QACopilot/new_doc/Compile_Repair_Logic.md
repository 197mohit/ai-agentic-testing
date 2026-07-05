# Compile Repair Logic — How It Works

**Scope:** Scaffold-time Java compile gate, multi-level repair loop, and ES `repair_patterns` retrieval.  
**Audience:** Operators and developers working on QACopilot retrieval / scaffold flow.  
**Last updated:** 2026-07-05  
**Source of truth (code):** `platform/qacopilot/agents/scaffold_agent.py`, `platform/qacopilot/core/compile_repair.py`, `platform/qacopilot/retrieval/`

---

## 1. Summary

When scaffold generates Java test code, QACopilot runs a **compile gate** (`compile_gate.run_compile()`). If compilation fails with **symbol-resolution** errors (missing import, unknown symbol), a **repair loop** runs up to 4 attempts:

| Level | Strategy | LLM? |
|-------|----------|------|
| **L1–L2** | Regenerate only failing `@Test` methods | Yes |
| **L3** | Deterministic import injection | No |
| **L4** | Stub fallback (`UnsupportedOperationException`) | No |

In parallel, **Phase 1 retrieval** uses the `repair_patterns` ES index as a **learning loop**:

- **Read (before repair):** Search ES for previously successful fixes for the same error type → inject hints into the repair prompt.
- **Write (after success):** Background thread indexes the error + outcome into ES for future runs.

There is **no manual CLI** to bulk-index repair patterns. They are **runtime-only**. `skill reindex --all` deletes the index and does **not** repopulate it.

---

## 2. End-to-end flow

```mermaid
flowchart TD
    subgraph scaffold [Scaffold pipeline]
        A[Generate Java + write files] --> B[compile_gate.run_compile]
        B --> C{Compile OK?}
        C -->|Yes| DONE[compile_ok = True]
        C -->|No| D{_repair_eligible?}
        D -->|No| FAIL[Stop — no repair]
        D -->|Yes| E[Record failures to SQLite]
    end

    subgraph retrieval_read [ES read — once before loop]
        E --> F[classify_compile_errors]
        F --> G[get_repair_patterns]
        G --> H[Build repair_prefix +\nRETRIEVED REPAIR PATTERNS block]
    end

    subgraph loop [Repair loop — max 4 iterations]
        H --> I{repair_iter}
        I -->|1–2| J[L1–L2: LLM regenerate failing methods]
        I -->|3| K[L3: import injection]
        I -->|4| L[L4: stub fallback]
        J --> M[Recompile]
        K --> M
        L --> M
        M --> N{Compile OK?}
        N -->|Yes| O[SQLite: resolved=True]
        O --> P[index_repair_pattern_async → ES]
        P --> DONE
        N -->|No| Q{Same fingerprint?}
        Q -->|Yes, LLM pass| R[Escalate to L3]
        Q -->|No| I
        N -->|No, cap reached| FAIL
    end
```

---

## 3. When repair runs (eligibility)

Repair only starts if **all** of the following hold (`scaffold_agent._run_compile_gate`):

1. Initial compile failed (not skipped for dirty-main / missing toolchain).
2. Error text matches **symbol-resolution** patterns (`_repair_eligible`):
   - `cannot find symbol`
   - `package does not exist`
   - `cannot access`
3. `implement=True`, `max_repair_attempts > 0`, and at least one generated file has `methods_added > 0`.

Type/syntax errors that LLM retry rarely fixes are **not** repaired.

---

## 4. Repair levels (L1 → L4)

Hard cap: **4 iterations** (`cap = min(max_repair_attempts, 4)`).  
LLM cap: **2 passes** (`_LLM_REPAIR_CAP = 2`) before deterministic escalation.

```mermaid
flowchart LR
    L1[L1 LLM repair] --> L2[L2 LLM repair]
    L2 --> L3[L3 import injection]
    L3 --> L4[L4 stub fallback]
```

| Level | What happens | Key code |
|-------|----------------|----------|
| **L1–L2** | `filter_cases_for_repair()` picks failing methods; `TestImplAgent.generate_implementations()` rewrites them; passing methods kept (P-OPT-3 strip) | `scaffold_agent.py` ~754–813 |
| **L3** | `_attempt_import_injection()` — deterministic, no LLM | `scaffold_agent.py` ~815–822 |
| **L4** | `_attempt_stub_fallback()` — method bodies → stubs so class always compiles | `scaffold_agent.py` ~824–831 |

**Loop detection:** If the same error fingerprint repeats during an LLM pass, the loop **escalates to L3** instead of spinning forever.

---

## 5. Repair prompt context

Before the loop, one **repair-tier prefix** is built (shared across iterations):

```python
build_impl_prompt_prefix(
    service,
    diff_text=...,
    changed_files=...,
    api_tier="repair",
    compile_error=result.compile_error_tail,
)
```

This uses `RetrievalContextAssembler.assemble_for_phase("compile_repair")` — cookbook / java_api / examples as configured, plus compile error in the prefix.

If ES repair patterns are found, this block is appended:

```text
## RETRIEVED REPAIR PATTERNS (previously resolved fixes)

Error: missing_import
Was: package com.foo does not exist...
Fix: Repair L2 succeeded
```

Retrieval failure is **swallowed** — repair always continues without ES hints.

---

## 6. Error classification

`classify_compile_errors()` in `compile_repair.py` parses javac log lines into typed records:

| Log pattern | `error_type` |
|-------------|--------------|
| `cannot find symbol` | `unknown_symbol` |
| `package … does not exist` | `missing_import` |
| `method … cannot be applied` | `wrong_method_signature` |
| `incompatible types` | `type_mismatch` |
| `is not abstract and does not override` | `wrong_inheritance` |
| assert* usage | `assertion_api` |
| `reached end of file` | `missing_brace` |
| … | … |

Each record includes: `error_type`, `error_message` (snippet), `method_hint`, `fingerprint` (md5 hash).

Used for:
- ES repair pattern **read** (top 3 errors, 2 patterns each)
- ES repair pattern **write** (on success)
- SQLite `compile_failure_patterns` (Phase 0 KPIs)

---

## 7. `repair_patterns` ES index

### 7.1 Index name and fields

- **Short name:** `repair_patterns`
- **Full name:** `qacopilot.repair_patterns` (prefix from `QACOPILOT_ES_INDEX_PREFIX`)
- **Defined in:** `retrieval/schemas.py`

| Field | Purpose |
|-------|---------|
| `chunk_id` | Stable hash of `service + error_type + error_fingerprint` |
| `service` | Service key (also matches `common`) |
| `error_type` | Taxonomy keyword, e.g. `missing_import` |
| `error_fingerprint` | Hash of error snippet |
| `broken_code_snippet` | Error message text (≤500 chars) |
| `fixed_code_snippet` | Outcome text (≤500 chars) — see limitation below |
| `embedding` | Dense vector of `error_type + broken_code_snippet` |
| `repair_attempt_number` | Which level succeeded (1–4) |
| `resolved` | Only `True` docs are retrieved |
| `compile_success_weight` | `1.0 / repair_attempt` — faster fixes rank higher |
| `times_reused` | Incremented when same `chunk_id` indexed again |

### 7.2 Read path — `get_repair_patterns()`

**Gate:** `QACOPILOT_RETRIEVAL_ENABLED=true` **and** `QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED=true`

**Query** (`retriever.py`):
- Filter: `resolved=True`, service in `[service, SERVICE, common]`
- BM25 boost on `error_type` + match on `broken_code_snippet`
- kNN on embedded `"{error_type} {error_message}"`
- Sort: `compile_success_weight` desc, `times_reused` desc
- Timeout: 400 ms (repair path); failures return `[]`

```mermaid
sequenceDiagram
    participant SA as scaffold_agent
    participant CR as classify_compile_errors
    participant R as retriever.get_repair_patterns
    participant ES as qacopilot.repair_patterns
    participant LLM as TestImplAgent

    SA->>CR: parse compile log
    CR-->>SA: error_type, error_message, fingerprint
    SA->>R: query (up to 3 errors × 2 patterns)
    R->>ES: hybrid BM25 + kNN
    ES-->>R: resolved patches
    R-->>SA: patch dicts
    SA->>LLM: repair prompt + RETRIEVED REPAIR PATTERNS
```

### 7.3 Write path — `index_repair_pattern_async()`

After **successful recompile** inside the repair loop:

1. `classify_compile_errors()` on prior error context
2. For up to 2 errors → `index_repair_pattern_async()` in a **daemon thread**
3. `make_repair_chunk()` → embed → `es_client.index_doc(..., upsert=True)`
4. If doc already existed → `times_reused` incremented

```mermaid
sequenceDiagram
    participant SA as scaffold_agent
    participant CG as compile_gate
    participant IX as index_repair_pattern_async
    participant ES as qacopilot.repair_patterns

    SA->>CG: run_compile after repair
    CG-->>SA: ok=True
    SA->>IX: fire-and-forget thread
    IX->>ES: upsert repair pattern doc
```

**Important limitation (current code):** `fixed_code_snippet` is **not** the actual fixed Java source. It is a placeholder string:

```text
Repair L{n} succeeded
```

So retrieval today matches primarily on **error type + broken snippet**, not on a real before/after code diff. Improving this would be a future enhancement.

---

## 8. Environment variables

| Variable | Default | Effect |
|----------|---------|--------|
| `QACOPILOT_RETRIEVAL_ENABLED` | `false` | Master switch — all retrieval off when false |
| `QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED` | `false` | Repair pattern read + write |
| `QACOPILOT_ES_HOST` | `localhost:9200` | Elasticsearch endpoint |
| `QACOPILOT_EMBEDDING_MODEL` | (see `.env`) | Embedding model for repair pattern vectors |

Both master and `COMPILE_REPAIR` must be `true` for the learning loop to operate.

---

## 9. SQLite vs Elasticsearch

| Store | Table / index | When written | Purpose |
|-------|---------------|--------------|---------|
| **SQLite** | `compile_failure_patterns` | Every failure + on resolve | Phase 0 KPIs, analytics |
| **Elasticsearch** | `repair_patterns` | On successful repair only | Runtime prompt enrichment |

SQLite is written via `record_compile_failures_to_db()`. ES is written via `index_repair_pattern_async()`. They are independent; either can fail silently without blocking repair.

---

## 10. Reindex and `--full` behavior

| Action | Effect on `repair_patterns` |
|--------|------------------------------|
| `skill reindex --all` | Index **deleted** and recreated **empty** |
| `skill reindex --all --full` | **Preserved** — not deleted (runtime-learned data kept) |
| `skill reindex --all --full --wipe-repair-patterns` | **Deleted** — use after embedding model change |
| `skill index-framework` / golden / build-coverage | No effect on repair_patterns |
| Proposed `--full` extras | Rebuilds KIL + `service_code_chunks`; still preserves repair unless wipe flag |

Patterns **re-grow over time** as new scaffolds succeed after compile repair when wiped.

---

## 11. Comparison with other indices

```mermaid
flowchart TB
    subgraph manual_or_batch [Manual / batch index commands]
        SK[skill_chunks]
        JA[java_api_chunks]
        EX[example_testcases]
        CG[coverage_graph]
        FW[index-framework]
        GT[index-golden-tests]
        BC[build-coverage]
    end

    subgraph runtime_only [Runtime-only — no bulk rebuild]
        RP[repair_patterns]
    end

    subgraph phase2 [Phase 2 — separate CLI]
        SC[service_code_chunks]
    end
```

| Index | How populated | After `reindex --all` |
|-------|---------------|------------------------|
| `skill_chunks`, `java_api_chunks`, `example_testcases` | `skill reindex --all` | Rebuilt automatically |
| `coverage_graph` | `build-coverage` or `--coverage` on reindex | Empty unless KIL step run |
| `repair_patterns` | Successful compile repairs at runtime | **Empty** — learned again over time |
| `service_code_chunks` (Phase 2) | `skill index-service-code` | Empty unless manual step run |

---

## 12. Key source files

| File | Role |
|------|------|
| `platform/qacopilot/agents/scaffold_agent.py` | `_run_compile_gate()` — repair loop L1–L4, ES read/write hooks |
| `platform/qacopilot/core/compile_repair.py` | Error taxonomy, SQLite recording, `filter_cases_for_repair()` |
| `platform/qacopilot/core/compile_gate.py` | Maven/compile execution |
| `platform/qacopilot/core/impl_prompt_prefix.py` | Repair-tier retrieval prefix |
| `platform/qacopilot/retrieval/retriever.py` | `get_repair_patterns()` |
| `platform/qacopilot/retrieval/indexer.py` | `index_repair_pattern()`, `index_repair_pattern_async()` |
| `platform/qacopilot/retrieval/chunk_builder.py` | `make_repair_chunk()`, `RepairPatternChunk` |
| `platform/qacopilot/retrieval/schemas.py` | `REPAIR_PATTERNS_MAPPING` |
| `platform/qacopilot/retrieval/config.py` | `is_enabled_for("compile_repair")` |
| `platform/qacopilot/retrieval/reranker.py` | `rerank_repair_patterns()` — weights `times_reused` |

---

## 13. Operational notes

1. **Enable flags** in `.env` before expecting patterns to accumulate.
2. **ES must be up** at repair time for read/write; scaffold does not fail if ES is down.
3. After **`skill reindex --all`**, expect `repair_patterns` doc count **0** until new successful repairs occur.
4. **`retrieval-stats`** shows live doc count: `python main.py skill retrieval-stats`
5. Repair patterns help most when the **same service** hits **repeatable symbol/import errors** across tickets.

---

## 14. Related docs

- `docs/ES_Indexing_Rulebook.md` — index registry (`repair_patterns` = runtime-only)
- `docs/JiraToDeployFlow.md` — scaffold pipeline context
- `new_doc/Semantic_RAG_QACopilot_Integration_Plan.md` — Phase 1 retrieval wiring
- `RUNBOOK.md` — post-reindex KIL steps (does not include repair_patterns)

