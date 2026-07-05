"""RetrievalEnrichmentWorker — pre-fetches retrieval context in parallel with QAWorker.

Consumes qacopilot.diff.done with a SEPARATE consumer group (retrieval_enrichment)
so it runs concurrently with QAWorker without interfering with QA pipeline offsets.

Strategy:
  1. Extract service + diff summary from the diff.done payload.
  2. Call RetrievalContextAssembler.assemble() with a 2 s timeout (more budget
     than the inline 500 ms call — pre-fetching is not on the hot path).
  3. Store the assembled context in prefetch_cache so QAWorker / ScaffoldWorker
     get a zero-latency cache hit when they call assemble() for the same query.
  4. Emit retrieval metrics to qacopilot.retrieval.metrics (observability only —
     no downstream consumer required; topic exists from Phase 1).

The worker is optional: if it is not running, all calls fall back to inline
retrieval as before.  It is safe to add / remove from the worker pool at any time.
"""
from __future__ import annotations

import logging

from ..core.kafka_config import get_topic
from ..events.schema import QACopilotEvent
from .base_worker import BaseWorker

logger = logging.getLogger(__name__)

_PREFETCH_TIMEOUT_MS = 2000   # more generous than the inline 500 ms hot-path


class RetrievalEnrichmentWorker(BaseWorker):
    topic_in = get_topic("diff_done")
    topic_out = get_topic("retrieval_metrics")
    stage_name = "retrieval_enrichment"
    group_key = "retrieval_enrichment"

    def process(self, event: QACopilotEvent) -> dict:
        diff_payload = event.payload
        service = event.service or diff_payload.get("service", "")
        diff_summary = diff_payload.get("summary", "")
        # Prefer the full diff text for richer query signal; fall back to summary.
        diff_text = diff_payload.get("diff_text", diff_summary) or diff_summary

        query_text = (diff_text or "")[:600] or service

        base_result: dict = {
            "service":          service,
            "run_id":           event.run_id,
            "jira_id":          event.jira_id,
            "cached":           False,
            "cookbook_chunks":  0,
            "java_api_chunks":  0,
            "example_chunks":   0,
            "retrieval_ms":     0.0,
            "fallback_used":    True,
            "reason":           "ok",
        }

        if not service or not query_text:
            base_result["reason"] = "no_query"
            return base_result

        try:
            from ..retrieval.config import RetrievalConfig
        except Exception:
            base_result["reason"] = "retrieval_not_installed"
            return base_result

        if not RetrievalConfig.is_enabled():
            base_result["reason"] = "retrieval_disabled"
            return base_result

        try:
            from ..retrieval.context_assembler import RetrievalContextAssembler
            from ..retrieval.prefetch_cache import put as cache_put

            assembler = RetrievalContextAssembler(service=service, timeout_ms=_PREFETCH_TIMEOUT_MS)
            ctx = assembler.assemble(query_text)

            if not ctx.fallback_used and not ctx.is_empty():
                cache_put(service, query_text, ctx)
                logger.info(
                    "[%s] retrieval_enrichment: cached service=%s chunks=%d (cook=%d api=%d ex=%d svc=%d) %.0fms",
                    event.run_id[:8], service, ctx.total_chunks(),
                    len(ctx.cookbook_chunks), len(ctx.java_api_chunks),
                    len(ctx.example_chunks), len(ctx.service_code_chunks), ctx.retrieval_ms,
                )
            else:
                logger.debug(
                    "[%s] retrieval_enrichment: fallback service=%s fallback_used=%s empty=%s",
                    event.run_id[:8], service, ctx.fallback_used, ctx.is_empty(),
                )

            base_result.update({
                "cached":          not ctx.fallback_used and not ctx.is_empty(),
                "cookbook_chunks": len(ctx.cookbook_chunks),
                "java_api_chunks": len(ctx.java_api_chunks),
                "example_chunks":  len(ctx.example_chunks),
                "service_code_chunks": len(ctx.service_code_chunks),
                "retrieval_ms":    round(ctx.retrieval_ms, 1),
                "fallback_used":   ctx.fallback_used,
            })

        except Exception as exc:
            logger.debug("[%s] retrieval_enrichment: error %s", event.run_id[:8], exc)
            base_result["reason"] = f"error:{exc}"

        return base_result


if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO)
    RetrievalEnrichmentWorker().run()
