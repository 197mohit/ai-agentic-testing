# Phase 2 Implementation Spec — Service Code Index + Reindex `--full`

**Status:** Implemented 2026-07-05  
**Pilot:** `refund-service`

---

## Delivered

### A. `service_code_chunks` (6th ES index)

- **Chunker:** `platform/qacopilot/retrieval/service_code_chunker.py` (Tree-sitter Java)
- **Index:** `qacopilot.service_code_chunks`
- **CLI:** `python main.py skill index-service-code <service> [--incremental] [--replace] [--all]`
- **Retrieval:** `get_service_code_chunks()` + 6th thread in `assemble_retrieval_context()`
- **Scaffold inject:** ES block merged with disk `load_service_context()` in `impl_prompt_prefix.py`
- **Flag:** `QACOPILOT_RETRIEVAL_SERVICE_CODE_ENABLED=true`

### B. `reindex --all --full`

```bash
python main.py skill reindex --all --full
python main.py skill reindex --all --full --wipe-repair-patterns  # after embedding model change
python main.py skill reindex --all --full --skip-kil
python main.py skill reindex --all --full --skip-service-code
```

Steps after core skill reindex:
1. `index_framework_knowledge()`
2. `index_golden_tests()`
3. `build_coverage()` + `populate_from_ontology()`
4. `index_service_code_all_on_disk()`

### C. Repair patterns preserve

- `--full` → `delete_all_indices(exclude={"repair_patterns"})`
- `--wipe-repair-patterns` → full delete including repair

---

## Operator commands

```bash
cd ~/pg_automation/QACopilot

# Index one microservice repo
.venv/bin/python main.py skill index-service-code refund-service --replace

# Incremental (git diff vs base_branch)
.venv/bin/python main.py skill index-service-code refund-service --incremental

# Complete ES rebuild (recommended)
.venv/bin/python main.py skill reindex --all --full

# Stats
.venv/bin/python main.py skill retrieval-stats
```

---

## Files changed

| File | Change |
|------|--------|
| `retrieval/service_code_chunker.py` | **NEW** |
| `retrieval/schemas.py` | `SERVICE_CODE_CHUNKS_*`, `PRESERVE_ON_FULL_REINDEX` |
| `retrieval/config.py` | `service_code` feature doc |
| `retrieval/indexer.py` | `index_service_code()`, `index_service_code_all_on_disk()` |
| `retrieval/retriever.py` | `get_service_code_chunks()`, 6-thread assemble |
| `retrieval/context_assembler.py` | `service_code_chunks`, formatter |
| `retrieval/es_client.py` | `delete_all_indices(exclude_short_names=)` |
| `core/impl_prompt_prefix.py` | ES + disk merge |
| `commands/skill.py` | `index-service-code`, `reindex --full` flags |
| `workers/retrieval_enrichment_worker.py` | metrics |
| `requirements.txt`, `platform/requirements.txt` | tree-sitter pins |
| `.env` | `QACOPILOT_RETRIEVAL_SERVICE_CODE_ENABLED` |
| `platform/tests/test_service_code_chunker.py` | **NEW** |
| `platform/tests/test_impl_prompt_prefix_service_code.py` | **NEW** |

---

## Known limitations

1. **Full index is slow** — one Jina embed per method; large repos (refund-service) take 15+ minutes.
2. **`fixed_code_snippet`** in repair_patterns remains a placeholder (unchanged).
3. **Incremental** requires git repo + `base_branch` in `services.yaml`.
4. Plain `reindex --all` (no `--full`) still wipes repair_patterns — use `--full` for preserve.

---

## Acceptance (refund-service pilot)

- [x] Tree-sitter parses Java methods
- [x] ES index created; chunks indexing (3764+ during pilot run)
- [x] `get_service_code_chunks()` returns hits
- [x] Unit tests pass
- [ ] Full `index-service-code refund-service --replace` completion (long-running embed job)
