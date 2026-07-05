# ES ↔ Files Sync Guide

**Goal:** Ensure Elasticsearch index has **100% of file content** (cookbook.md, flows.md, etc.)

---

> ## ⚠️ `scripts/sync_es_with_files.py` is currently BROKEN (confirmed 2026-07-01)
>
> Every command in this guide that calls `scripts/sync_es_with_files.py` (Quick Start, Sync
> Single/All Services, Verification, Troubleshooting, Maintenance Schedule, Quick Reference,
> Next Steps) **will fail immediately on startup**, before doing anything:
> ```
> $ .venv/bin/python scripts/sync_es_with_files.py --help
> ImportError: cannot import name 'get_all_services' from 'qacopilot.core.service_skill'
> ```
> `service_skill.py` no longer exports `get_all_services` — it was renamed to
> `list_available_services()` (`platform/qacopilot/core/service_skill.py:274`) at some point
> after this script was written, and `scripts/sync_es_with_files.py:29` was never updated to
> match. The script has not been fixed as part of this doc-accuracy pass — only documenting
> the breakage here, since fixing the script is a code change, not a doc change.
>
> **Use the current, working command instead** (already noted as "Preferred" at the bottom of
> this doc, confirmed working):
> ```bash
> QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index <service> --examples
> QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index --all --examples   # all services
> ```
> The rest of this guide (chunking concepts, troubleshooting reasoning, ES query examples) is
> still useful for understanding *how* indexing works — just don't run the
> `sync_es_with_files.py` commands as written.

---

## Quick Start

### 1. Check Current Status

```bash
cd /Users/mohitkhare/pg_automation/QACopilot

# Verify ES is running
curl -X GET "localhost:9200/_cluster/health?pretty"

# Check what's indexed
python scripts/sync_es_with_files.py --service insta --verify-only
```

---

### 2. Sync Single Service

```bash
# Re-index insta service
python scripts/sync_es_with_files.py --service insta

# Output:
# ✅ Indexing Complete:
#    Cookbook chunks: 45
#    Flow chunks: 28
#    Java API chunks: 12
#    Total: 85 chunks
# ✅ Verification: All critical patterns found
```

---

### 3. Sync All Services

```bash
# Re-index all services (script itself is broken — see warning at top of this doc;
# use `python main.py skill index --all --examples` instead)
python scripts/sync_es_with_files.py --all

# Takes ~2-3 minutes
# Output:
# ✅ SUMMARY:
#    insta: ✅ SYNCED (85 chunks)
#    theia: ✅ SYNCED (112 chunks)
#    upi: ✅ SYNCED (76 chunks)
#    ...
```
**Correction (2026-07-01):** "19 services" is stale — `ls skills/services/*/` (excluding `_template`/`_shared`) currently shows **28 services**.

---

## How Indexing Works

### File → ES Pipeline

```
1. Read File
   skills/services/insta/cookbook.md (27K chars)
   skills/services/insta/flows.md (17K chars)

2. Chunk at Semantic Boundaries
   chunk_builder.py:
   - Splits at ## headers (cookbook sections)
   - Splits at ### headers (flow steps)
   - Each chunk = 200-800 chars (focused)

3. Generate Metadata
   Chunk {
     chunk_id: "hash_of_content" (idempotent!)
     service: "insta"
     chunk_type: "cookbook_pattern"   # corrected 2026-07-01 — flows.md chunks are ALSO
                                       # "cookbook_pattern", not "flow_step". Verified in
                                       # chunk_builder.py:293-299: chunk_flows() just calls
                                       # chunk_cookbook() directly — no "flow_step" type
                                       # exists anywhere in chunk_builder.py.
     section_title: "Flow 11: NB E2E Happy Path"
     content: "actual markdown content"
     java_symbols: ["BankResponseServiceAPI", "ORDERID"]
   }

4. Embed (Optional)
   embedding = sentence_transformer(content)

5. Index to ES
   es_client.index_doc(chunk_id, chunk_doc)
   (Idempotent - same chunk_id overwrites, no duplicates)
```

---

## Why ES Had Only 80% Coverage

### Problem: Query Was Too Narrow

```python
# User query
query = "NB bank BankResponseService S2S"

# ES returned chunks matching THIS query only
# → Got: BankResponseService chunks
# → Missed: ProcessTransactionV1 chunks (not in query)
# → Missed: Timeout handling (not in query)
# → Missed: Refund patterns (not in query)
```

**Files have 100% → ES has 100% → Query retrieved 80%**

---

### Solution 1: Multi-Query Retrieval

```python
# Instead of 1 query
results = retrieve("bank integration")

# Use 4 targeted queries
context = {
    "callback": retrieve("BankResponseService callback ORDERID ESN"),
    "payment": retrieve("ProcessTransactionV1 InitTxn NB payment"),
    "error": retrieve("timeout exception PENDING error handling"),
    "refund": retrieve("SyncRefund partial amount S2S"),
}

# Now coverage = 95%+
```

---

### Solution 2: Re-Index with Better Chunking

Current chunking might split important patterns across chunks. Options:

**A. Smaller chunks (more granular)**
```
- Pros: Better precision, exact pattern matching
- Cons: More chunks, higher storage
```

**B. Larger chunks (more context)**
```
- Pros: Full context in one chunk
- Cons: Lower precision, noisier results
```

**Current setting: 200-800 chars per chunk** (balanced)

---

## Verification Commands

### Check File Content

```bash
# What's in cookbook.md?
grep -c "BankResponseServiceAPI" skills/services/insta/cookbook.md
# Output: 12 (pattern appears 12 times)

grep -c "ProcessTransactionV1" skills/services/insta/flows.md
# Output: 8
```

---

### Check ES Content

```python
import sys; sys.path.insert(0, "platform")   # required — verified the import fails without
                                              # this (ModuleNotFoundError: No module named
                                              # 'qacopilot'), same as every other doc's snippets
from qacopilot.retrieval import retriever

# Search for pattern
chunks = retriever.get_cookbook_chunks(
    query_text="BankResponseServiceAPI",
    service="insta",
    limit=10,
)

# Check if pattern is in results
found = any("BankResponseServiceAPI" in c.get("content", "") for c in chunks)
print(f"Pattern found: {found}")
```

---

### Automated Verification

```bash
# Run verification for all critical patterns
python scripts/sync_es_with_files.py --service insta --verify-only

# Output:
# 🔬 Verifying Content Parity...
#    ✅ 'BankResponseServiceAPI' found in ES
#    ✅ 'ORDERID' found in ES
#    ✅ 'validateStatus' found in ES
#    ❌ 'ProcessTransactionV1' NOT found in ES  ← PROBLEM!
```

---

## Troubleshooting

### Issue 1: Pattern in File but NOT in ES

```bash
# Check if file was indexed
python scripts/sync_es_with_files.py --service insta --force

# If still missing, check chunking
python -c "
import sys; sys.path.insert(0, 'platform')   # required, same import-path issue as above
from qacopilot.retrieval.chunk_builder import chunk_flows
from pathlib import Path

text = Path('skills/services/insta/flows.md').read_text()
chunks = chunk_flows(text, 'insta', 'flows.md')

# Find chunks containing pattern
matches = [c for c in chunks if 'ProcessTransactionV1' in c.content]
print(f'Found in {len(matches)} chunks')
for c in matches:
    print(f'  - {c.section_title}')
"
```

---

### Issue 2: ES Returns Empty Chunks

**Symptom:** `len(chunks) > 0` but `chunk.get('content', '') == ''`

**Cause:** Reading from wrong field (`_source` vs root)

**Fix:**
```python
# Wrong
content = chunk.get('_source', {}).get('content', '')

# Right
content = chunk.get('content', '')
```

---

### Issue 3: ES Is Down

```bash
# Check ES status
curl localhost:9200/_cluster/health

# If down, start it
cd /Users/mohitkhare/pg_automation/QACopilot
docker-compose up -d elasticsearch

# Wait 30s, then verify
curl localhost:9200
```

---

## Advanced: Custom Chunking Strategy

### For Bank Integration (More Complete Chunks)

```python
# Create custom chunker
def chunk_bank_integration_flow(text: str) -> List[Chunk]:
    """
    Special chunking for Flow 11 (NB E2E).
    Keep entire flow in 1 chunk to preserve all context.
    """
    # Find Flow 11 section
    match = re.search(r'## Flow 11:.*?(?=## Flow 12:|$)', text, re.DOTALL)
    if not match:
        return []

    flow11_text = match.group(0)

    # Create single large chunk
    chunk = Chunk(
        chunk_id=_chunk_id("insta", "flow11_complete"),
        service="insta",
        source_file="flows.md",
        chunk_type="flow_complete",
        section_title="Flow 11: NB E2E Happy Path (Complete)",
        content=flow11_text,  # Full 2000+ chars
        tags=["bank_integration", "nb", "e2e", "sop"],
    )

    return [chunk]

# Add to indexer.py
if service == "insta":
    # Standard chunking
    chunks = chunk_flows(text, service, source_file)

    # PLUS special complete chunk for Flow 11
    special_chunks = chunk_bank_integration_flow(text)
    chunks.extend(special_chunks)
```

---

## Maintenance Schedule

### Daily (Automated)
- ✅ Incremental index: New/modified files only
- ✅ Handled by file watcher (if configured)

### Weekly (Manual)
```bash
# Full re-index to catch any drift
python scripts/sync_es_with_files.py --all --force
```

### After Skill File Changes
```bash
# Someone edited flows.md
# Re-index that service
python scripts/sync_es_with_files.py --service insta
```

---

## Metrics to Monitor

| Metric | Target | Command |
|--------|--------|---------|
| **Total chunks** | ~23,100 (live total across all 5 indices, verified 2026-07-01 — was ~16,000 at an earlier index state, grows over time) | `curl "localhost:9200/qacopilot.*/_count"` (note index name prefix — plain `skill_chunks` without `qacopilot.` won't match) |
| **Chunks per service** | 50-150 | Sync script output |
| **Pattern coverage** | 100% | `--verify-only` |
| **Query latency** | <200ms | ES slow log |
| **Index size** | <100MB | `curl localhost:9200/_cat/indices` |

---

## Quick Reference

```bash
# Setup
cd /Users/mohitkhare/pg_automation/QACopilot

# Check status
python scripts/sync_es_with_files.py --service insta --verify-only

# Sync one service
python scripts/sync_es_with_files.py --service insta

# Sync all services
python scripts/sync_es_with_files.py --all

# Force re-index (ignore "already up-to-date" check)
python scripts/sync_es_with_files.py --service insta --force

# Verify ES health
curl localhost:9200/_cluster/health?pretty

# Count indexed chunks (note the qacopilot. prefix — bare "skill_chunks" 404s,
# verified live: curl localhost:9200/skill_chunks/_count -> 404, .../qacopilot.skill_chunks/_count -> 933)
curl localhost:9200/qacopilot.skill_chunks/_count?pretty

# Search for pattern
curl -X GET "localhost:9200/qacopilot.skill_chunks/_search?pretty" -H 'Content-Type: application/json' -d'
{
  "query": {
    "match": {
      "content": "BankResponseServiceAPI"
    }
  },
  "size": 3
}
'
```

---

## Next Steps

1. ✅ **Run sync now:**
   ```bash
   python scripts/sync_es_with_files.py --service insta
   ```

2. ✅ **Verify:**
   ```bash
   python scripts/sync_es_with_files.py --service insta --verify-only
   ```

3. ✅ **If parity OK:**
   - Use multi-query retrieval for test generation
   - ES now has 100% of file content

4. ⚠️  **If parity NOT OK:**
   - Check logs for errors
   - Verify chunking logic
   - May need custom chunker for specific flows

---

---

## Additional ES Sources (Added After 2026-05-30)

This guide covers `cookbook.md` / `flows.md` / `java-api-index.yaml` sync via `skill index`. As of 2026-06-07, additional ES content exists:

| Source | Index | Command |
|---|---|---|
| KIL framework YAMLs (`knowledge/framework/*.yaml`) | `java_api_chunks`, `skill_chunks` | `skill scan-framework` or `skill index-framework` |
| KIL golden tests (`knowledge/golden_tests/candidates_top50.yaml`, approved) | `example_testcases` | `skill index-golden-tests` |
| KIL coverage ontology (`knowledge/coverage/ontology.yaml`, 32 invariants) | `coverage_graph` | `knowledge build-coverage` |
| Learning loop overlay additions (P1 auto-proposed, weight=0.40) | `java_api_chunks` | Automatic during scaffold — no CLI |
| Learning loop forbidden candidates (P8, weight=0.30) | `skill_chunks` | Automatic during scaffold — no CLI |

**Learning loop ES sync (2026-06-07 fix):**
- P6 pruner now deletes stale overlay chunks from ES automatically
- P7 auto-promoter now updates `compile_success_weight` to 1.0 in ES after promoting to canonical
- P1 patch_proposer now stores `chunk_ids` in overlay YAML entries for use by P6/P7

**Preferred sync command** (replaces `scripts/sync_es_with_files.py` for skill files):
```bash
QACOPILOT_RETRIEVAL_ENABLED=true python main.py skill index <svc> --examples
```

**Last Updated:** 2026-05-30 (guide); learning loop ES section added 2026-06-07
**Owner:** QA Platform Team
**Tool:** `scripts/sync_es_with_files.py` (legacy); `python main.py skill index` (current)
