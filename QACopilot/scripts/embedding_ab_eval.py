#!/usr/bin/env python3
"""Phase 1 A/B eval: Jina code embeddings vs all-MiniLM-L6-v2 on Jira tickets.

Compares production hybrid retrieval (768-dim Jina index) against an offline
MiniLM re-ranking of the same BM25 candidate pool. Writes JSON + markdown report
under outputs/embedding_ab_eval/.

Usage:
    cd ~/pg_automation/QACopilot
    .venv/bin/python scripts/embedding_ab_eval.py

    # Custom ticket list:
    .venv/bin/python scripts/embedding_ab_eval.py --tickets PG-4737 PG-7202 ...

Prerequisites: Elasticsearch running (Step 7), Jira credentials in `.env` (Step 4).
Reports written to `outputs/embedding_ab_eval/` (gitignored).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "platform"))

DEFAULT_TICKETS = [
    "PG-4737",   # upi-psp-processor
    "PG-2157",   # theia
    "PG-7202",   # refund-service
    "PG-7235",   # insta
    "PG-9641",   # merchant-status
    "PG-9728",   # settlement (pg2_settlements_automation)
    "PG-9663",   # sts (pg2_settlements_automation)
    "PG-6988",   # promo
    "PG-9623",   # coft-center
    "PG-9470",   # ui
]

MINILM_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
TOP_K = 5
POOL_SIZE = 30


def _cosine(a: List[float], b: List[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return dot / (na * nb)


def _chunk_label(hit: Dict) -> str:
    return str(hit.get("method_name") or hit.get("chunk_id") or hit.get("java_class") or "?")[:80]


def _chunk_text(hit: Dict) -> str:
    parts = [
        str(hit.get("method_name") or ""),
        str(hit.get("java_class") or ""),
        str(hit.get("description") or hit.get("content") or "")[:500],
        str(hit.get("method_signature") or "")[:200],
    ]
    return " ".join(p for p in parts if p).strip()


def _extract_java_tokens(text: str) -> List[str]:
    return list(dict.fromkeys(re.findall(r"\b[A-Z][A-Za-z0-9]{2,}\b", text)))


def _resolve_service(issue, comp_to_skill: Dict[str, str]) -> Optional[str]:
    from qacopilot.core.config import load_services_config

    svc_cfg = load_services_config().get("services") or {}
    for comp in issue.components or []:
        skill = comp_to_skill.get(comp.lower().strip())
        if skill and skill in svc_cfg:
            return skill
    if issue.components:
        guess = issue.components[0].lower().replace(" ", "-")
        if guess in svc_cfg:
            return guess
    return None


def _build_query(issue) -> str:
    parts = [issue.summary or "", (issue.description or "")[:300]]
    return " ".join(p for p in parts if p).strip()


def _fetch_service_pool(service: str, limit: int) -> List[Dict]:
    """Service-scoped pool for offline MiniLM reranking when BM25 returns nothing."""
    from qacopilot.retrieval import es_client
    from qacopilot.retrieval.schemas import JAVA_API_CHUNKS_INDEX

    scope = list(dict.fromkeys([service, service.upper(), "common", "framework"]))
    body = {
        "size": limit,
        "query": {"bool": {"filter": [{"terms": {"service": scope}}]}},
        "sort": [{"compile_success_weight": "desc"}, "_score"],
    }
    return es_client.search(JAVA_API_CHUNKS_INDEX, body) or []


def _bm25_candidates(service: str, query_text: str, limit: int) -> List[Dict]:
    from qacopilot.retrieval import es_client
    from qacopilot.retrieval.schemas import JAVA_API_CHUNKS_INDEX

    scope = list(dict.fromkeys([service, service.upper(), "common", "framework"]))
    keywords = " ".join(query_text.split()[:12])
    body = {
        "size": limit,
        "query": {
            "bool": {
                "filter": [{"terms": {"service": scope}}],
                "should": [
                    {
                        "multi_match": {
                            "query": keywords,
                            "fields": [
                                "method_name^3",
                                "java_class^2",
                                "description",
                                "method_signature",
                            ],
                            "type": "best_fields",
                        }
                    }
                ],
                "minimum_should_match": 1,
            }
        },
    }
    hits = es_client.search(JAVA_API_CHUNKS_INDEX, body) or []
    return hits if hits else _fetch_service_pool(service, limit)


def _rank_with_model(model, query_text: str, hits: List[Dict], top_k: int) -> List[Dict]:
    if not hits:
        return []
    texts = [_chunk_text(h) for h in hits]
    q_vec = model.encode(query_text, normalize_embeddings=True, show_progress_bar=False).tolist()
    doc_vecs = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    scored = sorted(
        ((float(_cosine(q_vec, v.tolist())), h) for v, h in zip(doc_vecs, hits)),
        key=lambda x: x[0],
        reverse=True,
    )
    return [h for _, h in scored[:top_k]]


def _eval_ticket(
    ticket: str,
    comp_to_skill: Dict[str, str],
    minilm_model,
) -> Dict[str, Any]:
    from qacopilot.agents.jira_agent import JiraAgent
    from qacopilot.retrieval import retriever

    issue = JiraAgent().fetch(ticket)
    service = _resolve_service(issue, comp_to_skill)
    query_text = _build_query(issue)
    if not service or not query_text:
        return {
            "ticket": ticket,
            "error": f"missing service ({service}) or query",
            "summary": issue.summary,
            "components": issue.components,
        }

    jina_hits = retriever.get_java_api_chunks([], service, query_text=query_text, limit=TOP_K)
    pool = _bm25_candidates(service, query_text, POOL_SIZE)
    minilm_hits = _rank_with_model(minilm_model, query_text, pool, TOP_K)

    jina_labels = [_chunk_label(h) for h in jina_hits]
    minilm_labels = [_chunk_label(h) for h in minilm_hits]
    jina_ids = [h.get("chunk_id") for h in jina_hits]
    minilm_ids = [h.get("chunk_id") for h in minilm_hits]
    overlap = len(set(jina_ids) & set(minilm_ids))

    query_tokens = _extract_java_tokens(query_text)
    jina_symbol_hits = sum(
        1 for h in jina_hits if any(t in _chunk_text(h) for t in query_tokens)
    )
    minilm_symbol_hits = sum(
        1 for h in minilm_hits if any(t in _chunk_text(h) for t in query_tokens)
    )

    return {
        "ticket": ticket,
        "service": service,
        "summary": issue.summary,
        "query_preview": query_text[:200],
        "query_java_tokens": query_tokens[:10],
        "jina_top5": jina_labels,
        "minilm_top5": minilm_labels,
        "top5_overlap": overlap,
        "jina_only": [l for l, i in zip(jina_labels, jina_ids) if i not in minilm_ids],
        "minilm_only": [l for l, i in zip(minilm_labels, minilm_ids) if i not in jina_ids],
        "jina_java_token_hits_in_top5": jina_symbol_hits,
        "minilm_java_token_hits_in_top5": minilm_symbol_hits,
        "bm25_pool_size": len(pool),
    }


def _write_report(results: List[Dict], out_dir: Path) -> Tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"embedding_ab_eval_{ts}.json"
    md_path = out_dir / f"embedding_ab_eval_{ts}.md"

    ok = [r for r in results if "error" not in r]
    summary = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "tickets_evaluated": len(results),
        "tickets_ok": len(ok),
        "avg_top5_overlap": round(sum(r["top5_overlap"] for r in ok) / len(ok), 2) if ok else 0,
        "avg_jina_java_token_hits": round(
            sum(r["jina_java_token_hits_in_top5"] for r in ok) / len(ok), 2
        ) if ok else 0,
        "avg_minilm_java_token_hits": round(
            sum(r["minilm_java_token_hits_in_top5"] for r in ok) / len(ok), 2
        ) if ok else 0,
        "jina_wins_java_token_count": sum(
            1 for r in ok if r["jina_java_token_hits_in_top5"] > r["minilm_java_token_hits_in_top5"]
        ),
        "minilm_wins_java_token_count": sum(
            1 for r in ok if r["minilm_java_token_hits_in_top5"] > r["jina_java_token_hits_in_top5"]
        ),
        "tie_java_token_count": sum(
            1 for r in ok if r["jina_java_token_hits_in_top5"] == r["minilm_java_token_hits_in_top5"]
        ),
    }

    payload = {"summary": summary, "results": results}
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        "# Phase 1 Embedding A/B Eval — Jina vs MiniLM",
        "",
        f"**Run:** {summary['run_at']}",
        f"**Tickets:** {summary['tickets_evaluated']} ({summary['tickets_ok']} OK)",
        "",
        "## Aggregate metrics",
        "",
        f"| Metric | Value |",
        f"|--------|-------|",
        f"| Avg top-5 overlap | {summary['avg_top5_overlap']} / {TOP_K} |",
        f"| Avg Java-token hits in top-5 (Jina) | {summary['avg_jina_java_token_hits']} |",
        f"| Avg Java-token hits in top-5 (MiniLM) | {summary['avg_minilm_java_token_hits']} |",
        f"| Jina better on Java-token hits | {summary['jina_wins_java_token_count']} tickets |",
        f"| MiniLM better on Java-token hits | {summary['minilm_wins_java_token_count']} tickets |",
        f"| Tie on Java-token hits | {summary['tie_java_token_count']} tickets |",
        "",
        "## Per-ticket results",
        "",
    ]
    for r in results:
        if "error" in r:
            lines += [f"### {r['ticket']} — ERROR", "", f"- {r['error']}", ""]
            continue
        lines += [
            f"### {r['ticket']} — `{r['service']}`",
            "",
            f"**Summary:** {r['summary']}",
            "",
            f"**Query:** {r['query_preview']}…",
            "",
            f"| Model | Top-5 java_api hits |",
            f"|-------|---------------------|",
            f"| Jina (production ES) | {', '.join(r['jina_top5']) or '(none)'} |",
            f"| MiniLM (BM25 pool rerank) | {', '.join(r['minilm_top5']) or '(none)'} |",
            "",
            f"- Top-5 overlap: **{r['top5_overlap']}/{TOP_K}**",
            f"- Jina-only: {r['jina_only'] or '(none)'}",
            f"- MiniLM-only: {r['minilm_only'] or '(none)'}",
            f"- Java-token hits: Jina {r['jina_java_token_hits_in_top5']} vs MiniLM {r['minilm_java_token_hits_in_top5']}",
            "",
        ]

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 1 embedding A/B eval")
    parser.add_argument("--tickets", nargs="*", default=DEFAULT_TICKETS)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_ROOT / "outputs" / "embedding_ab_eval",
    )
    args = parser.parse_args()

    from qacopilot.core.config import load_services_config
    from qacopilot.retrieval import embedder as emb

    comp_to_skill: Dict[str, str] = {}
    for skill, cfg in (load_services_config().get("services") or {}).items():
        jc = (cfg.get("jira_component") or "").strip().lower()
        if jc:
            comp_to_skill[jc] = skill

    # Warm Jina singleton (production model)
    _ = emb.embed("warmup query for Jina model load")

    from sentence_transformers import SentenceTransformer

    print(f"Loading MiniLM baseline: {MINILM_MODEL}")
    minilm = SentenceTransformer(MINILM_MODEL)

    results: List[Dict[str, Any]] = []
    for i, ticket in enumerate(args.tickets, 1):
        print(f"[{i}/{len(args.tickets)}] Evaluating {ticket}...")
        try:
            results.append(_eval_ticket(ticket, comp_to_skill, minilm))
        except Exception as exc:
            results.append({"ticket": ticket, "error": str(exc)})

    json_path, md_path = _write_report(results, args.out_dir)
    print(f"\nWrote {json_path}")
    print(f"Wrote {md_path}")

    ok = [r for r in results if "error" not in r]
    if ok:
        avg_overlap = sum(r["top5_overlap"] for r in ok) / len(ok)
        jina_wins = sum(
            1 for r in ok if r["jina_java_token_hits_in_top5"] > r["minilm_java_token_hits_in_top5"]
        )
        print(f"Summary: {len(ok)} tickets, avg overlap {avg_overlap:.1f}/{TOP_K}, Jina wins Java-token metric on {jina_wins}/{len(ok)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
