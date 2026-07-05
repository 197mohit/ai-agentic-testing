"""Phase 3: Coverage Graph — population, gap detection, and duplicate detection.

The coverage graph is an Elasticsearch-backed knowledge graph of testable scenarios
extracted from flows.md.  Each node represents one testable scenario:
  - A business flow + specific scenario name
  - Whether a test currently exists for it (test_exists field)
  - Which test method covers it (if any)
  - Business importance ranking (critical → high → medium → low)

Lifecycle:
  1. populate_from_flows(service) — LLM extracts scenarios from flows.md, indexes as uncovered
  2. get_coverage_gaps(service) — returns uncovered nodes for injection into QA plan prompt
  3. mark_scenario_covered(...) — post-scaffold compile success, updates a node to test_exists=True
  4. detect_duplicates(query) — before generation, flags tests that may already be covered

Triggered by:
  populate: `python main.py skill index <service> --coverage`
  gaps:     inline during context_test_agent execution (guarded by QACOPILOT_RETRIEVAL_COVERAGE_ENABLED)
  covered:  inline in scaffold_agent after compile gate passes
  dupes:    inline in context_test_agent before LLM call
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .config import RetrievalConfig
from . import es_client, embedder as emb
from .schemas import COVERAGE_GRAPH_INDEX

logger = logging.getLogger(__name__)

_IMPORTANCE_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _node_id(service: str, flow_name: str, scenario_name: str) -> str:
    key = f"{service}|{flow_name}|{scenario_name}"
    return hashlib.md5(key.encode()).hexdigest()


@dataclass
class CoverageNode:
    """One testable scenario in the coverage graph."""

    node_id: str
    service: str
    provider: str
    flow_name: str
    scenario_name: str
    scenario_type: str            # happy_path | edge_case | error_handling | regression
    test_exists: bool = False
    test_method: str = ""
    test_class: str = ""
    run_ids_covered: List[str] = field(default_factory=list)
    last_generated: str = ""
    compile_success: bool = False
    embedding: Optional[List[float]] = None
    coverage_tags: List[str] = field(default_factory=list)
    parent_flow: str = ""
    business_importance: str = "medium"   # critical | high | medium | low
    indexed_at: str = ""

    def to_doc(self) -> Dict[str, Any]:
        doc = {
            "node_id":             self.node_id,
            "service":             self.service,
            "provider":            self.provider,
            "flow_name":           self.flow_name,
            "scenario_name":       self.scenario_name,
            "scenario_type":       self.scenario_type,
            "test_exists":         self.test_exists,
            "test_method":         self.test_method,
            "test_class":          self.test_class,
            "run_ids_covered":     self.run_ids_covered,
            "compile_success":     self.compile_success,
            "embedding":           self.embedding,
            "coverage_tags":       self.coverage_tags,
            "parent_flow":         self.parent_flow,
            "business_importance": self.business_importance,
            "indexed_at":          self.indexed_at or _now(),
        }
        # "last_generated" is an ES `date` field — an empty string is rejected
        # with document_parsing_exception. Omit entirely until a real run sets it.
        if self.last_generated:
            doc["last_generated"] = self.last_generated
        return doc


# ── LLM-driven ontology extractor ────────────────────────────────────────────

class CoverageOntologyExtractor:
    """
    Parses flows.md → structured CoverageNode list via a single LLM call.

    Called by CoverageGraphManager.populate_from_flows() — never inline during
    generation.  Runs in the background when `skill index --coverage` is invoked.
    """

    _PROMPT = """\
You are a QA engineer analyzing the business flows for the {service} service.

FLOWS DOCUMENT:
{flows_text}

Extract ALL testable scenarios from the flows above.
Output a JSON array.  Each element must have EXACTLY these fields:
  "flow_name"           — parent flow or section name (string)
  "scenario_name"       — specific testable scenario, 5–15 words (string)
  "scenario_type"       — one of: happy_path | edge_case | error_handling | regression
  "business_importance" — one of: critical | high | medium | low
  "coverage_tags"       — list of 2–5 lowercase keyword strings
  "provider"            — provider name if provider-specific, else ""

Output ONLY valid JSON array.  No prose, no markdown fences, no explanation.
"""

    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    def extract_scenarios(self, service: str, flows_text: str) -> List[CoverageNode]:
        """Return structured CoverageNodes extracted from flows_text.

        Returns [] on any failure (LLM error, JSON parse, missing llm, etc.)
        """
        if not flows_text or not flows_text.strip():
            return []

        try:
            from ..llm.phases import MEMORY_UPDATE
            from ..llm.router import get_provider_for_phase

            llm = get_provider_for_phase(MEMORY_UPDATE, llm_override=self.llm_override)
        except Exception as exc:
            logger.debug("[coverage] LLM init failed: %s", exc)
            return []

        prompt = self._PROMPT.format(service=service, flows_text=flows_text[:6000])

        try:
            resp = llm.complete(prompt)
            text = resp.text.strip()
        except Exception as exc:
            logger.warning("[coverage] LLM extraction failed for %s: %s", service, exc)
            return []

        # Strip markdown fences LLMs sometimes wrap output in
        if text.startswith("```"):
            parts = text.split("```")
            text = parts[1] if len(parts) >= 3 else parts[-1]
            if text.startswith("json"):
                text = text[4:].strip()
            text = text.strip()

        try:
            raw = json.loads(text)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("[coverage] JSON parse failed for %s: %s | snippet=%.200s", service, exc, text)
            return []

        if not isinstance(raw, list):
            logger.warning("[coverage] expected JSON array, got %s for %s", type(raw).__name__, service)
            return []

        nodes: List[CoverageNode] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            flow_name = str(item.get("flow_name", "") or "").strip()
            scenario_name = str(item.get("scenario_name", "") or "").strip()
            if not flow_name or not scenario_name:
                continue
            nid = _node_id(service, flow_name, scenario_name)
            nodes.append(CoverageNode(
                node_id=nid,
                service=service,
                provider=str(item.get("provider", "") or ""),
                flow_name=flow_name,
                scenario_name=scenario_name,
                scenario_type=str(item.get("scenario_type", "happy_path") or "happy_path"),
                business_importance=str(item.get("business_importance", "medium") or "medium"),
                coverage_tags=[str(t) for t in (item.get("coverage_tags") or []) if t],
                parent_flow=flow_name,
                indexed_at=_now(),
            ))

        logger.info("[coverage] extracted %d scenario nodes from %s flows", len(nodes), service)
        return nodes


# ── ES-backed graph manager ───────────────────────────────────────────────────

class CoverageGraphManager:
    """
    ES-backed coverage graph — manages scenario nodes and coverage status.

    Population:     populate_from_flows(service)       — run offline via `skill index --coverage`
    Gap detection:  get_coverage_gaps(service)         — inline in context_test_agent prompt
    Mark covered:   mark_scenario_covered(...)         — post-scaffold compile success
    Duplicate:      detect_duplicates(query, service)  — pre-generation overlap check
    """

    def populate_from_flows(
        self,
        service: str,
        flows_text: str,
        llm_override: Optional[str] = None,
    ) -> int:
        """Extract scenarios from flows_text via LLM and index to coverage_graph.

        Idempotent: existing nodes (by content-hash ID) are not overwritten so
        test_exists=True marks from previous scaffold runs are preserved.
        Returns count of newly indexed nodes.
        """
        if not es_client.is_available():
            logger.warning("[coverage] ES unavailable — skipping coverage population for %s", service)
            return 0

        extractor = CoverageOntologyExtractor(llm_override=llm_override)
        nodes = extractor.extract_scenarios(service, flows_text)
        if not nodes:
            return 0

        indexed = 0
        for node in nodes:
            # Skip if already in graph — preserve any test_exists=True marks
            if es_client.doc_exists(COVERAGE_GRAPH_INDEX, node.node_id):
                continue
            node.embedding = emb.embed(
                f"{node.flow_name} {node.scenario_name} {' '.join(node.coverage_tags)}"
            )
            if es_client.index_doc(COVERAGE_GRAPH_INDEX, node.node_id, node.to_doc()):
                indexed += 1

        logger.info(
            "[coverage] %s: indexed %d new nodes (%d total extracted, %d already present)",
            service, indexed, len(nodes), len(nodes) - indexed,
        )
        return indexed

    def get_coverage_gaps(
        self,
        service: str,
        provider: str = "",
        limit: int = 10,
        timeout_ms: Optional[int] = None,
    ) -> List[CoverageNode]:
        """Return uncovered scenarios (test_exists=False) ranked by business importance.

        Injects into the QA plan prompt when QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=true.
        Returns [] when ES unavailable or coverage feature disabled.
        """
        if not es_client.is_available():
            return []
        if not RetrievalConfig.is_enabled_for("coverage"):
            return []

        scope = list(dict.fromkeys(
            ([service, service.upper()] if service else []) + ["common"]
        ))
        filters: List[Dict] = [
            {"term": {"test_exists": False}},
            {"terms": {"service": scope}},
        ]
        if provider:
            filters.append({"bool": {"should": [
                {"term": {"provider": provider}},
                {"term": {"provider": ""}},
            ]}})

        ms = timeout_ms or RetrievalConfig.timeout_ms()

        try:
            from concurrent.futures import ThreadPoolExecutor, TimeoutError as FTimeout

            def _q():
                return es_client.search(
                    COVERAGE_GRAPH_INDEX,
                    {"size": limit * 2, "query": {"bool": {"filter": filters}}},
                    timeout_ms=ms,
                )

            with ThreadPoolExecutor(max_workers=1) as ex:
                fut = ex.submit(_q)
                try:
                    hits = fut.result(timeout=ms / 1000)
                except (FTimeout, Exception) as exc:
                    logger.debug("[coverage] gap query failed: %s", exc)
                    return []
        except Exception as exc:
            logger.debug("[coverage] gap query error: %s", exc)
            return []

        nodes = [_hit_to_node(h) for h in (hits or []) if h]
        nodes.sort(key=lambda n: _IMPORTANCE_ORDER.get(n.business_importance, 2))
        return nodes[:limit]

    def mark_scenario_covered(
        self,
        service: str,
        scenario_query: str,
        test_method: str,
        test_class: str,
        run_id: str = "",
        compile_success: bool = True,
        similarity_threshold: float = 0.82,
        timeout_ms: Optional[int] = None,
    ) -> bool:
        """Find the closest coverage node and update it to test_exists=True.

        Uses kNN on coverage_graph to find the best semantic match.
        When similarity < threshold, auto-discovers a new node for this test.
        Returns True on success (update or creation).
        """
        if not es_client.is_available():
            return False

        q_vec = emb.embed(scenario_query)
        ms = timeout_ms or RetrievalConfig.timeout_ms()

        hits = es_client.search(
            COVERAGE_GRAPH_INDEX,
            {
                "size": 1,
                "knn": {
                    "field":         "embedding",
                    "query_vector":  q_vec,
                    "num_candidates": 20,
                    "filter":        [{"terms": {"service": list(dict.fromkeys([service, service.upper(), "common"]))}}],
                },
            },
            timeout_ms=ms,
        )

        now = _now()
        if hits:
            hit = hits[0]
            score = hit.get("_score") or 0
            nid = hit.get("node_id", "")
            if score >= similarity_threshold and nid:
                existing_runs = list(hit.get("run_ids_covered") or [])
                if run_id and run_id not in existing_runs:
                    existing_runs.append(run_id)
                es_client.update_doc(COVERAGE_GRAPH_INDEX, nid, {
                    "test_exists":     True,
                    "test_method":     test_method,
                    "test_class":      test_class,
                    "run_ids_covered": existing_runs,
                    "last_generated":  now,
                    "compile_success": compile_success,
                })
                logger.debug(
                    "[coverage] marked covered: %s.%s → node=%s (score=%.3f)",
                    test_class, test_method, nid[:8], score,
                )
                return True

        # No close match → auto-discover a new node for this test
        nid = _node_id(service, "auto-discovered", scenario_query[:60])
        new_node = CoverageNode(
            node_id=nid,
            service=service,
            provider="",
            flow_name="auto-discovered",
            scenario_name=scenario_query[:100],
            scenario_type="happy_path",
            test_exists=True,
            test_method=test_method,
            test_class=test_class,
            run_ids_covered=[run_id] if run_id else [],
            last_generated=now,
            compile_success=compile_success,
            business_importance="medium",
            embedding=q_vec,
            indexed_at=now,
        )
        es_client.index_doc(COVERAGE_GRAPH_INDEX, nid, new_node.to_doc())
        logger.debug("[coverage] auto-discovered node for %s.%s", test_class, test_method)
        return True

    def populate_from_ontology(self, knowledge_dir=None) -> int:
        """Index knowledge/coverage/ontology.yaml into ES coverage_graph.

        Each business invariant becomes a CoverageNode.
        covered  → test_exists=True
        partial  → test_exists=False  (gap_note recorded in scenario_name)
        missing  → test_exists=False

        Does NOT touch populate_from_flows() — different scope (per-service vs global).
        Returns count of newly indexed nodes.
        """
        if not es_client.is_available():
            logger.warning("[coverage] ES unavailable — skipping ontology index")
            return 0

        import yaml as _yaml
        from ..core.config import get_platform_root

        k_dir = knowledge_dir or (get_platform_root() / "knowledge")
        ontology_path = k_dir / "coverage" / "ontology.yaml"
        if not ontology_path.exists():
            logger.warning("[coverage] ontology.yaml not found at %s — run build-coverage first", ontology_path)
            return 0

        data = _yaml.safe_load(ontology_path.read_text(encoding="utf-8"))
        scenarios = data.get("scenarios", [])

        indexed = 0
        for s in scenarios:
            nid = _node_id("global", s.get("domain", ""), s.get("id", ""))
            if es_client.doc_exists(COVERAGE_GRAPH_INDEX, nid):
                continue
            node = CoverageNode(
                node_id=nid,
                service="global",
                provider="",
                flow_name=s.get("domain", ""),
                scenario_name=f"{s.get('id', '')} — {s.get('rule', '')}"[:200],
                scenario_type="happy_path",
                test_exists=(s.get("coverage_status") == "covered"),
                business_importance="critical" if s.get("priority") == "P0" else "high" if s.get("priority") == "P1" else "medium",
                coverage_tags=[s.get("domain", ""), s.get("priority", "")],
                indexed_at=_now(),
            )
            node.embedding = emb.embed(
                f"{node.flow_name} {node.scenario_name}"
            )
            if es_client.index_doc(COVERAGE_GRAPH_INDEX, nid, node.to_doc()):
                indexed += 1

        logger.info("[coverage] ontology: indexed %d new nodes", indexed)
        return indexed

    def mark_scenario_covered_async(
        self,
        service: str,
        scenario_query: str,
        test_method: str,
        test_class: str,
        run_id: str = "",
        compile_success: bool = True,
    ) -> None:
        """Fire-and-forget version — daemon thread, never blocks caller."""
        threading.Thread(
            target=self.mark_scenario_covered,
            args=(service, scenario_query, test_method, test_class, run_id, compile_success),
            daemon=True,
            name="coverage-mark-covered",
        ).start()

    def detect_duplicates(
        self,
        query_text: str,
        service: str,
        limit: int = 5,
        similarity_threshold: float = 0.88,
        timeout_ms: Optional[int] = None,
    ) -> List[CoverageNode]:
        """Return already-covered scenarios semantically similar to query_text.

        High threshold (0.88) to reduce false positives — only near-exact dupes flagged.
        Returns [] when ES unavailable, coverage disabled, or timeout.
        """
        if not es_client.is_available():
            return []
        if not RetrievalConfig.is_enabled_for("coverage"):
            return []

        q_vec = emb.embed(query_text)
        ms = timeout_ms or RetrievalConfig.timeout_ms()

        try:
            from concurrent.futures import ThreadPoolExecutor, TimeoutError as FTimeout

            def _q():
                return es_client.search(
                    COVERAGE_GRAPH_INDEX,
                    {
                        "size": limit,
                        "knn":  {
                            "field":          "embedding",
                            "query_vector":   q_vec,
                            "num_candidates": 30,
                            "filter": [
                                {"terms": {"service": list(dict.fromkeys([service, service.upper(), "common"]))}},
                                {"term":  {"test_exists": True}},
                                {"term":  {"compile_success": True}},
                            ],
                        },
                    },
                    timeout_ms=ms,
                )

            with ThreadPoolExecutor(max_workers=1) as ex:
                fut = ex.submit(_q)
                try:
                    hits = fut.result(timeout=ms / 1000)
                except (FTimeout, Exception):
                    return []
        except Exception:
            return []

        dupes = []
        for hit in (hits or []):
            score = hit.get("_score") or 0
            if score >= similarity_threshold:
                dupes.append(_hit_to_node(hit))
        return dupes


# ── Helpers ───────────────────────────────────────────────────────────────────

def _hit_to_node(hit: Dict[str, Any]) -> CoverageNode:
    """Convert a flat ES hit dict (as returned by es_client.search) to CoverageNode."""
    return CoverageNode(
        node_id=hit.get("node_id", ""),
        service=hit.get("service", ""),
        provider=hit.get("provider", ""),
        flow_name=hit.get("flow_name", ""),
        scenario_name=hit.get("scenario_name", ""),
        scenario_type=hit.get("scenario_type", ""),
        test_exists=bool(hit.get("test_exists", False)),
        test_method=hit.get("test_method", ""),
        test_class=hit.get("test_class", ""),
        run_ids_covered=list(hit.get("run_ids_covered") or []),
        coverage_tags=list(hit.get("coverage_tags") or []),
        parent_flow=hit.get("parent_flow", ""),
        business_importance=hit.get("business_importance", "medium"),
        compile_success=bool(hit.get("compile_success", False)),
    )


# ── Module-level singleton ────────────────────────────────────────────────────

_manager: Optional[CoverageGraphManager] = None
_manager_lock = threading.Lock()


def get_manager() -> CoverageGraphManager:
    """Return the process-level CoverageGraphManager singleton."""
    global _manager
    if _manager is None:
        with _manager_lock:
            if _manager is None:
                _manager = CoverageGraphManager()
    return _manager
