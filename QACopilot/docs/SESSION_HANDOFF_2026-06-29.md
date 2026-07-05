# Session Handoff — 2026-06-29

**Session scope:** Semantic RAG × QACopilot integration — Phase 1 (embedding upgrade) + Phase 0 (reranker wiring), both now complete.

**Full detail / evidence / exact test results:** `new_doc/Semantic_RAG_QACopilot_Integration_Plan.md` (Appendix C has the complete implementation log — every claim below is backed by a real before/after test in that file, not assumed).

**Branch:** `embedder_update_29thJune_2026`

---

## What Was Built This Session

### Phase 1 — Embedding model upgrade (COMPLETE, committed)

**Goal:** Replace general-text embeddings with a code-trained model for better Java identifier matching.

- `QACOPILOT_EMBEDDING_MODEL`: `all-MiniLM-L6-v2` (384-dim) → `jinaai/jina-embeddings-v2-base-code` (768-dim)
- Files changed: `requirements.txt` (`transformers>=4.52,<5`, `pip-system-certs>=4.0`), `.env`, `retrieval/config.py` (`_DIM_MAP`), `retrieval/embedder.py` (`trust_remote_code=True`)
- Full `skill reindex --all` run — all 5 ES indices recreated at 768 dims, re-embedded from disk across 28 services
- **Already committed** in `6c17a6e "PGQA-519 adding Jina and updating indexes"`

**2 real, pre-existing bugs found and fixed along the way (unrelated to the embedding change itself, found via direct reproduction, not assumed):**

1. `retrieval/es_client.py::delete_all_indices()` — `isinstance(meta, dict)` check silently failed against `elastic_transport.ObjectApiResponse` (the actual return type in the installed elasticsearch-py), so deletes were always a no-op. Fixed: call `.keys()` directly.
2. `retrieval/coverage_graph.py::CoverageNode.to_doc()` — always sent `"last_generated": ""` into an ES `date`-typed field; ES rejects empty string for `date` fields (`document_parsing_exception`), silently failing every coverage-node insert. Fixed: omit the key entirely when empty.

**Coverage graph restore attempt:** old `coverage_graph` (23 docs, real run-history) was wiped by the reindex (dims change requires index recreation). Backed up first (`outputs/es_backups/coverage_graph_backup_20260624_175737.json`). Re-ran `--coverage` extraction for the 3 services in the backup (`upi-psp-processor`, `theia`, `refund-service`) → 126 fresh nodes. **0/23 old node_ids matched the fresh extraction** (LLM wording isn't deterministic across runs, so content-hash IDs differ) — accepted as a fresh baseline per user decision; old backup kept for reference only, not merged in.

**2 of 4 missing service repos cloned + incrementally indexed (2026-06-26):** `promotions-automation-suite` (→ service `promo`, +138 java_api +4437 examples) and `promotions-client` (→ `promo-web`, +173 java_api, 0 examples — thin client lib). **Remaining 2 repos completed 2026-07-05** — see `docs/Phase1_Loose_Ends_2026-07-05.md`.

---

### Phase 0 — Reranker wiring (COMPLETE, **not yet committed**)

**Goal:** Replace the crude ES-side `sort: [{"compile_success_weight": "desc"}, "_score"]` two-level sort with `reranker.py`'s composite confidence score (already written, was never called from anywhere).

**File changed:** `platform/qacopilot/retrieval/retriever.py` only.

**Wired (4 of 6 functions) — widened ES pool to `limit × 3`, then `reranker.rerank()` + trim:**
- `get_cookbook_chunks()`, `get_historical_examples()`, `get_provider_behavior()` — always
- `get_java_api_chunks()` — **only** when called with `symbols=[]` (pure semantic branch)

**Deliberately left untouched:**
- `get_java_api_chunks()` with `symbols` populated (exact BM25 symbol/import lookup, used by `context_loader.py` and `scaffold_agent.py`'s L3 import injection) — confidence-filtering risks dropping the one correct match
- `get_forbidden_chunks()` — exclusionary safety list, must never be filtered by relevance
- `get_repair_patterns()` — already has its own specialised `rerank_repair_patterns()`, out of scope this pass

**Real before/after testing done (via `git stash`, live ES data):**
- Cookbook query showed genuine improvement — 3 of 6 top results changed, more thematically relevant (widened pool surfaced better candidates than ES's native top-6)
- Examples/java_api semantic paths sometimes returned identical results old vs new — correct behavior when `compile_success_weight`/`canonical` don't differentiate the pool (true for ~100% of current data, see below)
- Exact-match symbol path confirmed byte-identical old vs new
- Latency: warm-model steady state ~103–121ms (OLD) vs ~114–115ms (NEW) — no meaningful regression

**2 issues found during testing, neither fixed (out of scope), both confirmed pre-existing via `git stash`:**
1. `get_cookbook_chunks('', ...)` → zero embedding vector → ES rejects (`cosine similarity does not support vectors with zero magnitude`). Harmless in practice — real callers never pass empty `query_text`.
2. **More significant:** a freshly-started process's *first* `assemble_retrieval_context()` call takes 5.0–5.8s (one-time model load inside `embedder.py`, runs synchronously, no timeout). This can race against the outer per-section thread timeout and cause a worker's first real request to get silently empty retrieval sections. Not fixed — needs a separate task (e.g. warm the model at worker boot).

---

### 3 more restoration gaps found AFTER the above was written — KIL data was also wiped

While updating `docs/KIL_Phase1_to_Phase4.md` for accuracy, found that the dims-change reindex
wiped 3 more things a plain `skill reindex --all` does **not** restore (checked live ES counts
against that doc's documented numbers — found `run_id:golden_v1` count = 0, framework chunk_types
count = 0 — did not assume restoration just because the main reindex succeeded):

1. **Phase 1 framework knowledge** (`knowledge/framework/*.yaml` → ES) — 0 chunks present. Fixed: `python main.py skill index-framework` (YAMLs already on disk, no re-scan needed) → restored exactly 1433 chunks, matching the doc's original count.
2. **Phase 3 golden tests** (`run_id=golden_v1` in `example_testcases`) — 0 chunks present. Fixed: `python main.py skill index-golden-tests` → 28 chunks restored (1 pre-existing method-not-found skip, unrelated).
3. **Phase 7 coverage ontology** (32 business invariants from `knowledge/coverage/ontology.yaml`, a *different* mechanism from this session's flows.md-based `coverage_graph` restore) — 0 present, separate from the 126 flows.md nodes. Fixed: `python main.py knowledge build-coverage` → 32/31/1/0 (total/covered/partial/missing), exact match to documented state. Both datasets now coexist in `coverage_graph` (different `node_id` schemes, no collision).

**Takeaway for next session: a full `skill reindex --all` after a dims/model change does NOT cover framework knowledge, golden tests, or coverage ontology — all 3 need their own explicit re-run.** Worth considering folding this into one documented "post-reindex checklist" command sequence.

---

### Golden Test Review — reviewer identity + audit trail (COMPLETE, not committed)

**Trigger:** While fixing docs, found the review API never captured *who* approved/rejected a
golden test or *when* — `reviewer_notes` was empty on all 24 approved entries, and
`review_log.yaml` (referenced throughout `docs/GoldenTest_Update_Guide.md`) didn't exist on disk.
Checked code directly (not assumed): `POST /knowledge/candidates/{rank}/review` only ever took
`decision` + `notes`, no identity field, no timestamp. Confirmed via full read of
`GoldenTestReview.tsx` that the frontend has zero reviewer-identity input anywhere.

**Decision (user):** build a real UI input field (not auto-derive from `.env`), since multiple
reviewers may use this in future.

**What was built — 6 files, frontend + backend:**
- `frontend/src/lib/reviewerIdentity.ts` (new) — localStorage get/set, same pattern as existing `orchestratorAuth.ts`
- `frontend/src/lib/types.ts`, `lib/api.ts`, `hooks/useKnowledge.ts` — thread a `reviewer: string` field through
- `frontend/src/pages/GoldenTestReview.tsx` — **page-level** (not per-card) name/email input, persisted in localStorage after first entry; Approve/Reject/Skip buttons disabled until filled; "Reviewed by X" shown once a candidate is decided
- `platform/qacopilot/orchestrator/app.py` — `CandidateReviewRequest.reviewer: str = ""` (defaulted, backward compatible); `review_candidate()` now stores `reviewed_by`/`reviewed_at` on the candidate entry; new `_append_review_log()` helper (atomic tmp+rename, same pattern as existing `_save_candidates()`) appends one entry per action to `review_log.yaml`
- `knowledge/golden_tests/review_log.yaml` (new) — created empty (`[]`); **no retroactive backfill** — checked `reviewer_notes` (empty on all entries) and git history (only 2 bulk commits, no per-test granularity) as possible data sources first, found nothing usable, did not invent fake data

**Also fixed while verifying — pre-existing, unrelated to this feature:**
- `docs/KIL_Phase1_to_Phase4.md` said rejection reason was "mandatory" — checked `GoldenTestReview.tsx`, the label literally says "Reason (optional)" and nothing validates it. Corrected.
- Stale approved-candidate counts (`23/50`, `27 indexed`) → corrected to verified `24/50`, `28 indexed`.
- `docs/GoldenTest_Update_Guide.md` Scenario 1 described manual YAML editing as the primary approval method — **verified this was never true**; the real mechanism is the UI hitting the REST API. Rewrote Scenario 1 with the UI flow as primary, manual YAML edit demoted to an "advanced/bulk-only" fallback with an explicit warning that manual edits don't auto-populate `review_log.yaml`.
- 3 broken CLI command examples in the same doc (`skill index --golden` → `skill index-golden-tests`; `extract-behavioral GT-005` → `extract-behavioral --rank 5`) — verified exact syntax against `commands/skill.py`/`commands/knowledge.py` source before fixing.

**Verification performed (not assumed):**
- Frontend: `node node_modules/vite/bin/vite.js build` — clean, no TS errors (one pre-existing chunk-size warning, unrelated)
- Backend: imported `orchestrator.app` directly, confirmed `_append_review_log`/`_review_log_path` exist, confirmed `CandidateReviewRequest` has the new field
- **Isolated end-to-end test** — monkey-patched `_candidates_path()`/`_review_log_path()` to temp files (never touched real `candidates_top50.yaml`), called `review_candidate()` directly: candidate entry got `reviewed_by`/`reviewed_at`, `review_log.yaml` got a correctly-shaped entry (`golden_id: GT-099` matching the verified `f"GT-{rank:03d}"` format from `extract_behavioral.py`)
- Backward compatibility: `CandidateReviewRequest.model_validate({"decision": "rejected", "notes": "..."})` (no `reviewer` key at all) — no crash, defaults to `""`

**Not yet done:** frontend needs a rebuild deployed if the orchestrator is serving a previously-built static bundle elsewhere (this session's build output is already in `platform/qacopilot/static/`, picked up by git status as changed asset files).

---

## Current System State (verified live, 2026-06-29, after all restorations above)

```
qacopilot.skill_chunks       933 docs   (768-dim; includes 78 framework + 119 domain-YAML chunks)
qacopilot.java_api_chunks    9421 docs  (768-dim; includes pg2/aoa services indexed 2026-07-05)
qacopilot.example_testcases  13548 docs (768-dim; includes 28 golden, run_id=golden_v1)
qacopilot.coverage_graph     158 docs   (768-dim; 126 flows.md auto-discovered + 32 business-invariant)
qacopilot.repair_patterns    0 docs     (runtime-only, unchanged)
```

### Git state
```
Branch: embedder_update_29thJune_2026
Already committed (6c17a6e): Phase 1 embedding migration — requirements.txt, .env,
  config.py, embedder.py, coverage_graph.py, es_client.py, docs/*.md, RUNBOOK.md

NOT YET COMMITTED (verified via `git status --short`, 2026-06-29):
  M  RUNBOOK.md                                          ← KIL post-reindex checklist note
  M  docs/GoldenTest_Update_Guide.md                      ← Scenario 1 rewrite + command fixes
  M  docs/KIL_Phase1_to_Phase4.md                          ← reviewer step, count fixes
  M  new_doc/Semantic_RAG_QACopilot_Integration_Plan.md    ← Appendix C reranker log
  M  platform/qacopilot/orchestrator/app.py                ← review_candidate() + _append_review_log
  M  platform/qacopilot/retrieval/retriever.py             ← reranker wiring
  M  frontend/src/{hooks/useKnowledge.ts, lib/api.ts, lib/types.ts, pages/GoldenTestReview.tsx}
  M  knowledge/coverage/{gaps,ontology,scenario_matrix}.yaml  ← regenerated by `build-coverage`
  M  platform/qacopilot/static/index.html                  ← frontend rebuild output
  D  platform/qacopilot/static/assets/index-Bwx3drc2.js    ← old build artifact, replaced
  ?? docs/SESSION_HANDOFF_2026-06-29.md                    ← this file
  ?? frontend/src/lib/reviewerIdentity.ts                  ← new
  ?? knowledge/golden_tests/review_log.yaml                ← new, empty
  ?? platform/qacopilot/static/assets/index-Dl96Ku16.js    ← new build artifact
```

**Action needed:** review the full diff above and commit. Two logically separate changesets are
mixed in the working tree (Phase 0 reranker wiring vs. golden-test reviewer-identity feature) —
consider splitting into 2 commits if a clean history matters.

---

## What's Pending

| Item | Status |
|---|---|
| A/B eval — old vs new embedding model on 10 representative Jira tickets | **Done 2026-07-05** — `RUNBOOK.md` Step 8b; report in `outputs/embedding_ab_eval/` |
| Clone `pg2_settlements_automation` + `aoa-automation-qa`, incrementally index 6 services | **Done 2026-07-05** — +173 java_api, +778 examples; see `docs/Phase1_Loose_Ends_2026-07-05.md` |
| Cold-start model-warming fix (worker boot pre-warm) | Found, not fixed, no task created yet |
| Commit all uncommitted changes (see git state above — consider 2 separate commits) | Pending review |
| Deploy/restart orchestrator to pick up the new frontend build (reviewer-identity UI) | Not done — only built locally to `platform/qacopilot/static/` |
| Phase 2 (Semantic RAG's Tree-sitter microservice-code chunker) | Not started — de-risked (no real Bitbucket-access blocker, public `tree-sitter-java` grammar suffices), but ~2-3 weeks effort, separate decision |

---

## Key Files To Know

| File | What |
|---|---|
| `new_doc/Semantic_RAG_QACopilot_Integration_Plan.md` | **The** reference doc — full gap analysis, migration plan, Appendix C implementation log with every test result |
| `platform/qacopilot/retrieval/retriever.py` | All 6 retrieval functions; `_rerank_and_trim()` helper, `_RERANK_POOL_MULTIPLIER = 3` |
| `platform/qacopilot/retrieval/reranker.py` | The composite-confidence reranker — now actually called |
| `platform/qacopilot/retrieval/embedder.py` | `trust_remote_code=True` for Jina; lazy-loaded singleton (source of the cold-start issue) |
| `outputs/es_backups/coverage_graph_backup_20260624_175737.json` | Old 23-doc run-history backup — reference only, not merged into live graph |
| `docs/ES_Indexing_Rulebook.md`, `docs/ElasticsearchSetup.md`, `RUNBOOK.md` | Updated with Jina model setup, TLS fix, reindex warnings |
| `frontend/src/lib/reviewerIdentity.ts` | New — reviewer name/email localStorage persistence |
| `platform/qacopilot/orchestrator/app.py` (`_append_review_log`) | New — auto-writes `knowledge/golden_tests/review_log.yaml` on every golden-test review action |
| `knowledge/golden_tests/review_log.yaml` | New, empty (`[]`) — no retroactive backfill, starts fresh from 2026-06-29 |
| `docs/Phase1_Loose_Ends_2026-07-05.md` | Phase 1 completion log — repo clones, 6-service incremental index, A/B eval |
| `scripts/embedding_ab_eval.py` | Re-runnable Jina vs MiniLM eval on Jira tickets |

---

## Startup Commands (if restart needed)

```bash
colima start
docker start qacopilot-elasticsearch qacopilot-kafka

cd /Users/mohitkhare/pg_automation/QACopilot
set -a && source .env && set +a

# Verify
curl http://localhost:9200/_cluster/health
.venv/bin/python -c "
import sys; sys.path.insert(0, 'platform')
from qacopilot.retrieval.embedder import embed
print('dims:', len(embed('test')))   # expect 768
"
```

---

*Handoff created: 2026-06-29*
*Updated same day: added Golden Test Review reviewer-identity + audit-trail feature (frontend + backend, isolated end-to-end tested), 3 KIL doc accuracy fixes.*
*Next session: review/commit the full diff (2 logical changesets — reranker wiring, reviewer-identity feature), deploy the new frontend build, then Phase 2 or cold-start fix.*
*Updated 2026-07-05: Phase 1 loose ends complete — see `docs/Phase1_Loose_Ends_2026-07-05.md`.*
