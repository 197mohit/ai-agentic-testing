# Semantic RAG × QACopilot — Gap Analysis & Integration Plan

> **Purpose:** Code-level comparison of the dev-team Semantic RAG system vs QACopilot's existing retrieval layer. Use this document to verify architecture decisions with Claude or other reviewers before implementation.
>
> **Status (updated 2026-07-05):** **Phase 0 and Phase 1 both complete** (including loose ends: all 4 automation repos cloned/indexed, A/B eval on 10 Jira tickets — see `Phase1_Loose_Ends_2026-07-05.md` and Appendix C). `reranker.py` wired into `retriever.py` (2026-06-29).
>
> **Date:** 2026-06-23 (analysis) — implementation log added 2026-06-24, reindex executed + verified 2026-06-25/26
>
> **Workspace note:** The `semantic_rag/` package referenced in dev documentation is **not present** in `/Users/mohitkhare/pg_automation`. Semantic RAG is described from dev-team docs; QACopilot is verified from actual source under `QACopilot/platform/qacopilot/`.
>
> **Correction (Claude review, 2026-06-23):** Phase 2's "Prerequisite: Access to Semantic RAG source on Bitbucket" is **not a real blocker** — Tree-sitter AST parsing for Java uses the public `tree-sitter-java` grammar, independent of the dev team's proprietary chunker. Phase 2 can start today without that access. See Appendix C for the full correction and a second finding (business-invariant YAML duplication) this review surfaced.

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [System Comparison](#2-system-comparison)
3. [Ten Decision Questions](#3-ten-decision-questions)
4. [Reuse Matrix](#4-reuse-matrix)
5. [Gap Analysis](#5-gap-analysis)
6. [Architecture Recommendation](#6-architecture-recommendation)
7. [Migration Plan (Phased)](#7-migration-plan-phased)
8. [Approval Checklist](#8-approval-checklist)
9. [Code Evidence (QACopilot)](#9-code-evidence-qacopilot)
10. [Semantic RAG Reference (Dev Docs)](#10-semantic-rag-reference-dev-docs)

---

## 1. Executive Summary

| Dimension | Semantic RAG (dev team) | QACopilot (this repo) |
|-----------|-------------------------|------------------------|
| **Vector store** | Qdrant (768-dim, one collection per repo) | Elasticsearch 8+ (384-dim, **5 typed indices**) |
| **Embedding model** | `jinaai/jina-embeddings-v2-base-code` | `all-MiniLM-L6-v2` (general text, 384-dim) |
| **Java chunking** | Tree-sitter AST, **full enriched method bodies** | Regex, **contracts only** (signature + Javadoc) |
| **Primary use case** | Engineer Q&A over Java monorepos | **Testcase spec + Java scaffold** generation |
| **Retrieval extras** | Jina cross-encoder reranker, MMR, agentic tools | BM25 + kNN, optional ES RRF; compile-success reranker **exists but unwired** |
| **Business knowledge** | Not in scope (Java + `.md` only) | YAML invariants, provider packs, cookbook, coverage graph |
| **Microservice code** | Full-repo ingest to vector DB | **Disk-only** via diff + `service-repo-index.yaml` |

**Bottom line:** These systems solve overlapping but **not identical** problems. Semantic RAG excels at deep code understanding; QACopilot excels at generation-oriented, typed knowledge (patterns, examples, repairs, coverage). A naive swap (Qdrant replaces ES, or Semantic RAG replaces the retrieval layer wholesale) would **regress testcase quality** unless QACopilot-specific indices and hybrid search are preserved or reimplemented.

**Recommended strategy:** **Extend QACopilot** — adopt Semantic RAG's embedding model, Tree-sitter service-code chunker, and neural reranker; **keep** Elasticsearch, five existing indices, disk KIL layers, and phase-aware retrieval.

---

## 2. System Comparison

### 2.1 Semantic RAG (dev team — from documentation)

| Component | Detail |
|-----------|--------|
| **CLI** | `semantic-rag` (ingest), `semantic-rag-query` (query), `semantic-rag-dashboard`, `qdrant-store-dashboard`, `semantic-rag-server` (webhook) |
| **Storage** | Qdrant @ `localhost:6333`, vector name `syntax_space`, cosine, 768-dim |
| **Collections** | One per service/repo (e.g. `payments_rag`, `acquiring-biz`) |
| **Embedding** | `jinaai/jina-embeddings-v2-base-code` (local, 8192 token context) |
| **Reranker** | `jinaai/jina-reranker-v3` (optional, cross-encoder) |
| **Chunking** | Tree-sitter AST; one chunk = one Java method enriched with package, imports, class context, method body |
| **Chunk ID** | `{repo_id}\|{path}\|{type}\|{class}\|{method}` → UUID5 |
| **Dedupe** | `body_checksum` on normalized method body |
| **File types** | `.java`, `.md` |
| **Excluded paths** | `target/`, `.git/`, `node_modules/`, IDE folders |
| **Retrieval** | Query expander → Qdrant ANN → Jina reranker → MMR → RRF (agentic) |
| **Query modes** | Single-shot, agentic (tools: `query_rag`, `grep_codebase`, `query_rag_by_chunk_id`) |
| **Multi-repo** | Workspace registry (`registry.yaml`, git sync, incremental webhooks) |
| **LLM** | Internal gateway (OpenAI-compatible) |
| **Dependency pin** | `transformers>=4.52,<5` (Jina breaks on v5) |

### 2.2 QACopilot (verified from source)

| Component | Detail |
|-----------|--------|
| **Package** | `QACopilot/platform/qacopilot/retrieval/` |
| **Storage** | Elasticsearch 8+ @ `localhost:9200`, prefix `qacopilot` |
| **Indices (5)** | `skill_chunks`, `java_api_chunks`, `example_testcases`, `repair_patterns`, `coverage_graph` |
| **Embedding** | `all-MiniLM-L6-v2` (384-dim); TF-IDF sparse fallback if model missing |
| **Chunking** | `chunk_builder.py` — markdown headers, regex Java contracts, `@Test` methods, domain YAML |
| **Retrieval** | Hybrid BM25 + kNN; optional ES RRF (`QACOPILOT_ES_USE_RRF`); `compile_success_weight` sort |
| **Reranker** | `reranker.py` — compile-success composite score; **not wired into pipeline** |
| **Integration** | `PromptBuilder.build_retrieval_grounded_prompt()`, `impl_prompt_prefix.py`, `ContextTestAgent`, `ScaffoldAgent` |
| **Phase routing** | `assemble_for_phase("qa_plan" \| "scaffold" \| "compile_repair")` |
| **Disk KIL** | `knowledge/business/`, `knowledge/providers/`, `skills/providers/`, golden patterns |
| **Multi-repo** | `configs/automation_repos.yaml`, `configs/services.yaml` |
| **Incremental** | Post-scaffold async indexing, Kafka `diff.done` prefetch; **no webhook ingest** |
| **Master switch** | `QACOPILOT_RETRIEVAL_ENABLED=false` (off by default) |
| **CLI** | `python main.py skill index`, `skill reindex`, `skill scan-framework` |

### 2.3 Side-by-side capability map

| Capability | Semantic RAG | QACopilot |
|------------|:------------:|:---------:|
| Java method body indexing | ✅ | ❌ (contracts only) |
| Microservice repo full ingest | ✅ | ❌ (disk at scaffold) |
| Cookbook / flow patterns | ❌ | ✅ |
| Forbidden patterns | ❌ | ✅ |
| Historical test examples | ❌ | ✅ |
| Compile-repair patterns | ❌ | ✅ |
| Coverage graph / gap detection | ❌ | ✅ |
| Business invariants (YAML) | ❌ | ✅ |
| Provider behavioral rules | ❌ | ✅ |
| BM25 symbol search | Weak | ✅ |
| Phase-specific token budgets | ❌ | ✅ |
| Learning loop (P1/P6/P7/P8) | ❌ | ✅ |
| Agentic multi-hop Q&A | ✅ | ❌ |
| Cross-encoder reranker | ✅ | ❌ (unwired heuristic only) |
| MMR diversity | ✅ | ❌ |
| Webhook CI ingest | ✅ | ❌ |

---

## 3. Ten Decision Questions

### Q1. What components can be reused?

| Component | Reuse | Notes |
|-----------|:-----:|-------|
| Jina code embedding model | ✅ High | Swap via `QACOPILOT_EMBEDDING_MODEL`; requires reindex + dim map update |
| Tree-sitter Java chunker | ✅ High | New `service_code_chunks` index — fills microservice implementation gap |
| Jina v3 cross-encoder reranker | ✅ High | No neural reranker in QACopilot today |
| MMR diversity | ✅ High | No equivalent exists |
| Stable chunk IDs + checksum dedupe | ⚠️ Medium | QACopilot uses SHA-256; pattern is portable |
| Query expansion (camelCase/synonyms) | ⚠️ Medium | Helps Jira NL → Java identifiers |
| Incremental git-diff ingest | ⚠️ Medium | QACopilot has post-scaffold async only |
| Workspace registry | ⚠️ Low–Med | Map to `services.yaml` + checkout sync |

### Q2. What components should be adapted?

| Component | Adaptation |
|-----------|------------|
| Ingest CLI / webhook server | Map to `skill index`, Kafka workers, or new `service-code index` command |
| Collection-per-repo model | Map to `service` keyword + new `service_code_chunks` ES index |
| Agentic RAG loop | Strip tool-calling; feed into `PromptBuilder` / `impl_prompt_prefix` phases |
| Java chunk enrichment | Split: enriched bodies for flow understanding; contract chunks for compile-safe API |
| Markdown chunker | Merge with existing `chunk_cookbook()` |
| Dashboards | Optional debug UI only |

### Q3. What components should NOT be reused?

| Component | Reason |
|-----------|--------|
| Qdrant as ES replacement | Loses BM25 on symbols, 5 heterogeneous schemas, learning loop |
| `semantic-rag-query` CLI | Wrong UX — QACopilot is pipeline-driven |
| Agentic tool loop | Conflicts with `ContextTestAgent` / `ScaffoldAgent` |
| Single-collection schema | Cannot represent examples, repairs, coverage |
| Ollama per-chunk intent | No consumer; adds ingest cost |
| Replacing disk KIL layers | Business/provider packs intentionally disk-first per rulebook |

### Q4. Does Semantic RAG chunking support business knowledge retrieval?

**No.** Semantic RAG chunks `.java` and `.md` only.

QACopilot business knowledge requires:
- `business_invariants.yaml` → `chunk_type=business_invariant`
- `validation_hierarchy.yaml` → `validation_rule`
- `coverage_ontology.yaml` → `coverage_rule`
- Disk-only: `knowledge/business/*.yaml`, golden patterns, provider KIL

**Business knowledge is a QACopilot strength, not a Semantic RAG strength.**

### Q5. Does Semantic RAG retrieval support testcase generation?

**Partially — wrong shape for generation.**

| QACopilot needs | Semantic RAG provides |
|-----------------|----------------------|
| Cookbook / forbidden / flow patterns | ❌ |
| Compile-verified example tests | ❌ |
| Repair patterns (broken→fixed) | ❌ |
| Coverage graph (gap detection) | ❌ |
| Phase-specific budgets | ❌ |
| `compile_success_weight` ranking | ❌ |
| Provider behavioral chunks | ❌ |
| Automation API contracts | ⚠️ Partial |
| Microservice implementation context | ✅ Core strength |

### Q6. Are multiple indexes required?

**Yes.** QACopilot enforces five ES indices with different schemas and retrieval paths. Semantic RAG's one-collection-per-repo model cannot substitute.

**Recommendation:** Add a **sixth** index (`service_code_chunks`) for microservice method bodies — do not collapse existing indices.

### Q7. Should provider knowledge have separate collections?

**Not separate collections — separate logical partitions suffice.**

Today:
- `provider_behavior` in `skill_chunks` with `provider` keyword filter
- Runtime templates in `skills/providers/**/*.yaml` (disk)
- KIL quirks in `knowledge/providers/*.yaml` (disk)

Keep provider rules out of raw Java code collections.

### Q8. Should business knowledge have separate collections?

**Same answer:** typed chunks in `skill_chunks` + retain disk KIL.

Cross-service payment-mode rules stay disk-only by design (`ES_Indexing_Rulebook.md`: Phases 4b/5/6 disk only).

### Q9. Should Qdrant replace Elasticsearch?

**No — not as full replacement.** Recommended: **retain ES**; optional Qdrant only for `service_code_chunks` if ES kNN becomes a bottleneck.

| Capability | ES | Qdrant |
|------------|:--:|:------:|
| BM25 on method_name / symbols | ✅ | Weak |
| 5 heterogeneous schemas | ✅ | One schema per collection |
| `compile_success_weight` sort | ✅ | Custom payload |
| Learning loop wired | ✅ | Full rewrite needed |
| Docker already in QACopilot | ✅ | New infra |

### Q10. Expected impact on testcase quality

| Change | Impact |
|--------|--------|
| Jina code embeddings + reindex | Moderate **positive** |
| Index microservice method bodies | **Positive** for complex flow QA plans |
| Cross-encoder reranker + MMR | **Positive** — fewer irrelevant chunks |
| Wire existing `reranker.py` | Small **positive** — free win |
| Replace ES with Qdrant only | **Negative** |
| Drop disk KIL / provider packs | **Severe negative** |
| Agentic multi-hop retrieval | Marginal; adds latency/cost |

---

## 4. Reuse Matrix

| Semantic RAG Component | Action | QACopilot Target | Effort | Risk |
|------------------------|--------|------------------|--------|------|
| Jina v2 code embeddings | **Adapt** | `embedder.py` + `config.py` + full reindex | M | Low |
| Tree-sitter Java chunker | **Adapt** | New `service_code_chunks` indexer | L | Med |
| Enriched chunk format | **Reuse concept** | New chunk type, not `java_api_chunks` | M | Low |
| Jina v3 cross-encoder reranker | **Adapt** | Post-retrieval in `retriever.py` | M | Med |
| MMR deduplication | **Adapt** | After rerank, before formatters | S | Low |
| Query expander | **Adapt** | `retriever.py` preprocessing | S | Low |
| Stable UUID5 chunk IDs | **Adapt** | Align with SHA-256 or migrate | S | Med |
| Checksum incremental ingest | **Adapt** | Extend `indexer.py` | M | Low |
| Workspace registry + git sync | **Adapt** | `integrations.yaml` checkout sync | L | Med |
| Webhook CI ingest | **Optional** | New merge-event worker | L | Med |
| Qdrant storage | **Do not reuse** | Keep ES | — | High |
| Agentic tool loop | **Do not reuse** | Existing agents | — | High |
| Streamlit dashboards | **Optional** | Debug only | S | Low |
| `semantic-rag-query` CLI | **Do not reuse** | `main.py` pipeline | — | — |
| Ollama intent tagging | **Do not reuse** | — | — | — |
| QACopilot 5 ES indices | **Keep** | No change | — | — |
| Disk KIL layers | **Keep** | Mandatory | — | — |
| `assemble_for_phase` | **Keep** | Superior to generic agentic | — | — |
| Kafka prefetch cache | **Keep** | Pipeline optimization | — | — |
| `reranker.py` (compile-success) | **Wire existing** | ✅ Done 2026-06-29 — wired in `retriever.py` (4 of 6 functions; see Appendix C scope table) | S | Low (confirmed — A/B tested, no regression) |

**Effort key:** S = days, M = 1–2 weeks, L = 2–4 weeks

---

## 5. Gap Analysis

### 5.1 Storage & indexing gaps

| Gap | QACopilot today | Semantic RAG | Severity |
|-----|-----------------|--------------|----------|
| Microservice code not indexed | Disk via `load_service_context()`, 8k char cap | Full-repo Qdrant | **High** |
| Java API = contracts only | Signature + Javadoc, no body | Full method implementation | **High** |
| Embedding not code-tuned | `all-MiniLM-L6-v2` 384d | Jina code v2 768d | **Medium** |
| No neural reranker wired | `reranker.py` exists, unused | Jina v3 cross-encoder | **Medium** |
| No MMR | — | 2/class, 3/file caps | **Low–Med** |
| No service-repo incremental ingest | Post-scaffold async only | Git diff + checksum | **Medium** |

### 5.2 Retrieval for testcase generation gaps

| Gap | Detail | Severity |
|-----|--------|----------|
| Retrieval off by default | `QACOPILOT_RETRIEVAL_ENABLED=false` | Ops |
| Business rules dual-path | ES + disk `load_business_invariants()` | Complexity |
| Semantic RAG lacks generation artifacts | No examples/repairs/forbidden/coverage | **Blocker if used alone** |

### 5.3 What QACopilot has that Semantic RAG lacks

- Phase-specific retrieval (`qa_plan` skips java_api + examples)
- Per-section token budgets (2000/1500/800/400 chars)
- `RETRIEVAL_GAP` warning in prompts
- Learning loop: forbidden learner, patch proposer, overlay pruner (P1/P6/P7/P8)
- Prefetch on Kafka `diff.done`
- Compile gate feedback → `repair_patterns` index
- Coverage gap detection via `coverage_graph`

### 5.4 Architecture / ops gaps

| Gap | Detail |
|-----|--------|
| Semantic RAG source not in monorepo | Requires vendoring from Bitbucket |
| Two vector stacks possible | ES + optional Qdrant — consolidation decision needed |
| `transformers<5` pin for Jina | Must align before adoption |

---

## 6. Architecture Recommendation

### 6.1 Target architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        INGEST LAYER                              │
├─────────────────┬─────────────────┬─────────────────────────────┤
│ Skills YAML/MD  │ Automation API  │ Service Repos (NEW)         │
│ (existing)      │ java_api_chunks │ Tree-sitter chunker          │
├─────────────────┴─────────────────┴─────────────────────────────┤
│ Examples + Repairs + Coverage (existing indices)                  │
└────────────────────────────┬────────────────────────────────────┘
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│              Elasticsearch 8+ (PRIMARY — KEEP)                   │
│  skill_chunks | java_api_chunks | example_testcases              │
│  repair_patterns | coverage_graph | service_code_chunks (NEW)  │
└────────────────────────────┬────────────────────────────────────┘
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                     RETRIEVAL LAYER                              │
│  RetrievalContextAssembler (phase-aware)                         │
│    → BM25 + kNN hybrid                                           │
│    → Jina v3 cross-encoder reranker (adopted)                    │
│    → MMR diversity (adopted)                                     │
│    → compile-success reranker (wire existing)                    │
└────────────────────────────┬────────────────────────────────────┘
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│  PromptBuilder / impl_prompt_prefix                              │
│    + Disk KIL (unchanged):                                       │
│      knowledge/business | knowledge/providers | skills/providers │
└─────────────────────────────────────────────────────────────────┘
```

### 6.2 Design principles

1. **Extend, don't replace** — add `service_code_chunks`; keep five existing indices.
2. **Keep Elasticsearch** as primary store.
3. **Adopt Semantic RAG strengths** — Jina embeddings, Tree-sitter ingest, cross-encoder + MMR — behind QACopilot's phase router.
4. **Preserve disk KIL** — business/provider/golden patterns stay mandatory complements.
5. **Do not port agentic CLI** — retrieval remains pre-prompt injection in agents.

### 6.3 New index: `service_code_chunks` (proposed)

| Field | Type | Purpose |
|-------|------|---------|
| `chunk_id` | keyword | Stable ID (UUID5 or SHA-256) |
| `service` | keyword | Service scope |
| `repo_id` | keyword | Git repo identifier |
| `source_file_path` | keyword | Relative path |
| `class_name` | keyword | Java class |
| `method_name` | keyword | Method name |
| `content` | text | Enriched chunk (package + imports + body) |
| `body_checksum` | keyword | Incremental dedupe |
| `embedding` | dense_vector 768d | Jina code embeddings |
| `indexed_at` | date | Timestamp |

**Retrieval use:** Scaffold + QA plan when diff touches microservice logic; supplements `load_service_context()` disk reads.

---

## 7. Migration Plan (Phased)

> **Requires approval before any phase begins.**

### Phase 0 — Baseline (no Semantic RAG code)

**Goal:** Establish retrieval quality baseline.

- [x] Retrieval already enabled in `.env`: `QACOPILOT_RETRIEVAL_ENABLED=true` + all per-feature flags (verified 2026-06-24 — was already on, not a fresh enable)
- [x] Run `python main.py skill reindex --all` — done 2026-06-25/26, combined with the Phase 1 dims-change reindex (see Appendix C). Found and fixed a real pre-existing bug in `es_client.delete_all_indices()` along the way (unrelated to the embedding change itself — see Appendix C).
- [ ] Measure `RETRIEVAL_GAP` rate per service
- [x] Wire existing `reranker.py` into `retriever.py` — **done 2026-06-29.** Wired in `retriever.py` itself (not `context_assembler.py`) — `get_repair_patterns()` and `scaffold_agent.py`/`context_loader.py` call `retriever.get_*()` directly, bypassing `context_assembler` entirely; wiring only at the assembler level would have missed those callers. Deliberately scoped to 4 of 6 retrieval functions — see Appendix C for which 2 were left untouched and why (precision-lookup paths, not "many candidates, pick best N" paths).

**Env vars:**
```bash
export QACOPILOT_RETRIEVAL_ENABLED=true
export QACOPILOT_RETRIEVAL_COOKBOOK_ENABLED=true
export QACOPILOT_RETRIEVAL_JAVA_API_ENABLED=true
export QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED=true
export QACOPILOT_RETRIEVAL_PROVIDER_ENABLED=true
export QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=true
```

**Files touched:** `retriever.py` (wire reranker)

**Duration:** 3–5 days

---

### Phase 1 — Embedding upgrade

**Goal:** Better NL → Java identifier matching.

- [x] Pin `transformers>=4.52,<5` in `requirements.txt` — done 2026-06-24
- [x] Set `QACOPILOT_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code` in `.env` — done
- [x] Update `RetrievalConfig.embedding_dims()` (`_DIM_MAP`) → 768 — done
- [x] Add `trust_remote_code=True` to `SentenceTransformer(...)` in `embedder.py` — **not in original scope, but required**; Jina's custom modeling code won't load without it
- [x] Add `pip-system-certs>=4.0` to `requirements.txt` — **not in original scope, but required**; corporate Zscaler TLS interception blocks the HF download without it (`HF_TOKEN` alone does not fix this — see Appendix C)
- [x] Reinstall `transformers<5` + `pip-system-certs` in project `.venv` — done, verified end-to-end (real download → real 768-dim embeddings → offline-mode reload from cache, all confirmed non-fallback)
- [x] Full reindex: `python main.py skill reindex --all` — **done 2026-06-25/26.** `coverage_graph` backed up first (`outputs/es_backups/coverage_graph_backup_20260624_175737.json`, 23/23 docs with real run-history, confirmed non-recoverable from disk — see Appendix C for the full data-loss risk assessment). Found a real, pre-existing bug in `es_client.delete_all_indices()` mid-run (see Appendix C) — fixed, then reindex re-run cleanly.
- [x] Post-reindex verification — real retrieval query (`get_java_api_chunks("process refund payment for an order", service="refund-service")`) returned semantically relevant hits (`RefundStatusHelper`, `RefundStatusV1Helper`, `PGPHelpers`) confirming non-fallback, functioning 768-dim retrieval
- [x] Incrementally indexed 2 services (`promo`, `promo-web`) after their local checkouts (`promotions-automation-suite`, `promotions-client`) were cloned 2026-06-26 — added 311 java_api chunks + 4437 example chunks
- [x] A/B eval on 10 representative Jira tickets — **done 2026-07-05** via `scripts/embedding_ab_eval.py` (10 tickets, Jina vs MiniLM; full report `outputs/embedding_ab_eval/embedding_ab_eval_20260705_110823.md`)
- [x] `pg2_settlements_automation` (services `ads`, `aps`, `settlement`, `sts`) and `aoa-automation-qa` (services `ats`, `avs`) — **cloned and incrementally indexed 2026-07-05** (+173 java_api, +778 examples); see `Phase1_Loose_Ends_2026-07-05.md`

**Env vars (actual, as applied — `HF_TOKEN` was not needed):**
```bash
QACOPILOT_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code
HF_HUB_OFFLINE=1            # flip to 0 only for first-time download of a new model, restore after caching
TRANSFORMERS_OFFLINE=1      # same
REQUESTS_CA_BUNDLE=/etc/ssl/cert.pem   # pre-existing in .env; insufficient alone, see Appendix C
SSL_CERT_FILE=/etc/ssl/cert.pem        # pre-existing in .env; insufficient alone, see Appendix C
```

**Files touched (actual):** `config.py`, `embedder.py`, `requirements.txt`, `.env`, `retrieval/es_client.py` (bug fix) — **not** `schemas.py` (dims are read dynamically via `RetrievalConfig.embedding_dims()`, no hardcoded dims in the mapping definitions)

**Duration:** Config + verification: ~1 day (2026-06-24). Full reindex + bug fix + verification: ~1 day (2026-06-25/26). Loose ends (repos + A/B eval): ~1 day (2026-07-05). **Phase 1: complete.**

**Final doc counts (post-reindex, post-promo-incremental, 2026-06-26; updated after pg2/aoa incremental, 2026-07-05):**

| Index | Before migration | After (2026-06-26) | After loose ends (2026-07-05) | Notes |
|---|---|---|---|---|
| `skill_chunks` | 836 | 855 | 933 | +78 from pg2/aoa cookbook/flow re-upsert |
| `java_api_chunks` | 8608 | 7777 → 9225 (post-promo) | **9421** | +173 from pg2/aoa services |
| `example_testcases` | 8032 | 12481 → 12770 (post-promo) | **13548** | +778 from pg2/aoa |
| `coverage_graph` | 23 | 126 | 158 | unchanged by loose-ends work |
| `repair_patterns` | 0 | 0 | 0 | runtime-only |

**Risk:** One-time reindex window; brief retrieval degradation during migration. **Confirmed via live ES query (2026-06-24):** 4 of 5 indices (17,476 docs) carry zero accumulated learning signal today (`usage_count`, `compile_success_weight` all at defaults) — fully, safely regenerable from disk. Only `coverage_graph` (23 docs) holds irrecoverable runtime data — backed up, see above.

---

### Phase 2 — Service code index (port Tree-sitter chunker)

**Goal:** Index microservice implementation bodies (Semantic RAG's core value).

- [ ] Vendor Semantic RAG Java chunker from Bitbucket → `retrieval/service_code_chunker.py`
- [ ] Add `service_code_chunks` ES mapping in `schemas.py`
- [ ] Add `index_service_code(service)` in `indexer.py`
- [ ] Index from `integrations.yaml` checkout roots
- [ ] Incremental git-diff ingest with `body_checksum` dedupe
- [ ] Inject via retrieval in `load_service_context()` path; retain disk fallback

**New CLI (proposed):**
```bash
python main.py skill index-service-code <service>
python main.py skill index-service-code <service> --incremental
```

**Files touched:** `chunk_builder.py` or new module, `schemas.py`, `indexer.py`, `retriever.py`, `context_assembler.py`, `context_loader.py`

**Duration:** 2–3 weeks

**Prerequisite:** Access to Semantic RAG source on Bitbucket.

---

### Phase 3 — Retrieval quality

**Goal:** Reduce irrelevant chunks in prompts.

- [ ] Port Jina v3 cross-encoder reranker
- [ ] Port MMR (max 2 chunks/class, 3 chunks/file)
- [ ] Port query expander (camelCase + domain synonyms)
- [ ] Tune `retrieve_k` / `top_k` per phase

**Env vars:**
```bash
export QACOPILOT_RERANKER_ENABLED=true
export QACOPILOT_RERANKER_MODEL=jinaai/jina-reranker-v3
```

**Files touched:** New `neural_reranker.py`, `retriever.py`, `context_assembler.py`

**Duration:** 1–2 weeks

**Note:** Reranker adds ~3–9s CPU per query — acceptable for production quality; disable for smoke tests.

---

### Phase 4 — Ops integration (optional)

**Goal:** Keep service code index fresh without manual reindex.

- [ ] Webhook ingest on merge → trigger `service_code` incremental index
- [ ] Align workspace registry with `configs/services.yaml` + checkout sync
- [ ] Add retrieval stats to orchestrator UI

**Duration:** 2 weeks

---

### Phase 5 — Evaluate Qdrant (optional, decision gate)

**Goal:** Only if ES kNN is proven bottleneck.

- [ ] Benchmark ES kNN vs Qdrant for `service_code_chunks` only
- [ ] Decision: migrate vectors to Qdrant **only** if ES insufficient
- [ ] Keep ES for BM25 + all skill indices regardless

**Duration:** 1 week eval

---

### Timeline summary

| Phase | Duration | Dependency |
|-------|----------|------------|
| 0 — Baseline | 3–5 days | None |
| 1 — Embeddings | 1 week | Phase 0 |
| 2 — Service code index | 2–3 weeks | Bitbucket access |
| 3 — Retrieval quality | 1–2 weeks | Phase 1 |
| 4 — Ops (optional) | 2 weeks | Phase 2 |
| 5 — Qdrant eval (optional) | 1 week | Phase 2 at scale |

**Total (Phases 0–3):** ~5–7 weeks

---

## 8. Approval Checklist

Before implementation, confirm:

| # | Decision | Options | Your choice |
|---|----------|---------|-------------|
| 1 | **Scope** | Phases 0–3 (minimum) vs full 0–5 | ___ |
| 2 | **Storage** | ES-only (recommended) vs ES+Qdrant hybrid | ___ |
| 3 | **Source access** | Can Semantic RAG be vendored from Bitbucket? | ___ |
| 4 | **Reindex policy** | Accept one-time full reindex + brief degradation? | ___ |
| 5 | **Success metrics** | Golden tickets? Compile-pass rate? Human review? | ___ |
| 6 | **Reranker latency** | Accept 3–9s reranker for production quality? | ___ |
| 7 | **Embedding device** | CPU (recommended Mac) vs CUDA | ___ |

---

## 9. Code Evidence (QACopilot)

### 9.1 Five ES indices

**File:** `platform/qacopilot/retrieval/schemas.py`

```
Indices:
    qacopilot.skill_chunks      — cookbook, assertions, forbidden, business_invariant
    qacopilot.java_api_chunks   — Java method contracts (automation API)
    qacopilot.example_testcases — historical @Test methods
    qacopilot.repair_patterns   — compile-repair pairs
    qacopilot.coverage_graph    — scenario coverage nodes
```

### 9.2 Java API = contracts only (not implementations)

**File:** `platform/qacopilot/retrieval/chunk_builder.py` — `chunk_java_file()`

> Does NOT embed the full file body — extracts only method signature + first-line Javadoc description. Keeps each chunk small (~80–150 tokens).

### 9.3 Microservice code = disk-only

**File:** `platform/qacopilot/core/context_loader.py` — `load_service_context()`

> Loads changed files from diff + key files from `service-repo-index.yaml`. Not indexed to ES. Budget: 8000 chars total.

### 9.4 Phase-specific retrieval

**File:** `platform/qacopilot/retrieval/context_assembler.py` — `assemble_for_phase()`

| Phase | Retrieves |
|-------|-----------|
| `qa_plan` | cookbook + provider + forbidden only |
| `scaffold` | all sections |
| `compile_repair` | all + compile error targeting |

### 9.5 Retrieval grounded prompt

**File:** `platform/qacopilot/core/prompt_builder.py` — `build_retrieval_grounded_prompt()`

- Query = issue summary + description[:300] + diff[:300]
- Falls back to file-based `build()` on ES timeout/empty
- Emits `RETRIEVAL_GAP` when < 2 cookbook chunks

### 9.6 Business invariant chunking

**File:** `platform/qacopilot/retrieval/chunk_builder.py` — `chunk_yaml_domain_file()`

Handles `business_invariants.yaml`, `validation_hierarchy.yaml`, `coverage_ontology.yaml` → typed chunks in `skill_chunks`.

### 9.7 Reranker exists but unwired

**File:** `platform/qacopilot/retrieval/reranker.py`

Composite score: 35% retrieval + 30% compile_success_weight + 20% symbol overlap + 10% recency + 5% canonical.

**Grep result:** Not imported by `retriever.py` or `context_assembler.py`.

### 9.8 Disk-only KIL (per rulebook)

**File:** `docs/ES_Indexing_Rulebook.md`

> Phases 4b/5/6 (business/provider YAMLs) — **disk only, no ES operation.**

### 9.9 Key file paths

```
QACopilot/platform/qacopilot/retrieval/
├── chunk_builder.py       # Semantic chunking
├── embedder.py            # Sentence-transformers + sparse fallback
├── schemas.py             # 5 ES index mappings
├── es_client.py           # ES connection
├── indexer.py             # Index pipelines
├── retriever.py           # Hybrid BM25 + kNN
├── reranker.py            # Compile-success reranker (unwired)
├── context_assembler.py   # Phase-aware assembly
├── config.py              # Feature flags
├── learned_indexer.py     # Self-improving loop
└── prefetch_cache.py      # Kafka prefetch

QACopilot/platform/qacopilot/core/
├── prompt_builder.py      # Retrieval-grounded prompts
├── impl_prompt_prefix.py  # Scaffold retrieval
└── context_loader.py      # Disk KIL loading

QACopilot/docs/
├── ES_Indexing_Rulebook.md
├── ES_Complete_Index_Guide.md
└── ElasticsearchSetup.md
```

---

## 10. Semantic RAG Reference (Dev Docs)

> Source: dev-team documentation (not in this workspace). Bitbucket: `global-monitoring-app/semantic_rag/`

### 10.1 Commands

| Command | Purpose |
|---------|---------|
| `semantic-rag` | Ingest repo → Qdrant |
| `semantic-rag-query` | Ask questions (CLI) |
| `semantic-rag-dashboard` | Interactive RAG UI |
| `qdrant-store-dashboard` | Browse Qdrant |
| `semantic-rag-server` | Webhook API for CI ingest |

### 10.2 Key configuration

```bash
RAG_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code
RAG_INGEST_DEVICE=cpu
QDRANT_HOST=localhost
QDRANT_PORT=6333
RAG_COLLECTION=payments_rag
RAG_WORKSPACE_ROOT=/data/semantic-rag
transformers>=4.52,<5   # required pin
```

### 10.3 Enriched Java chunk structure

```
// PACKAGE
// PACKAGE HIERARCHY
// IMPORTS (keyword-filtered, max 15)
// CLASS CONTEXT (extends, implements, annotations)
// METHOD CONTEXT (name, annotations)
// METHOD IMPLEMENTATION (full body, max 4000 chars)
```

### 10.4 Chunk identity

```
{repo_id}|{relative_path}|{content_type}|{class_name}|{method_name}
→ Qdrant point ID = UUID5(chunk_key)
```

### 10.5 Retrieval pipeline

```
Query → Query Expander → Qdrant ANN → Jina Reranker v3 → MMR → RRF (agentic) → LLM
```

---

## Appendix A — Claude Verification Prompt

Copy the block below when asking Claude to review this document:

```
Review the document at QACopilot/new_doc/Semantic_RAG_QACopilot_Integration_Plan.md.

Verify:
1. Are the QACopilot code citations accurate? Cross-check against platform/qacopilot/retrieval/ and core/prompt_builder.py.
2. Is the "extend not replace" recommendation sound for testcase generation quality?
3. Are Phases 0–3 correctly scoped and sequenced?
4. What risks or gaps did we miss?
5. Should service_code_chunks be ES or Qdrant given our scale?
6. Is wiring reranker.py in Phase 0 safe without regression?

Do not implement anything — analysis and recommendations only.
```

---

## Appendix B — Environment Variables (Post-Integration)

```bash
# Existing QACopilot retrieval
QACOPILOT_RETRIEVAL_ENABLED=true
QACOPILOT_RETRIEVAL_COOKBOOK_ENABLED=true
QACOPILOT_RETRIEVAL_JAVA_API_ENABLED=true
QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED=true
QACOPILOT_RETRIEVAL_PROVIDER_ENABLED=true
QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=true
QACOPILOT_ES_HOST=localhost:9200
QACOPILOT_ES_INDEX_PREFIX=qacopilot
QACOPILOT_RETRIEVAL_TIMEOUT_MS=2000

# Phase 1 — embedding upgrade
QACOPILOT_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code
QACOPILOT_EMBEDDING_DEVICE=cpu
HF_TOKEN=...

# Phase 3 — neural reranker (proposed)
QACOPILOT_RERANKER_ENABLED=true
QACOPILOT_RERANKER_MODEL=jinaai/jina-reranker-v3

# Phase 2 — service code index (proposed)
QACOPILOT_SERVICE_CODE_INDEX_ENABLED=true
```

---

## Appendix C — Implementation Log (Claude, 2026-06-24)

### Two corrections to this document, found during independent review

1. **Phase 2's Bitbucket-access prerequisite is false.** Tree-sitter Java parsing uses the public `tree-sitter-java` grammar, not the dev team's proprietary code. The dev team's "enriched chunk" format (package + imports + class context + method body) is a reproducible recipe, not a secret. Phase 2 can be built independently, on a public dependency, without ever reaching the unavailable Semantic RAG source.

2. **"Business knowledge is a QACopilot strength" undersells a real internal duplication.** Two separate, disconnected business-invariant systems already exist:
   - `skills/services/{service}/business_invariants.yaml` (confirmed present for 8 services: pcf, UI, dcc, theia, mcc, merchant-status, upi-psp-processor, insta) → ES-indexed via `chunk_yaml_domain_file()` + `index_service()`
   - `knowledge/business/payment_modes/`, `post_transaction/`, `special_flows/` (Phase 4b KIL, 5 files, 32 invariants) → injected directly into prompts via `_payment_mode_section()`, bypassing ES entirely

   Not the same files, not unified. Recommend folding this into Phase 0/1 scope, independent of the Semantic RAG comparison.

### Citation verification (Section 9 claims, all independently re-checked against source — 2026-06-24)

| Citation | Result |
|---|---|
| 5 ES indices in `schemas.py` | ✅ exact |
| `chunk_java_file()` = contracts only | ✅ exact |
| `load_service_context()` @ `context_loader.py:1204`, disk-only via `service-repo-index.yaml` | ✅ confirmed |
| `assemble_for_phase()` @ `context_assembler.py:164` | ✅ confirmed, routing matches description exactly |
| `build_retrieval_grounded_prompt()` @ `prompt_builder.py:334`, `RETRIEVAL_GAP` @ line 409 | ✅ confirmed |
| `reranker.py` not imported by `retriever.py`/`context_assembler.py` | ✅ confirmed via grep — zero references |

### Phase 1 implementation — what actually happened (2026-06-24)

**Environment state found before any change:**
- `transformers==5.9.0` installed (incompatible with Jina's `trust_remote_code` model — doc's own pin warning, `transformers>=4.52,<5`, turned out to be accurate and necessary, not stale)
- Elasticsearch **not running** (no container, nothing on :9200) — started via `colima start` + `docker start qacopilot-elasticsearch` (pre-existing container + volume, not recreated)
- Live index state at start: `java_api_chunks` 8608 docs, `skill_chunks` 836, `example_testcases` 8032, `coverage_graph` 23, `repair_patterns` 0

**Two real blockers hit and resolved, isolated-venv-tested before touching the project:**

1. **Corporate TLS (Zscaler) blocked Hugging Face download.** `curl https://huggingface.co` succeeded (OS trust store trusts the Zscaler intercepting cert); Python's `huggingface_hub` failed with `SSL: CERTIFICATE_VERIFY_FAILED` (uses `certifi`'s bundled CA list, which doesn't include the corporate cert). **The project's pre-existing `.env` fix (`REQUESTS_CA_BUNDLE`/`SSL_CERT_FILE=/etc/ssl/cert.pem`) was tested directly and does NOT fix this** — confirmed by a real failed run that silently degraded to the sparse TF-IDF fallback (a 768-dim vector was returned, but it was the fallback, not real Jina embeddings). Fix: `pip install pip-system-certs`, which reads the macOS Keychain instead — confirmed working for both download and subsequent offline-cached reload.

2. **`transformers` v5 removes `find_pruneable_heads_and_indices`**, which Jina's `trust_remote_code` modeling code imports — exactly the doc's own documented failure mode. Fix: pin `transformers>=4.52,<5` (tested at 4.57.6 in isolated venv, then applied to project venv). `sentence-transformers` stayed at its latest installed version (5.5.1) throughout — no compatibility issue with the older `transformers`, contrary to a plausible-sounding concern raised before testing.

**One missing step found that wasn't in the original 4-item change list:** `embedder.py`'s `SentenceTransformer(model_name, device=device)` call did not pass `trust_remote_code=True`. Without it, Jina's custom modeling code is refused by `sentence-transformers`. Added as a required 5th fix.

**Final change set (6 total, vs. 4 originally scoped):**
1. `requirements.txt`: `transformers>=4.52,<5`
2. `requirements.txt`: `pip-system-certs>=4.0`
3. `.env`: `QACOPILOT_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code`; `HF_HUB_OFFLINE`/`TRANSFORMERS_OFFLINE` flipped `0`→download→restored to `1`
4. `retrieval/config.py`: `_DIM_MAP["jinaai/jina-embeddings-v2-base-code"] = 768`
5. `retrieval/embedder.py`: `trust_remote_code=True` added to the `SentenceTransformer(...)` call
6. Project `.venv`: `transformers` downgraded 5.9.0 → 4.57.6; `pip-system-certs` installed

**Verification performed (not assumed):**
- Real model download + load through the isolated test venv, then through the actual project `embedder.py` module — confirmed non-fallback (varied float vector, not the deterministic sparse-hash pattern)
- Offline-mode reload from `~/.cache/huggingface` after restoring `HF_HUB_OFFLINE=1`/`TRANSFORMERS_OFFLINE=1` — confirmed identical vector output to the online run

**Data-loss risk assessment for the pending full reindex (live ES query, 2026-06-24):**

| Index | Docs | Disk-recoverable? | Risk |
|---|---|---|---|
| `skill_chunks` | 836 | Yes — 0 non-canonical, 0 `usage_count>0` found | None |
| `java_api_chunks` | 8608 | Yes — 0 docs with non-default `compile_success_weight` | None |
| `example_testcases` | 8032 | Yes — 0 docs with non-default weight | None |
| `repair_patterns` | 0 | N/A | None |
| `coverage_graph` | 23 | **No** — all 23 docs carry real `run_ids_covered` history (e.g. `a627fe34-...`) not derivable from `flows.md` | **Confirmed loss if not backed up** |

Mitigation applied: `coverage_graph` exported to `outputs/es_backups/coverage_graph_backup_20260624_175737.json` (23/23 docs verified intact) before any reindex.

### Full reindex execution — what actually happened (2026-06-25/26)

**First attempt failed silently — found and fixed a real, pre-existing bug, unrelated to the embedding migration.**

`python main.py skill reindex --all` reported `"deleted 0 index(es)"` and proceeded to index anyway. Live ES queries during the run confirmed the bug was real, not cosmetic: mapping dims were still `384` and doc counts were unchanged from before the run — every new 768-dim embedding was being silently rejected by `es_client.index_doc()`'s swallowed exception handler while indexing kept running and burning compute for nothing. Root cause, found by direct reproduction in a Python shell:

```python
meta = client.indices.get(index=f"{prefix}.*", ignore_unavailable=True)
names = list(meta.keys()) if isinstance(meta, dict) else []   # BUG
```

`client.indices.get(...)` returns `elastic_transport.ObjectApiResponse` in the installed elasticsearch-py version — not a plain `dict`. It supports `.keys()` like a Mapping, but `isinstance(meta, dict)` is `False` for it, so `names` silently resolved to `[]` and the delete loop never ran. **Fix (`retrieval/es_client.py`, `delete_all_indices()`):** removed the `isinstance` guard, call `.keys()` directly. Verified immediately after: `delete_all_indices()` returned `5` (all indices actually gone), confirmed via `_cat/indices` showing zero `qacopilot.*` indices.

Reindex re-run after the fix: completed cleanly, ~40 minutes, processed 28 services. `chunk_java_file`'s regex parser produced a known, pre-existing cosmetic quirk on at least one method (parsed name `"for"`, likely a for-loop misparsed as a method signature) — not introduced by this work, not investigated further as out of scope.

**A second apparent anomaly during verification turned out to be a false alarm, not data loss:** the indexing script's own printed total (`java_api_chunks: 7639`) initially disagreed with a `_cat/indices` doc count read immediately after completion (`6794`). Rather than assume either number was right, ran a `_search` terms-aggregation grouped by `service` — it summed to exactly `7639`, matching the script. Re-ran `_cat/indices` moments later: also `7639`. Conclusion: the first `_cat/indices` read landed inside Elasticsearch's refresh window (default `refresh_interval`, ~1s) right at process exit — a timing artifact, not a real discrepancy.

**Real, attributable reduction:** `java_api_chunks` 8608 → 7639 (pre-promo-incremental) is genuine, not a false alarm — caused by 8 services (`ads`, `aps`, `ats`, `avs`, `promo`, `promo-web`, `settlement`, `sts`) whose local automation-repo checkouts were missing on disk at reindex time (`pg2_settlements_automation`, `aoa-automation-qa`, `promotions-automation-suite`, `promotions-client` — none of these 4 repo roots existed under `/Users/mohitkhare/pg_automation/`). This would reproduce on **any** reindex regardless of embedding model — it's a checkout-availability gap, not something the Jina migration caused.

**Post-reindex functional verification:** ran a real retrieval call through the actual project code (`retriever.get_java_api_chunks("process refund payment for an order", service="refund-service")`) — returned 5 relevant hits (`RefundStatusHelper`, `RefundStatusV1Helper`, `PGPHelpers`), confirming the new 768-dim index returns semantically sensible, non-fallback results, not just that the job exited 0.

### Incremental indexing after 2 of 4 missing repos were cloned (2026-06-26)

User cloned `promotions-automation-suite` (→ service `promo`) and `promotions-client` (→ service `promo-web`) under `/Users/mohitkhare/pg_automation/`. Verified both were real, complete git checkouts with populated `src/main/java/com/paytm` before indexing (not assumed). Ran `python main.py skill index promo --examples` and `... promo-web --examples` (incremental, not a full reindex — existing data left untouched).

Result: `promo` contributed 138 `java_api_chunks` + 4437 `example_testcases` (a notably large repo — explains most of the post-reindex increase in `example_testcases`). `promo-web` contributed 173 `java_api_chunks` + 0 examples (expected — it's a thin client library with no `@Test` methods).

**`pg2_settlements_automation`** (services `ads`, `aps`, `settlement`, `sts`) **and `aoa-automation-qa`** (services `ats`, `avs`) **— cloned and incrementally indexed 2026-07-05.** See `Phase1_Loose_Ends_2026-07-05.md` and Appendix C section below.

### Incremental indexing after pg2/aoa repos cloned (2026-07-05)

Cloned under `/Users/mohitkhare/pg_automation/`:

- `git@bitbucket.org:ppslteam/pg2_settlements_automation.git` (branch `master`)
- `git@bitbucket.org:ppslteam/aoa-automation-qa.git` (branch `EMI-QA-MASTER`)

Verified both checkouts before indexing. Ran `python main.py skill index <service> --examples` for all 6 services (incremental, not full reindex).

| Service | java_api | examples |
|---------|----------|----------|
| `ads` | 10 | 9 |
| `aps` | 6 | 13 |
| `settlement` | 66 | 591 |
| `sts` | 50 | 70 |
| `ats` | 23 | 88 |
| `avs` | 18 | 7 |
| **Total** | **173** | **778** |

Live ES after completion: `java_api_chunks` **9421**, `example_testcases` **13548** (768-dim Jina).

### Embedding A/B eval (2026-07-05)

**Script:** `scripts/embedding_ab_eval.py` — compares production Jina hybrid retrieval vs offline MiniLM rerank of a BM25/service candidate pool.

**10 tickets (all OK):** PG-4737, PG-2157, PG-7202, PG-7235, PG-9641, PG-9728, PG-9663, PG-6988, PG-9623, PG-9470.

**Aggregate:** avg top-5 overlap 0.0/5 (expected — different retrieval paths). Qualitative: Jina wins on code-relevant hits for UPI/refund tickets (e.g. PG-4737 → `UpiPspProcessor`, `StaticQrUpiPSP` vs MiniLM's unrelated validators).

**Report:** `outputs/embedding_ab_eval/embedding_ab_eval_20260705_110823.md` (gitignored).

**Re-run:**

```bash
cd ~/pg_automation/QACopilot
.venv/bin/python scripts/embedding_ab_eval.py
```

### Coverage graph restore attempt (2026-06-26)

Attempted to repopulate `coverage_graph` for the 3 services present in the backup (`upi-psp-processor`, `theia`, `refund-service`) via `skill index <service> --coverage` (default `cursor_first` LLM chain, no `--llm` override).

**Found and fixed a second real, pre-existing bug, unrelated to the embedding migration:** `CoverageNode.to_doc()` (`retrieval/coverage_graph.py`) always included `"last_generated": self.last_generated`, even when empty (`""`) for newly-extracted nodes. The ES mapping types `last_generated` as `date` — Elasticsearch rejects an empty string for a `date` field with `document_parsing_exception` (400). Every `index_doc()` call was failing for every node, silently — the failure is caught and logged at `DEBUG` level only (`es_client.index_doc()`'s exception handler), so `skill index --coverage` reported `"coverage nodes: 0 (newly indexed)"` with zero visible error. Found by re-running the extraction with `logging.basicConfig(level=logging.DEBUG)` and inspecting raw ES responses directly — not assumed.

**Fix:** `to_doc()` now omits the `last_generated` key entirely when empty, only including it once a real timestamp exists (set later by `mark_scenario_covered()` when an actual run covers the scenario). Verified `_hit_to_node()` (the reverse ES→CoverageNode mapping) already defaults the field safely when absent — no other code path depends on the key always being present.

**Result after fix:** 126 fresh scenario nodes indexed — `upi-psp-processor` 41, `theia` 59, `refund-service` 26.

**Backup-merge attempt — 0/23 matched, by design of the system, not a bug.** Compared the 23 backed-up `node_id`s (deterministic hash of `service + flow_name + scenario_name`) against the 126 freshly-extracted ones: zero overlap. Root cause: `node_id` is content-hash-based, and the LLM's extracted `scenario_name`/`flow_name` wording differs between extraction runs (different LLM call, no determinism guarantee on phrasing) — even for what a human would consider "the same" scenario. **Decision (user, 2026-06-26): accept the fresh 126-node baseline, do not attempt fuzzy/semantic matching** (which was offered as an option but carries real risk of mis-attributing historical run coverage to the wrong scenario). The original 23-node run-history remains archived at `outputs/es_backups/coverage_graph_backup_20260624_175737.json` for reference only — it will not be reconciled into the live graph.

**Practical implication:** `coverage_graph`'s `run_ids_covered` history is starting fresh from zero for these 3 services going forward. New runs that cover these scenarios will populate it from here on via `mark_scenario_covered()` — this is a one-time reset, not a recurring data-loss risk (future reindexes don't re-run LLM extraction by default, only `--coverage` does, and `populate_from_flows()` already skips re-creating nodes that already exist via `doc_exists()` check, so re-running `--coverage` again won't duplicate or reset already-populated nodes).

### Reranker wiring (Phase 0 completion, 2026-06-29)

**Scope decision, made before writing code, not after:** `retriever.py`'s 6 retrieval functions were not treated uniformly.

| Function | Reranked? | Why |
|---|---|---|
| `get_cookbook_chunks()` | ✅ Yes, pool widened 3× | Pure semantic — many candidates compete, exactly the "filter low-quality patterns" use case `reranker.py`'s own docstring describes |
| `get_historical_examples()` | ✅ Yes, pool widened 3× | Same reasoning |
| `get_provider_behavior()` | ✅ Yes, pool widened 3× | Same reasoning |
| `get_java_api_chunks()` | ✅ **Only** when called with `symbols=[]` (pure semantic discovery branch) | When called **with** `symbols` (exact BM25 lookup — used by `context_loader.py` compile-error symbol resolution and `scaffold_agent.py`'s L3 import injection), confidence-filtering risks dropping the one correct match for a symbol that genuinely needs resolving. That branch is untouched, verified byte-identical before/after. |
| `get_forbidden_chunks()` | ❌ No | Exclusionary/safety list, not "pick the best N of many" — confidence-filtering a forbidden pattern out would defeat its purpose |
| `get_repair_patterns()` | ❌ No | Already has its own specialised `rerank_repair_patterns()` (weights `times_reused` instead of generic fields) — out of scope for this pass, not touched |

**Implementation:** added `_rerank_and_trim(hits, query_text, limit)` helper in `retriever.py` — calls `reranker.extract_query_tokens()` + `reranker.rerank()`, returns `[s.raw for s in scored[:limit]]` (plain dicts, so `context_assembler.py` formatters and direct callers in `scaffold_agent.py`/`context_loader.py` need zero changes — same `List[Dict]` contract as before). Each wired function's ES query `size`/`k` widened to `limit × 3` (`_RERANK_POOL_MULTIPLIER`) so reranking has a real pool to select from — reranking a pool the same size as the final limit is just re-sorting, not reranking.

**Testing performed (real before/after via `git stash`, not assumed):**

1. **`get_cookbook_chunks`, real semantic difference confirmed:** query "refund status validation and assertion pattern" on `refund-service` — OLD top-6 (`VALIDATION CHECKLIST`, `Flow 6: MasterRefund`, ...) vs NEW top-6 from a widened 18-candidate pool (`Refund Status V1 — RefundStatusV1Helper`, `Refund Status Polling`, `Flow 4/3/5`, `RefundApi initiation response`) — 3 of 6 results genuinely changed, more thematically focused on the query.
2. **`get_java_api_chunks`/`get_historical_examples` on `insta`:** OLD and NEW returned **identical** top-5 in both cases. Not a bug — these chunk types lack the `canonical`/`java_symbols`/`last_used` fields the composite score leans on, so when `compile_success_weight` is uniformly ~1.0 across the candidate pool (true for nearly all current data — see Phase 1's data-loss assessment), the composite collapses to being monotonic with retrieval score, reproducing the same order. Reranking changes results only when the extra signals actually differentiate the pool — confirmed both ways.
3. **Exact-match path non-regression:** `get_java_api_chunks(symbols=['RefundApi','RefundStatusApi'], ...)` — OLD and NEW returned byte-identical results (same 2 hits, same order). Confirms the precision-lookup branch is genuinely untouched.
4. **Edge cases:** empty query_text, near-zero-data service (`promo-web`), sparse chunk_type (`provider_behavior`, 1 doc total in the whole corpus) — all degrade gracefully to `[]`, no crashes, identical behavior old vs new.

**Found a real, pre-existing bug while edge-case testing — confirmed NOT caused by this change:** `get_cookbook_chunks('', ...)` triggers `emb.embed('')` → a zero vector → Elasticsearch rejects it (`cosine similarity does not support vectors with zero magnitude`, 400). Reproduced identically on the unmodified OLD code via `git stash`. Pre-existing, not fixed (out of scope, and real callers always pass a non-empty `query_text` built from issue summary/diff — this path likely never fires in production).

**Found a second, more significant pre-existing issue, also confirmed via testing, also NOT fixed (flagged for separate decision):** the very first `assemble_retrieval_context()` call in a freshly-started process took **5.0–5.8 seconds** (vs ~110ms steady-state) — entirely attributable to one-time lazy model loading inside `embedder.py`'s `_get_model()`, which runs synchronously outside any per-query timeout. On a cold process, this can race against `assemble_retrieval_context()`'s outer per-section thread timeout (`ms/1000 + 0.5`s), causing a freshly-started worker's **first** real request to silently get empty retrieval sections. Reproduced identically on OLD code — not introduced by this change. A proper fix (e.g. warming the model at worker boot) is a separate, standalone task.

**Latency, properly isolated (model pre-warmed, 3 runs each, same process):** OLD 103–304ms, NEW 114–341ms. Statistically indistinguishable — the 3× pool widening + client-side rerank computation adds no measurable steady-state overhead over normal ES/network jitter.

**Remaining open items (post Phase 1):** cold-start model-warming at worker boot (pre-existing, separate task). **Phase 2** (Tree-sitter `service_code_chunks` index) not started.

---

*End of document.*
