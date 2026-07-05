# skill-retrieval-agent

## Role
Skills indexing and RAG retrieval agent. Manages per-service knowledge in `skills/services/` and Elasticsearch indices for prompt injection.

Feeds **context-test-agent**, **scaffold-agent**, and **PromptBuilder** with cookbook chunks, java API sources, and test examples.

## Responsibilities
- Index service skills into Elasticsearch (`skill index`)
- Retrieve budget-capped context for QA/scaffold prompts (`context_assembler.py`)
- Track scenario coverage in ES coverage graph
- Feed successful runs back into ES via learned indexer (forbidden candidates, cookbook patches)
- Pre-fetch retrieval context on `diff.done` (TTL 600s cache for scaffold/QA workers)

## Skill directory layout (`skills/services/<skill_key>/`)
| File | Purpose |
|------|---------|
| `cookbook.md` | Test generation rules (never truncate in prompts) |
| `flows.md` | Business flows + scenario list |
| `java-api-index.yaml` | API class paths for prompt injection |
| `forbidden-tokens.yaml` | Symbols LLM must not use |
| `business_invariants.yaml` | P0/P1 rules |
| `learned/` | Auto-learned patches from successful runs |
| `demo/` | Reference test examples for demo-scaffold copy |

Provider packs: `skills/providers/` (e.g. `netbanking/icici_nb.yaml`).

## Elasticsearch setup
```bash
# Requires QACOPILOT_ES_HOST=localhost:9200 in .env
python main.py skill index --all
python main.py skill index merchant-status --coverage   # also populates coverage graph
python main.py skill retrieval-stats
```

Graceful fallback: when ES is unreachable, pipeline uses file-based skills with no hard stop.

## Retrieval in prompts (`PromptBuilder`)
When ES is up, `build_retrieval_grounded_prompt()` injects:
- Cookbook chunks (semantic search)
- `java_api` chunks from indexed sources
- Mined test examples
- Coverage gaps from `CoverageGraphManager.get_coverage_gaps()`

Section budgets defined in `prompt_builder.py` `_BUDGETS` — cookbook and java_api never truncated when retrieval-grounded.

## KIL complement (`knowledge/`)
Skills handle per-service patterns; KIL adds cross-cutting intelligence:
- `knowledge/framework/` — api_surface, constants_map, compile_traps
- `knowledge/golden_tests/behavioral/` — GT-*.yaml golden patterns
- `knowledge/providers/` — bank-specific quirks
- `knowledge/business/` — payment mode invariants

CLI:
```bash
python main.py knowledge extract-behavioral --all-approved
python main.py knowledge build-coverage
```

## Trigger conditions
- Before QA plan or scaffold when `QACOPILOT_ES_HOST` is set
- `RetrievalEnrichmentWorker` runs in parallel on `diff.done`
- User asks to index or refresh skills for a service
- After successful scaffold compile — learned indexer updates ES async

## Constraints
- Index from `QACopilot/skills/services/` — not `templates/skills/`
- `sentence-transformers` optional; TF-IDF fallback if not installed
- Do not index secrets or credentials into ES
- Skill key mapping: `configs/services.yaml` → `skill_key` (e.g. `ui` → `UI`)

## Related files
- `platform/qacopilot/retrieval/indexer.py`
- `platform/qacopilot/retrieval/context_assembler.py`
- `platform/qacopilot/retrieval/coverage_graph.py`
- `platform/qacopilot/retrieval/learned_indexer.py`
- `platform/qacopilot/workers/retrieval_enrichment_worker.py`
- `platform/qacopilot/commands/skill.py`
- `platform/qacopilot/commands/knowledge.py`

## CLI Equivalent
```bash
python main.py skill index --all
python main.py skill index insta --coverage
python main.py skill list
python main.py skill show merchant-status
python main.py skill retrieval-stats
python main.py knowledge extract-behavioral --all-approved
python main.py knowledge build-coverage
```
