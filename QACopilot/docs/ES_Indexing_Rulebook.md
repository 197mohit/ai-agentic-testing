# QACopilot — Elasticsearch Indexing Rulebook

> Reference for: fresh server setup, new service onboarding, and deciding what to reindex after any file change.

---

## 1. The 6 Indices and What Feeds Them

| Index | Full Name | What goes in | Command to rebuild |
|---|---|---|---|
| `skill_chunks` | `qacopilot.skill_chunks` | `cookbook.md`, `flows.md`, `business_invariants.yaml`, `validation_hierarchy.yaml`, `coverage_ontology.yaml` from each service's `skills/services/<svc>/`; KIL framework: `compile_traps.yaml`, `assertion_patterns.yaml`, `test_architecture.yaml`, `constants_map.yaml`; Learning loop: forbidden pattern candidates (P8), cookbook patch chunks (`skill patch`) | `skill index <svc>` or `--all`; `skill scan-framework`; `skill patch <svc>` |
| `java_api_chunks` | `qacopilot.java_api_chunks` | Java source files listed in each service's `skills/services/<svc>/java-api-index.yaml` (canonical, weight=1.0); KIL framework `api_surface.yaml` (priority classes); Learning loop learned overlay entries (P1, weight=0.40); promoted entries updated to weight=1.0 (P7); pruned entries deleted (P6) | `skill index <svc>` or `--all`; `skill scan-framework`; auto via learning loop P1/P6/P7 |
| `example_testcases` | `qacopilot.example_testcases` | Existing `@Test` method bodies from `pgp_automation/src/test/java/`; KIL Phase 3 approved golden tests (run_id=golden_v1, weight=1.0); newly generated tests per successful scaffold run (when EXAMPLES_ENABLED=true) | `skill index <svc> --examples`; `skill index-golden-tests`; auto during scaffold |
| `coverage_graph` | `qacopilot.coverage_graph` | Service scenario nodes from `flows.md` via LLM; 32 business invariant scenarios from KIL Phase 7 (`build-coverage`); scenario coverage updated after successful scaffold (when COVERAGE_ENABLED=true) | `skill index <svc> --coverage --llm claude`; `knowledge build-coverage`; auto during scaffold |
| `repair_patterns` | `qacopilot.repair_patterns` | Successful compile-repair pairs (broken → fixed code). Auto-populated at runtime during scaffold when `QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED=true`. **Not rebuilt by any manual index command.** | Auto (runtime). Preserved by `skill reindex --all --full`; wiped by plain `reindex --all` or `--full --wipe-repair-patterns`. |
| `service_code_chunks` | `qacopilot.service_code_chunks` | **Microservice** Java method bodies from `configs/services.yaml` → `local_path` (e.g. `~/pgRepos/refund-service`). Tree-sitter parse of `src/main/java/**`. **Not** skill folders or automation repo. | `skill index-service-code <svc> [--replace]`; `skill index-service-code <svc> --incremental`; `skill index-service-code --all`; included in `skill reindex --all --full` |

---

## 1b. KIL Knowledge Layer — ES Operations

These are separate from service skill indexing. Run in order during initial KIL setup.

| KIL Phase | Command | ES Index | What |
|---|---|---|---|
| Phase 1 — Framework | `skill scan-framework` | `java_api_chunks`, `skill_chunks` | api_surface.yaml (priority classes), compile_traps, assertion_patterns, test_architecture, constants_map |
| Phase 1 — Re-index only | `skill index-framework` | `java_api_chunks`, `skill_chunks` | Same as above, skip re-scan |
| Phase 3 — Golden tests | `skill index-golden-tests` | `example_testcases` | Approved golden tests (run_id=golden_v1, weight=1.0) |
| Phase 7 — Coverage | `knowledge build-coverage` | `coverage_graph` | 32 business invariant scenarios (service=global) |
| Phase 2 — Service code | `skill index-service-code <svc>` | `service_code_chunks` | Microservice method bodies from `local_path` repo (`src/main/java/**`) |

**Note:** KIL Phase 2 (score-tests), Phase 4 (extract-behavioral), Phases 4b/5/6 (business/provider YAMLs) — **disk only, no ES operation** (except Phase 2 **service code** above — different from KIL "Phase 2 score-tests").

---

## 1c. Learning Loop — Automatic ES Operations

These happen automatically inside `scaffold_agent.py` after each scaffold run. No CLI needed.

| Step | Fires When | ES Operation | Index |
|---|---|---|---|
| **P1** `skill_patch_proposer` | Compile failure — unresolved symbols | INSERT new method contract chunks (weight=0.40) | `java_api_chunks` |
| **P6** `skill_overlay_pruner` | Every scaffold run | DELETE stale overlay chunks (confidence < 0.10 OR max occurrences, zero uses) | `java_api_chunks` |
| **P7** `skill_auto_promoter` | Every scaffold run, if `auto_promote: true` in skill-config.yaml | UPDATE `compile_success_weight` 0.40→1.0 for promoted entries | `java_api_chunks` |
| **P8** `skill_forbidden_learner` | Every scaffold run | INSERT forbidden_pattern chunks after ≥3 recurring violations | `skill_chunks` |

**Manual learning loop:**
- `skill patch <svc>` — LLM synthesizes cookbook additions → `index_cookbook_patch_async()` → `skill_chunks` (weight=0.30)
- `skill review <svc> promote --entry "path"` — promotes to canonical disk, **no ES update** → run `skill index <svc>` after to sync

**ES Weights in `java_api_chunks`:**

| Weight | Meaning | Source |
|---|---|---|
| `1.0` | Canonical (verified) | `skill index`, `skill scan-framework`, P7 auto-promote (after our fix) |
| `0.40` | Learned overlay (unverified, auto-proposed) | P1 `skill_patch_proposer` |
| `0.30` | Non-canonical learned | P8 forbidden candidates, `skill patch` cookbook chunks |

---

## 2. Files That Affect Scaffold but Are NOT in ES

These files are read from disk at runtime — they do **not** need ES reindexing when changed.

| File | Role | Takes effect |
|---|---|---|
| `skills/_shared/rewrite-rules.yaml` | Deterministic wrong-token → correct-token substitutions applied to LLM output before validation | Immediately on next scaffold run |
| `platform/qacopilot/core/java_generator.py` (`_CANONICAL_IMPORT_LINES`) | Import block injected into every generated Java file | Immediately on next scaffold run |
| `skills/services/<svc>/forbidden-tokens.yaml` | Tokens whose presence in generated code causes a hard reject | Immediately on next scaffold run |
| `skills/services/<svc>/learned/forbidden-tokens-candidates.yaml` | Auto-accumulated forbidden token candidates from failures | Immediately on next scaffold run |
| `skills/services/<svc>/learned/minimal-api-overrides.yaml` | Learned overlay entries (confidence, chunk_ids). chunk_ids stored here (P1 fix — 2026-06-07) are used by P6 pruner (delete from ES) and P7 promoter (update weight in ES) | Disk read immediately; ES sync happens automatically at next scaffold run via P6/P7 |
| `configs/llm-routing.yaml` | Per-phase LLM provider chain (cursor_first, claude_only, cursor_only) | Immediately on next scaffold run |
| `configs/llm.yaml` | Default LLM provider and model per tier | Immediately on next scaffold run |

---

## 3. Fresh Server / Clean Setup — Full Reindex Sequence

Run these in order. Each step depends on the previous.

### Step 1 — Environment
```bash
# Minimum required in .env or shell
QACOPILOT_RETRIEVAL_ENABLED=true
QACOPILOT_ES_HOST=localhost:9200          # or remote host:port
QACOPILOT_ES_INDEX_PREFIX=qacopilot      # change only if you need namespace isolation
QACOPILOT_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code   # 768 dims, code-trained (since 2026-06-24; was all-MiniLM-L6-v2, 384 dims)
HF_HUB_OFFLINE=1                         # required: keeps runtime offline once model is cached
TRANSFORMERS_OFFLINE=1                   # required: same reason — flip both to 0 only for first-time download of a new model

# Optional per-feature flags (all default to false unless master switch is on)
QACOPILOT_RETRIEVAL_JAVA_API_ENABLED=true
QACOPILOT_RETRIEVAL_COOKBOOK_ENABLED=true
QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED=true
QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED=true
QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=true
QACOPILOT_RETRIEVAL_SERVICE_CODE_ENABLED=true   # Phase 2 — microservice method bodies
```

### Step 2 — Verify ES is reachable
```bash
curl http://localhost:9200/_cluster/health
# Expect: "status":"green" or "yellow"
```

### Step 3 — Drop and recreate all indices (only on first setup or schema change)
```bash
cd /path/to/QACopilot
# Recommended — rebuilds skill + KIL + service_code; preserves repair_patterns
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill reindex --all --full

# Minimal (legacy) — skill + examples only; KIL + service_code empty; repair_patterns wiped
# QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill reindex --all

# After embedding model change — also wipe learned repair patterns
# python main.py skill reindex --all --full --wipe-repair-patterns
```
> **Correction (2026-07-01):** the bare `skill reindex` (no `--all`, no service name) shown in earlier versions of this doc **deletes all indices and then exits with an error** — verified by reading `commands/skill.py`: `reindex_cmd()` unconditionally deletes + recreates indices, then calls `_run_index_services(service, all_services, ...)`, which requires either a service argument or `--all`. Always pass `--all` or a specific service name.
>
> **Phase 2 (2026-07-05):** use `reindex --all --full` to also run `index-framework`, `index-golden-tests`, `build-coverage`, and `index-service-code --all`. Plain `reindex --all` leaves `service_code_chunks` empty. `--full` preserves `repair_patterns` unless `--wipe-repair-patterns` is passed.
>
> **Warning:** `reindex` drops all `qacopilot.*` indices and rebuilds mappings. All existing docs are deleted. Only use when setting up fresh or after a schema change in `retrieval/schemas.py` (including an embedding model swap that changes vector dims — dense_vector dims can't be resized in-place).
>
> **Before reindexing an existing install:** `skill_chunks`, `java_api_chunks`, and `example_testcases` regenerate deterministically from disk source files — safe to drop. `coverage_graph`'s `run_ids_covered` (which pipeline run covered which scenario) is **runtime-only data, not recoverable from disk** — back it up first:
> ```bash
> curl -s "http://localhost:9200/qacopilot.coverage_graph/_search" -H "Content-Type: application/json" \
>   -d '{"size":100,"query":{"match_all":{}}}' | python3 -m json.tool \
>   > outputs/es_backups/coverage_graph_backup_$(date +%Y%m%d_%H%M%S).json
> ```

### Step 4 — Index skill files + Java API for all services
```bash
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index --all --no-examples
```
This populates `skill_chunks` (cookbook + flows + domain YAMLs) and `java_api_chunks` for all services. **Count corrected (2026-07-01):** `--all` resolves via `list_available_services()`, which currently returns **28 services** (`ls skills/services/*/`, excluding `_template`/`_shared`) — not the "11" stated in earlier versions of this doc.

### Step 5 — Index example test cases
```bash
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index --all --examples
```
This populates `example_testcases` with existing `@Test` method bodies from `pgp_automation`.

### Step 6 — Index microservice source code (Phase 2, optional)
```bash
# Requires microservice repo on disk (configs/services.yaml → local_path)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index-service-code refund-service --replace
# Incremental after local git changes:
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index-service-code refund-service --incremental
# All repos on disk:
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index-service-code --all
```
> Large repos (e.g. refund-service ~32k methods) take **1–2 hours** for full `--replace` (one Jina embed per method). Included automatically in `reindex --all --full`.

### Step 7 — Index coverage graph (optional, needs LLM)
```bash
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index <service> --coverage --llm claude
# e.g.:
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index UI --coverage --llm claude
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index insta --coverage --llm claude
```
Only needed for services where gap analysis / coverage command is used. `repair_patterns` index is auto-populated — no manual command.

### Step 8 — Verify
```bash
curl http://localhost:9200/_cat/indices?v&h=index,docs.count,store.size
# Healthy state (2026-07-05 — includes Phase 2 service_code_chunks):
#   qacopilot.skill_chunks           ~900+
#   qacopilot.java_api_chunks        ~9000+
#   qacopilot.example_testcases      ~13000+
#   qacopilot.coverage_graph         ~150+
#   qacopilot.repair_patterns        0+  ← runtime-learned
#   qacopilot.service_code_chunks    varies — refund-service full index ~32000 methods
```

---

## 4. New Service Onboarding — What to Create and Index

### 4a. Create skill files
```
skills/services/<new-service>/
├── cookbook.md                  # patterns, assertions, gotchas
├── flows.md                     # payment flows and scenarios
├── java-api-index.yaml          # which Java source files to index
├── forbidden-tokens.yaml        # hallucinated symbols to block
├── business_invariants.yaml     # (optional) business rules
├── validation_hierarchy.yaml    # (optional) assertion hierarchy
└── coverage_ontology.yaml       # (optional) scenario taxonomy
```
Use `skills/services/_template/` as the starting point.

### 4b. Register the service
Add an entry in `configs/services.yaml` pointing to the service's repo path under `/Users/mohitkhare/pgRepos/`.

### 4c. Index the new service
```bash
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index <new-service> --examples
```

> **Automation repo prerequisite:** If the service maps to a non-default automation repo in `configs/automation_repos.yaml` (e.g. `pg2_settlements_automation`, `aoa-automation-qa`), clone that repo under the QACopilot monorepo root first. See `docs/Phase1_Loose_Ends_2026-07-05.md` for clone URLs and the 2026-07-05 incremental index example (+173 java_api, +778 examples for 6 services).

### 4d. Index microservice repo (Phase 2, if `local_path` exists)
```bash
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index-service-code <new-service> --replace
```

### 4e. Verify retrieval works
```bash
python main.py skill retrieval-stats
```

---

## 5. Incremental Reindex — What to Run After Each Change

| What changed | Command |
|---|---|
| `cookbook.md` or `flows.md` for a service | `skill index <svc> --no-examples` |
| `business_invariants.yaml`, `validation_hierarchy.yaml`, `coverage_ontology.yaml` | `skill index <svc> --no-examples` |
| `java-api-index.yaml` or the Java files it points to | `skill index <svc> --no-examples` |
| New `@Test` methods added to `pgp_automation` | `skill index <svc> --examples` |
| Any change across multiple services | `skill index --all --no-examples` |
| `rewrite-rules.yaml` or `java_generator.py` | **No reindex needed** — read from disk at runtime |
| `forbidden-tokens.yaml` | **No reindex needed** — read from disk at runtime |
| `retrieval/schemas.py` (index mapping change) | `skill reindex` + full reindex (Steps 3–6 above) |
| KIL framework source changed (autumn / pgp_automation new utility class) | `skill scan-framework` |
| New golden tests approved in review UI | `skill index-golden-tests` |
| Business invariants / coverage ontology updated | `knowledge build-coverage` (writes disk + ES coverage_graph) |
| Microservice Java changed in `~/pgRepos/<svc>` (git diff) | `skill index-service-code <svc> --incremental` |
| New microservice repo cloned | `skill index-service-code <svc> --replace` |
| Full ES rebuild (recommended) | `skill reindex --all --full` |
| Embedding model changed | `skill reindex --all --full --wipe-repair-patterns` |
| Human manually promoted overlay entry via `skill review <svc> promote --entry` | `skill index <svc>` (ES not updated by promote CLI — manual sync needed) |
| P6 pruned stale overlay entries (automatic) | **No action needed** — P6 now deletes from ES automatically (2026-06-07 fix) |
| P7 auto-promoted overlay to canonical (automatic) | **No action needed** — P7 now updates weight in ES automatically (2026-06-07 fix) |

---

## 6. Embedding Model Notes

- **Default model (since 2026-06-24): `jinaai/jina-embeddings-v2-base-code`** (768 dims, code-trained — better Java identifier matching than general-text models). Previously `all-MiniLM-L6-v2` (384 dims).
- If `sentence-transformers` is not installed, the indexer falls back to sparse TF-IDF vectors — retrieval quality degrades significantly. Install with:
  ```bash
  pip install sentence-transformers "transformers>=4.52,<5" pip-system-certs
  ```
- **`transformers>=4.52,<5` is required for Jina models** — Jina's `trust_remote_code` modeling code imports `find_pruneable_heads_and_indices` from `transformers.pytorch_utils`, which was removed in transformers v5 (`ImportError` otherwise). `embedder.py` passes `trust_remote_code=True` to `SentenceTransformer(...)` — required for Jina, no-op for models like all-MiniLM that don't ship custom code.
- **`pip-system-certs` fixes corporate-proxy (Zscaler) TLS errors on first-time Hugging Face download** — patches Python to use the macOS Keychain / OS trust store instead of `certifi`'s bundled CA list. Without it, `SentenceTransformer(...)` raises `[SSL: CERTIFICATE_VERIFY_FAILED]` even though `curl` to the same host succeeds (curl uses the OS trust store; `certifi` doesn't include the Zscaler intercepting cert).
- Vector dimensions are hardcoded per model in `retrieval/config.py`. If you change the model, you **must** `reindex` (Step 3) to recreate mappings with the new dims, then re-run Steps 4–6.
- Supported models and their dims:

| Model | Dims |
|---|---|
| `jinaai/jina-embeddings-v2-base-code` | 768 |
| `all-MiniLM-L6-v2` | 384 |
| `all-MiniLM-L12-v2` | 384 |
| `paraphrase-multilingual-mpnet-base-v2` | 768 |
| `text-embedding-3-small` | 1536 |
| `text-embedding-ada-002` | 1536 |

---

## 7. Quick Reference — Commands

```bash
cd /path/to/QACopilot

# Check ES health
curl http://localhost:9200/_cluster/health

# Check current index stats
curl "http://localhost:9200/_cat/indices?v&h=index,docs.count,store.size"

# Wipe and recreate all indices (recommended — includes KIL + service_code)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill reindex --all --full

# Phase 2 — microservice source code (~/pgRepos/<svc>, not skill folder)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index-service-code <svc> --replace
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index-service-code <svc> --incremental
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index-service-code --all

# Index one service (skills + java_api, no examples)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index <svc> --no-examples

# Index one service (skills + java_api + examples)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index <svc> --examples

# Index all services (skills + java_api, no examples)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index --all --no-examples

# Index all services (skills + java_api + examples)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index --all --examples

# Index coverage graph for a service (needs LLM)
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index <svc> --coverage --llm claude

# Show retrieval stats from ES
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill retrieval-stats

# List all services with skill directories
python main.py skill list
```
