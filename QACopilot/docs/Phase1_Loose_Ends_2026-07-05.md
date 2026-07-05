# Phase 1 Loose Ends — Completion Log (2026-07-05)

**Scope:** Clone missing automation repos, incrementally index 6 services, run embedding A/B eval on 10 Jira tickets.

**Status:** Complete. Full detail also in `new_doc/Phase1_Loose_Ends_2026-07-05.md` and `new_doc/Semantic_RAG_QACopilot_Integration_Plan.md` (Appendix C).

---

## Embedding A/B eval — how to re-run

**Prerequisites:** Elasticsearch running, Jira credentials in `.env`.

```bash
cd ~/pg_automation/QACopilot
.venv/bin/python scripts/embedding_ab_eval.py
```

Custom tickets:

```bash
cd ~/pg_automation/QACopilot
.venv/bin/python scripts/embedding_ab_eval.py --tickets PG-4737 PG-7202 PG-9728
```

Output: `outputs/embedding_ab_eval/embedding_ab_eval_<timestamp>.{json,md}` (gitignored).

Documented in **RUNBOOK.md Step 8b**.

---

## Summary (2026-07-05)

| Item | Result |
|------|--------|
| Repos cloned | `pg2_settlements_automation`, `aoa-automation-qa` under `~/pg_automation/` |
| Services indexed | `ads`, `aps`, `settlement`, `sts`, `ats`, `avs` (+173 java_api, +778 examples) |
| ES counts | `java_api_chunks` 9421, `example_testcases` 13548 |
| A/B eval | 10 Jira tickets; Jina wins on UPI/refund relevance (e.g. PG-4737) |
