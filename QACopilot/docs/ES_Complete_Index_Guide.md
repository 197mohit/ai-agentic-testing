# QACopilot — Elasticsearch Complete Index Guide
## From Zero to Learning Loop

**Purpose:** Single reference document — every ES index, every CLI command, every automatic trigger, in exact execution order. No assumptions.

---

## 6 ES Indices — What They Store

```
qacopilot.skill_chunks        — cookbook patterns, flows, forbidden rules, compile traps,
                                assertion patterns, framework architecture, constants
                                (weight field: compile_success_weight)
                                (sort in retrieval: compile_success_weight desc)

qacopilot.java_api_chunks     — Java method contracts from pgp_automation + framework
                                (weight field: compile_success_weight)
                                (sort in retrieval: compile_success_weight desc)

qacopilot.example_testcases   — historical test method bodies + golden tests (Phase 3)
                                (field: run_id — golden tests have run_id=golden_v1)
                                (field: compile_success_weight)

qacopilot.repair_patterns     — successful compile-repair patches (broken → fixed code)
                                (field: resolved, times_reused)
                                (runtime-only — preserved by reindex --full)

qacopilot.coverage_graph      — testable scenario nodes (covered + uncovered)
                                (field: test_exists, business_importance)
                                (sort in retrieval: compile_success_weight desc)

qacopilot.service_code_chunks — microservice Java method bodies (Phase 2, 2026-07-05)
                                Source: configs/services.yaml → local_path
                                (e.g. ~/pgRepos/refund-service, NOT skill folder)
                                (field: content, method_name, class_name, body_checksum)
```

---

## FLOW DIAGRAM — Full Pipeline

```
┌─────────────────────────────────────────────────────────────────────────┐
│                    STEP 0 — Infrastructure Start                         │
│  colima start + docker start qacopilot-elasticsearch                     │
│  → ES running on localhost:9200                                          │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│            STEP 1 — Index Creation (orchestrator startup)                │
│  python main.py serve   OR   python main.py skill index <svc>           │
│  → ensure_indices() called automatically                                 │
│  → Creates all 6 indices if absent (no-op if already exist)             │
│  Indices created: skill_chunks, java_api_chunks, example_testcases,     │
│                   repair_patterns, coverage_graph, service_code_chunks   │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│         STEP 2 — KIL Phase 1: Framework Intelligence                     │
│  python main.py skill scan-framework                                     │
│  → Scans pgp_automation + autumn Java source                            │
│  → Writes knowledge/framework/*.yaml (disk only)                        │
│  → If ES available: calls index_framework_knowledge() automatically     │
│     skill_chunks  ← compile_traps, assertion_patterns,                  │
│                      test_architecture, constants_map                    │
│     java_api_chunks ← api_surface.yaml (priority classes only)          │
│                                                                          │
│  If ES was DOWN during scan, re-index later:                             │
│  python main.py skill index-framework                                    │
│  → index_framework_knowledge() only (no re-scan)                        │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│         STEP 3 — Service Skill Index                                     │
│  python main.py skill index <service>    [e.g. insta, merchant-status]  │
│  → ensure_indices() called first                                         │
│  → index_service(service) called                                         │
│     skill_chunks   ← cookbook.md, flows.md,                             │
│                       business_invariants.yaml, coverage_ontology.yaml, │
│                       validation_hierarchy.yaml                          │
│     java_api_chunks ← java-api-index.yaml canonical classes             │
│                       (compile_success_weight=1.0, canonical field N/A) │
│  → Optionally: --coverage flag → populate_from_flows() via LLM         │
│     coverage_graph ← service-specific scenario nodes                    │
│  → Optionally: --examples flag → index_examples()                       │
│     example_testcases ← existing pgp_automation @Test methods           │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│         STEP 4 — KIL Phase 2: Score Tests (disk only)                   │
│  python main.py skill score-tests                                        │
│  → Reads testsuite/Passed_Suites/*.xml + pgp_automation test Java       │
│  → Writes knowledge/golden_tests/candidates_top50.yaml (disk only)     │
│  → NO ES operation                                                       │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│         STEP 5 — KIL Phase 3: Human Review + ES Index                   │
│  Open http://localhost:5173/ui/knowledge                                 │
│  → Human approves ≥20 candidates (UI writes review_status to disk)     │
│  → NO ES operation during review                                         │
│                                                                          │
│  After review complete:                                                  │
│  python main.py skill index-golden-tests                                 │
│  → index_golden_tests() called                                           │
│  → Reads candidates_top50.yaml (review_status=approved)                 │
│  → Finds Java method body in pgp_automation                             │
│  example_testcases ← approved golden tests                              │
│                       (run_id=golden_v1, compile_success_weight=1.0)    │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│         STEP 6 — KIL Phase 4: Behavioral Extraction (disk only)         │
│  python main.py knowledge extract-behavioral --all-approved             │
│  → Reads approved candidates, calls LLM per method                      │
│  → Writes knowledge/golden_tests/behavioral/GT-*.yaml (disk only)      │
│  → NO ES operation                                                       │
│  → These YAMLs injected into QA plan prompt via _golden_patterns_       │
│    section() in prompt_builder.py (disk-read, not ES)                   │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│         STEP 7 — KIL Phase 7: Coverage Ontology                         │
│  python main.py knowledge build-coverage                                 │
│  → Reads knowledge/business/**/*.yaml + behavioral/*.yaml               │
│  → Writes knowledge/coverage/ontology.yaml + gaps.yaml +               │
│    scenario_matrix.yaml (disk)                                           │
│  → THEN calls populate_from_ontology() automatically                    │
│    coverage_graph ← 32 business invariant scenario nodes                │
│                     (service=global, test_exists=covered/partial/false) │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│         STEP 7b — Phase 2: Microservice Source Code (manual)            │
│  python main.py skill index-service-code <svc> --replace                │
│  python main.py skill index-service-code <svc> --incremental            │
│  python main.py skill index-service-code --all                          │
│  → Reads ~/pgRepos/<svc> (configs/services.yaml local_path)             │
│  → Tree-sitter chunks src/main/java/** method bodies                    │
│    service_code_chunks ← microservice implementation (NOT automation)   │
│  → Included in: skill reindex --all --full                              │
│  → Env: QACOPILOT_RETRIEVAL_SERVICE_CODE_ENABLED=true                   │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│                    ← ES FULLY SEEDED →                                   │
│  All 6 indices populated. System ready for ticket runs.                  │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│                  TICKET RUN — Per Jira Ticket                            │
│  python main.py run PG-XXXX --full --llm claude                         │
│  OR batch: python main.py batch PG-XXX PG-YYY                           │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│   diff_worker (Kafka: repo.ready → diff.done)                           │
│   Phase: DIFF_SUMMARY (Haiku tier)                                       │
│   → Git diff + LLM summary                                               │
│   → NO ES write operation                                                │
│   → diff_summary passed to qa_worker                                    │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│   qa_worker → ContextTestAgent (Kafka: diff.done → qa.plan.done)        │
│   [corrected 2026-07-01 — was "qa.done"; real topic per configs/        │
│    kafka.yaml + qa_worker.py:23 (topic_out=get_topic("qa_plan_done"))   │
│    is "qacopilot.qa.plan.done"]                                          │
│   Phase: CONTEXT_TEST_PLAN (Sonnet tier)                                 │
│   → Reads from ES (retrieval): skill_chunks, java_api_chunks,           │
│     example_testcases (via assemble_for_phase("qa_plan", ...))          │
│   → Generates 7-section QA plan + REASONING block (Phase 9)            │
│   → NO ES write operation                                                │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│   scaffold_agent (Kafka: qa.plan.done → scaffold.done)                   │
│   [corrected 2026-07-01 — was "qa.done"; also note ScaffoldWorker         │
│    actually listens on TWO topics (scaffold_worker.py:16):               │
│    qa_plan_done AND generation_requested, not just one]                  │
│   Phase: TESTCASE_GENERATION (Sonnet tier)                               │
│   → Reads from ES (retrieval): java_api_chunks + learned overlay        │
│   → Generates Java test code → compile → PR                             │
│                                                                          │
│   ES WRITES during scaffold (in order):                                  │
│                                                                          │
│   [A] IF compile_ok=True                                                  │
│       AND QACOPILOT_RETRIEVAL_ENABLED=true                               │
│       AND QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=true:                     │
│       mark_scenario_covered_async()                                       │
│       coverage_graph ← update test_exists=True for matched scenario     │
│       (Default: SKIPPED — both flags are false unless explicitly set)    │
│                                                                          │
│   [B] IF compile_ok=True                                                 │
│       AND QACOPILOT_RETRIEVAL_ENABLED=true                               │
│       AND QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED=true:                     │
│       index_generated_examples_async()                                   │
│       example_testcases ← new test method body (compile_success=True)   │
│       (Default: SKIPPED — both flags are false unless explicitly set)    │
│                                                                          │
│   [C] IF compile repair loop fired                                        │
│       AND QACOPILOT_RETRIEVAL_ENABLED=true                               │
│       AND QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED=true:               │
│       index_repair_pattern_async()                                        │
│       repair_patterns ← broken+fixed code pair                          │
│       (Default: SKIPPED — both flags are false unless explicitly set)    │
│                                                                          │
│   [D — LEARNING LOOP] IF run_id + write + implement + not demo_mode:    │
│   See Learning Loop section below ↓                                      │
└────────────────────────────┬────────────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────────────┐
│   memory_worker (Kafka: deployment.completed / deployment.failed →      │
│                          memory.updated)                                  │
│   [corrected 2026-07-01 — "deployment.done" is not a real topic; no such │
│    name exists in configs/kafka.yaml. MemoryWorker.topic_in (memory_     │
│    worker.py:17-20) is actually a list: deployment_completed AND         │
│    deployment_failed both trigger it]                                    │
│   Phase: MEMORY_UPDATE (Haiku tier)                                      │
│   → Updates skills/services/<svc>/memory.md (disk only)                 │
│   → NO ES operation                                                      │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## LEARNING LOOP — Step D in Detail

Triggered inside `scaffold_agent.py` after every real scaffold run.
Condition: `run_id AND write AND implement AND impl_map is not None AND NOT demo_mode`

```
scaffold run completes
        ↓
P0: skill_feedback_collector.collect_and_save()
    → outputs/runs/<run_id>/skill_feedback.json
    → Contents: compile_ok, missing_symbols, forbidden_hits,
                stub_methods, code_validation_failures, fingerprints
    → Returns None if NO failures (P1 + P2 skip when None)
    → NO ES operation
        ↓
P3: skill_overlay_updater.update_overlay_after_run()
    → learned/minimal-api-overrides.yaml confidence update
    → compile_ok=True  → successful_uses++ for active overlay entries
    → compile_ok=False → confidence decay/recurrence for missing symbols
    → NO ES operation (confidence update is disk-only)
        ↓
[ONLY if P0 returned a path — failures exist]:
        ↓
P1: skill_patch_proposer.propose_and_save()
    → Reads skill_feedback.json missing_symbols
    → Resolves each symbol to Java file path in pgp_automation
    → Writes new entry to learned/minimal-api-overrides.yaml:
        path, section, confidence=0.75, chunk_ids=[...] ← NEW FIELD (our fix)
    → chunk_ids computed via chunk_java_file() — ES independent
    → Then: index_overlay_additions_async()
        java_api_chunks ← new Java method contracts
                          (compile_success_weight=0.40, canonical=False)
        ↓
P2: review_queue_manager.generate_review_suggestions()
    → Writes learned/review/<type>_<ticket>_<hash>.md
    → Types: forbidden_token, missing_symbols, validation_failure
    → NO ES operation
        ↓
[Always — regardless of P0 result]:
        ↓
P6: skill_overlay_pruner.prune_stale_entries()
    → Loads minimal-api-overrides.yaml
    → MIGRATION (first run): _backfill_chunk_ids() ← NEW (our fix)
        For legacy entries missing chunk_ids:
        → Parse Java file → compute chunk_ids → save to overlay YAML
    → Prune condition: confidence < 0.10 OR (occ >= 6 AND uses == 0)
    → For pruned entries: collect stored chunk_ids
    → Write pruned overlay to disk
    → _delete_chunks_from_es() ← NEW (our fix)
        java_api_chunks ← DELETE pruned chunks by chunk_id
        (ES unavailable → warning log, skip)
        ↓
P7: skill_auto_promoter.auto_promote_if_configured()
    → Only fires if skill-config.yaml has auto_promote: true
    → Condition: confidence >= 0.90 AND successful_uses >= 5
    → Appends to canonical java-api-index.yaml
    → Removes from overlay (disk)
    → Writes promotion-log.yaml
    → _update_promoted_in_es() ← NEW (our fix)
        java_api_chunks ← UPDATE compile_success_weight=1.0
        (uses stored chunk_ids — no Java file parsing)
        (canonical field NOT set — not used for java_api_chunks retrieval)
        (ES unavailable → warning log, skip)
        ↓
P8: skill_forbidden_learner.update_forbidden_candidates()
    → Scans last 30 skill_feedback.json files
    → Tracks (method_name, class_name) forbidden violation count
    → When count >= 3 runs: writes forbidden-tokens-candidates.yaml
    → Then: index_forbidden_candidate_async()
        skill_chunks ← forbidden_pattern chunk
                        (compile_success_weight=0.30, canonical=False)
```

---

## ES Index Content After Each Step

```
After STEP 1 (ensure_indices):
  All 6 indices EXIST but EMPTY

After STEP 2 (scan-framework):
  java_api_chunks  → framework priority class methods
  skill_chunks     → compile_traps + assertion_patterns +
                     test_architecture + constants_map

After STEP 3 (skill index <svc>):
  skill_chunks     += cookbook + flows + business_invariants +
                      coverage_ontology + validation_hierarchy
  java_api_chunks  += canonical java-api-index.yaml classes
                      (compile_success_weight=1.0)
  example_testcases += existing pgp_automation @Test methods [optional]
  coverage_graph   += service scenario nodes from flows.md [optional]

After STEP 5 (index-golden-tests):
  example_testcases += approved golden tests (run_id=golden_v1)

After STEP 7 (build-coverage):
  coverage_graph   += 32 business invariant scenarios
                      (service=global, test_exists per coverage status)

During TICKET RUN:
  example_testcases += newly generated tests (per compile-success run)
  repair_patterns   += compile repair patches (when repair loop fires)
  coverage_graph    += updated test_exists=True (when COVERAGE_ENABLED=true)

After skill patch <svc> (manual CLI — not in scaffold loop):
  skill_chunks     += non-canonical cookbook pattern chunks
                      (compile_success_weight=0.30, canonical=False)

During LEARNING LOOP (P1, P6, P7, P8):
  java_api_chunks  += new overlay entries (P1, compile_success_weight=0.40)
  java_api_chunks  -= pruned entries deleted (P6) ← NEW FIX
  java_api_chunks  → weight 0.40→1.0 for auto-promoted entries (P7) ← NEW FIX
  skill_chunks     += forbidden pattern chunks (P8, compile_success_weight=0.30)

⚠️  Human CLI promote (skill review promote --entry) — NO ES update:
  java_api_chunks  → weight stays 0.40 until skill index <svc> run manually
```

---

## Retrieval Feature Flags — Defaults

All flags are `false` by default. ES indexing happens regardless, but ES is only READ during ticket runs when flags are on.

```
QACOPILOT_RETRIEVAL_ENABLED=false            ← master switch (all retrieval off by default)
QACOPILOT_RETRIEVAL_COOKBOOK_ENABLED=false   ← cookbook chunks from ES
QACOPILOT_RETRIEVAL_JAVA_API_ENABLED=false   ← java_api chunks from ES
QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED=false   ← example_testcases from ES
QACOPILOT_RETRIEVAL_PROVIDER_ENABLED=false   ← provider chunks from ES
QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=false   ← coverage_graph read + mark_scenario_covered
QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED=false ← repair_patterns from ES
QACOPILOT_RETRIEVAL_TIMEOUT_MS=2000          ← per-query timeout
QACOPILOT_RETRIEVAL_FALLBACK_ON_TIMEOUT=true ← on timeout, fall back to disk-based path
```

**With ES OFF (default):** System reads from disk — cookbook.md, flows.md, java-api-index.yaml.
**With ES ON:** System reads from ES — same content, but semantically ranked by kNN + weight.

ES is WRITTEN during learning loop (P1, P6, P7, P8) regardless of these flags.
ES is WRITTEN for repair_patterns, examples, coverage_graph only when the matching flag is ON.

---

## ES Weights — What They Mean for Retrieval

```
compile_success_weight=1.0   Canonical (verified, human-approved)
                             skill index / scan-framework / index-golden-tests

compile_success_weight=0.40  Learned overlay (unverified, auto-proposed by P1)
                             → Promoted to 1.0 by P7 (our fix)

compile_success_weight=0.30  Non-canonical learned (forbidden patterns, cookbook patches)
                             P8 forbidden candidates
                             skill patch <svc> → cookbook patch chunks

compile_success_weight=0.0   (not used currently — deleted instead)
```

**Sort order in retrieval:** `compile_success_weight DESC, _score DESC`
→ Canonical chunks always surface above learned/non-canonical.

**`canonical` field:** Used ONLY in `skill_chunks` forbidden pattern sort.
NOT used for `java_api_chunks` retrieval — weight is the only ranking signal.

---

## All CLI Commands — Quick Reference

```bash
# ── Infrastructure ──────────────────────────────────────────────────────────
colima start
docker start qacopilot-elasticsearch

# ── Start orchestrator (also creates all 6 indices) ─────────────────────────
python main.py serve
python main.py workers start

# ── KIL Phase 1: Framework ──────────────────────────────────────────────────
python main.py skill scan-framework              # scan + ES index (if ES up)
python main.py skill scan-framework --no-index   # scan only (disk YAML)
python main.py skill index-framework             # ES index only (YAMLs exist)

# ── KIL Phase 2: Score tests (disk only) ────────────────────────────────────
python main.py skill score-tests
python main.py skill score-tests --top 100

# ── KIL Phase 3: Golden test ES index ───────────────────────────────────────
python main.py skill index-golden-tests

# ── KIL Phase 4: Behavioral extraction (disk only) ──────────────────────────
python main.py knowledge extract-behavioral --all-approved
python main.py knowledge extract-behavioral --rank 5 --force

# ── KIL Phase 7: Coverage ontology + ES index ───────────────────────────────
python main.py knowledge build-coverage   # disk + ES coverage_graph

# ── Phase 2: Microservice source code (NOT skill folder / NOT automation) ───
python main.py skill index-service-code <service> --replace
python main.py skill index-service-code <service> --incremental
python main.py skill index-service-code --all
# Env: QACOPILOT_RETRIEVAL_SERVICE_CODE_ENABLED=true
# Source: configs/services.yaml → local_path (e.g. ~/pgRepos/refund-service)

# ── Service skill index ──────────────────────────────────────────────────────
python main.py skill index <service>             # cookbook + flows + java_api → skill_chunks + java_api_chunks
python main.py skill index <service> --coverage  # + coverage_graph (LLM extracts scenarios from flows.md)
python main.py skill index <service> --examples  # + example_testcases (existing pgp_automation @Test methods)
python main.py skill index --all                 # all known services

# ── Full reindex (drop all indices + rebuild) — use after ES 7→8 upgrade ────
python main.py skill reindex <service>           # drop all qacopilot.* indices → recreate → reindex service
python main.py skill reindex --all --full        # recommended: skill + KIL + service_code
python main.py skill reindex --all --full --wipe-repair-patterns  # + wipe repair_patterns (embedding model change)

# ── Learning loop — cookbook patch (manual, LLM-synthesized) ─────────────────
python main.py skill patch <service>             # LLM synthesizes cookbook additions from failure history
                                                 # → writes learned/review/cookbook_patch_<slug>.md
                                                 # → indexes into skill_chunks (compile_success_weight=0.30)
python main.py skill patch <service> --force     # force even with < 3 signal runs

# ── Learning loop — human review ────────────────────────────────────────────
python main.py skill review <service>            # show pending review items (overlay entries + review files)
python main.py skill review <service> promote --entry "com/paytm/foo/Bar.java"
                                                 # promotes overlay → canonical java-api-index.yaml (disk only)
                                                 # ⚠️  NO ES update — run skill index <svc> after to sync ES
python main.py skill review <service> promote --file forbidden_token_PG-XXX.md
                                                 # shows review file + instructions (manual edit required)
python main.py skill review <service> reject --file <filename>
                                                 # deletes review suggestion file (mark as handled)

# ── P7 auto-promote config ────────────────────────────────────────────────────
python main.py skill configure <service> --auto-promote       # enable P7 auto-promote
python main.py skill configure <service> --no-auto-promote    # disable P7 auto-promote
                                                              # default: disabled

# ── Stats + health (no ES writes) ───────────────────────────────────────────
python main.py skill stats <service>             # failure metrics, overlay entries, forbidden candidates
python main.py skill health <service>            # health status with suggested fix actions

# ── ES verification ──────────────────────────────────────────────────────────
curl http://localhost:9200/_cat/indices/qacopilot*?v&h=index,docs.count
curl "http://localhost:9200/qacopilot.example_testcases/_count?q=run_id:golden_v1"
```

---

## What We Fixed (ES Gaps in Learning Loop)

**Problem:** P6 pruner aur P7 auto_promoter disk update karte the lekin ES stale rehta tha.

### Fix 1 — `skill_patch_proposer.py`

When a new overlay entry is created (P1), `_compute_chunk_ids()` is called:
- Parses the Java file (ES-independent)
- Computes `chunk_id = sha256(service|file_path|method_name)[:20]` per method
- Stores `chunk_ids: [...]` field in the overlay YAML entry

This makes chunk_ids available for P6 and P7 without re-parsing files later.

### Fix 2 — `skill_overlay_pruner.py`

Two additions:

**`_backfill_chunk_ids(entries, service)` — one-time migration:**
- Runs first time pruner fires for each service
- Legacy entries (no `chunk_ids` field) → parse Java file → compute chunk_ids → save
- Subsequent runs: skip entries that already have `chunk_ids`

**`_delete_chunks_from_es(service, chunk_ids)` — called after prune:**
- Uses stored `chunk_ids` from pruned entries
- Calls `es_client.delete_doc(JAVA_API_CHUNKS_INDEX, chunk_id)` per chunk
- ES unavailable → warning log + skip (non-raising)

### Fix 3 — `skill_auto_promoter.py`

**`_update_promoted_in_es(service, promoted_entries)` — called after promotion:**
- Uses stored `chunk_ids` from promoted overlay entries
- Calls `es_client.update_doc(JAVA_API_CHUNKS_INDEX, chunk_id, {"compile_success_weight": 1.0})`
- Only updates `compile_success_weight` — NOT `canonical` field
  (Reason: `canonical` is not used for `java_api_chunks` retrieval sort)
- ES unavailable → warning log with instruction to run `skill index <svc>` + skip

### Fix 4 — `retrieval/es_client.py`

Added `delete_doc(index_short, doc_id) -> bool`:
- Wraps ES `client.delete(index, id)`
- Returns False on any error (non-raising)
- Used by P6 pruner to delete stale chunks

---

## Known Remaining Gap (not fixed)

**`skill review <svc> promote --entry` — human CLI path has no ES update.**

`_review_promote_overlay_entry()` in `skill.py`:
- Writes to `java-api-index.yaml` (canonical, disk) ✅
- Removes from overlay (disk) ✅
- Does NOT call `_update_promoted_in_es()` ❌

Our fix (`_update_promoted_in_es`) is wired only in `skill_auto_promoter._promote_inner()` (P7 automatic path).

**Impact:** After human CLI promote, the chunk stays in ES with `compile_success_weight=0.40` until `skill index <svc>` is run manually.

**Workaround:** After `skill review <svc> promote --entry "..."`, run:
```bash
python main.py skill index <service>
```
This overwrites the non-canonical chunk with canonical weight=1.0.

---

## First-Time Setup — Complete Sequence

```bash
# 1. Start infrastructure
colima start
docker start qacopilot-kafka qacopilot-elasticsearch

# 2. Start orchestrator (creates all 6 indices automatically)
nohup .venv/bin/python main.py serve > /tmp/qacopilot-orchestrator.log 2>&1 &
nohup .venv/bin/python main.py workers start > /tmp/qacopilot-workers.log 2>&1 &
cd frontend && nohup node node_modules/vite/bin/vite.js > /tmp/qacopilot-ui.log 2>&1 &
cd ..

# 3. Framework intelligence
python main.py skill scan-framework

# 4. Service skill index (repeat for each service)
python main.py skill index insta
python main.py skill index merchant-status
# ... etc

# 5. Score tests
python main.py skill score-tests

# 6. Human review at http://localhost:5173/ui/knowledge (approve ≥20)

# 7. Golden test ES index
python main.py skill index-golden-tests

# 8. Behavioral extraction
python main.py knowledge extract-behavioral --all-approved --llm claude

# 9. Coverage ontology + ES index
python main.py knowledge build-coverage

# 10. Run a ticket
python main.py run PG-XXXX --full --llm claude
```

---

*Created: 2026-06-07 | Last updated: 2026-07-01 (v3 — corrected 3 Kafka topic names against*
*configs/kafka.yaml + worker source: "qa.done" → "qa.plan.done" (qa_worker.py:23),*
*"deployment.done" → "deployment.completed"/"deployment.failed" (memory_worker.py:17-20,*
*deployment.done is not a real topic). Everything else in this doc — all CLI flags, function*
*names, weight values (1.0/0.40/0.30), prune/promote thresholds (0.10, occ>=6, conf>=0.90,*
*uses>=5), P1 confidence=0.75, P8 scan limit=30 — re-verified directly against source/`--help`*
*output and found accurate, no changes needed.)*
*Previously updated: 2026-06-07 (v2 — added reindex, skill patch ES effect,*
*skill configure, retrieval flags defaults, human CLI promote gap, repair_patterns conditions)*
*Covers: Phases 1-9 KIL + Learning Loop P0-P8 + ES Gap Fixes + Known Remaining Gap*
*Reference: platform/qacopilot/retrieval/indexer.py, es_client.py, learned_indexer.py,*
*           skill_learning/skill_patch_proposer.py, skill_overlay_pruner.py, skill_auto_promoter.py,*
*           skill_learning/skill_cookbook_patcher.py, commands/skill.py, retrieval/config.py*
