"""
codion_publisher.py — Push QACopilot pipeline state to Codion ES dashboard.

Pushes Codion-compatible enriched documents to:
  POST http://codion.paytmpayments.in:8080/api/runs

The Codion server merges the document into the ``codion-agent`` ES index keyed
on ``doc_id``.  Each run of the same Jira ticket appends to ``run_history[]``
so the dashboard shows full reruns history.

Lifecycle hooks called from the pipeline:
  push_pipeline_start()     → POST /workflow — initial "in_progress" doc
  push_phase_update()       → after every Kafka worker stage completes/skips
  push_pipeline_failed()    → when a stage sends the event to DLQ
  push_pipeline_cancelled() → when RunCancelled is raised inside a worker

Configuration (QACopilot/.env):
  CODION_API_URL=http://codion.paytmpayments.in:8080   # override for staging
  CODION_ENABLED=true                                   # false → all pushes are no-ops

Resilience:
  - Never raises — every public method catches and logs all exceptions.
  - Per-run codion_state.json (in outputs/runs/<run_id>/) persists the Codion
    run_id and accumulated phases[] across all worker processes so the dashboard
    always sees the full timeline, not just the last phase.
  - Local fallback: saves the pending JSON to outputs/codion_pending/<doc_id>.json
    before each API call; on success the file is deleted.
  - sync_pending() retries all locally-saved docs; called at pipeline start
    so stale pushes are drained on the next run.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PIPELINE_NAME = os.environ.get("CODION_PIPELINE_NAME", "sdlc")
TOTAL_PHASES = 8   # 8 user-visible Codion phases (11 internal workers grouped)

# Internal worker stage → (Codion phase name, Codion phase order)
# None means the stage is grouped/internal — no Codion push for that stage alone.
#
# Grouping:
#   jira + repo         → QA_JIRA_VALIDATION  (push after repo)
#   diff                → QA_KNOWLEDGE_CONTEXT
#   retrieval_enrichment→ QA_TA_CREATION
#   qa_plan             → QA_CONFIG_SYNC
#   scaffold            → QA_TC_CREATION
#   deployment          → QA_DEPLOYMENT        (verification is internal to this phase)
#   verification        → (no push — part of QA_DEPLOYMENT)
#   regression          → QA_TC_EXECUTION
#   jira_completion     → QA_RESULT            (marks pipeline completed)
#   memory              → (no push — internal QACopilot memory save)
_STAGE_TO_CODION: Dict[str, Optional[tuple[str, int]]] = {
    "jira":                 None,
    "repo":                 ("QA_JIRA_VALIDATION",   1),
    "diff":                 ("QA_KNOWLEDGE_CONTEXT", 2),
    "retrieval_enrichment": ("QA_TA_CREATION",       3),
    "qa_plan":              ("QA_CONFIG_SYNC",        4),
    "scaffold":             ("QA_TC_CREATION",        5),
    "deployment":           ("QA_DEPLOYMENT",         6),
    "verification":         None,
    "regression":           ("QA_TC_EXECUTION",       7),
    "jira_completion":      ("QA_RESULT",             8),
    "memory":               None,
}

# Stage that pushes the last Codion phase AND marks final_status="completed"
_LAST_CODION_STAGE = "jira_completion"

# Ordered list of Codion phases for the "next phase" pointer
# order → (Codion phase name, order)
_CODION_ORDER_TO_PHASE: Dict[int, tuple[str, int]] = {
    v[1]: v
    for v in _STAGE_TO_CODION.values()
    if v is not None
}


# ── Helpers ────────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _doc_id(jira_id: str) -> str:
    """Stable document ID — same across reruns, unique per pipeline type."""
    return f"{jira_id}_{PIPELINE_NAME}"


def _runs_dir() -> Path:
    try:
        from ..core.config import get_platform_root  # type: ignore[attr-defined]
        return get_platform_root() / "outputs" / "runs"
    except Exception:
        return Path(__file__).parent.parent.parent / "outputs" / "runs"


def _pending_dir() -> Path:
    """Local fallback directory for pending Codion docs."""
    try:
        from ..core.config import get_platform_root  # type: ignore[attr-defined]
        d = get_platform_root() / "outputs" / "codion_pending"
    except Exception:
        d = Path(__file__).parent.parent.parent / "outputs" / "codion_pending"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _codion_state_path(run_id: str) -> Path:
    """Path to per-run codion_state.json — shared across all worker processes."""
    return _runs_dir() / run_id / "codion_state.json"


def _load_codion_state(run_id: str) -> Dict[str, Any]:
    """
    Load the per-run Codion state from disk.

    Returns a dict with at least ``crun_id`` and ``phases`` keys.
    Returns an empty dict if the file doesn't exist yet.
    """
    p = _codion_state_path(run_id)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_codion_state(run_id: str, state: Dict[str, Any]) -> None:
    """Atomically write codion_state.json for a run."""
    p = _codion_state_path(run_id)
    tmp = p.with_suffix(".tmp")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        logger.debug("[codion] codion_state write failed: %s", e)


# ── Publisher ──────────────────────────────────────────────────────────────────

class CodionPublisher:
    """
    Codion state publisher.

    All per-run state (Codion run_id + accumulated phases) is stored in
    ``outputs/runs/<run_id>/codion_state.json`` so it is consistent across all
    Kafka worker processes (each worker is a separate OS process with its own
    in-memory state).

    Use ``get_publisher()`` to obtain the process-wide singleton.
    """

    def __init__(self) -> None:
        raw_enabled = os.environ.get("CODION_ENABLED", "true").strip().lower()
        self._enabled: bool = raw_enabled not in ("false", "0", "no", "off")
        self._base_url: str = os.environ.get(
            "CODION_API_URL", "http://codion.paytmpayments.in:8080"
        ).rstrip("/")
        self._endpoint: str = f"{self._base_url}/api/runs"

    # ── Public API ─────────────────────────────────────────────────────────────

    def push_pipeline_start(
        self,
        run_id: str,
        jira_id: str,
        service: Optional[str] = None,
        started_at: Optional[str] = None,
    ) -> None:
        """
        Push an initial ``in_progress`` document when POST /workflow is first called.

        Also creates ``codion_state.json`` for this run so that all downstream
        workers share the same Codion run_id and see an empty phases[] to start.
        """
        if not self._enabled:
            return
        try:
            # Create and persist the Codion run_id now — all workers will read it.
            crun_id = self._init_crun_id(run_id, jira_id)
            started = started_at or _now_iso()

            doc: Dict[str, Any] = {
                "doc_id":        _doc_id(jira_id),
                "jira_id":       jira_id,
                "pipeline_name": PIPELINE_NAME,
                "run_id":        crun_id,
                "project": {
                    "name":     service or "",
                    "language": "java",
                },
                "execution": {
                    "run_id":        crun_id,
                    "executed_by":   os.environ.get("USER", "qa-copilot"),
                    "agent_name":    "QACopilot",
                    "agent_command": "python main.py run",
                    "model_used":    os.environ.get("CURSOR_MODEL", "cursor_first"),
                    "started_at":    started,
                    "completed_at":  None,
                    "final_status":  "in_progress",
                    "total_phases":  TOTAL_PHASES,
                    "current_phase": {"order": 1, "name": "QA_JIRA_VALIDATION"},
                    "failed_phase":  None,
                },
                "phases": [],
                "artifacts": {
                    "jira_url": (
                        f"{os.environ.get('JIRA_BASE_URL', 'https://paytmpayments.atlassian.net')}"
                        f"/browse/{jira_id}"
                    ),
                    "pr_urls":  [],
                    "branches": [],
                },
                "cost": {"current_run_usd": 0},
            }
            self._post(doc, context=f"pipeline_start({jira_id})")
        except Exception as exc:
            logger.warning("[codion] push_pipeline_start error (non-fatal): %s", exc)

    def push_phase_update(
        self,
        run_id: str,
        jira_id: str,
        stage_name: str,
        term: str,            # "completed" | "skipped"
        elapsed_sec: float,
        pr_url: Optional[str] = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        """
        Push a phase-level update after a Kafka worker finishes.

        Loads the accumulated phases from codion_state.json, appends this Codion
        phase, saves back, then POSTs the FULL phases[] so the dashboard always
        shows the complete timeline.

        Stages mapped to None in _STAGE_TO_CODION (jira, verification, memory)
        are silently skipped — they are grouped into adjacent Codion phases.

        When ``stage_name == "jira_completion"`` (last Codion phase),
        final_status → "completed".
        """
        if not self._enabled:
            return
        try:
            # Skip internal/grouped stages that have no Codion phase
            codion_meta = _STAGE_TO_CODION.get(stage_name)
            if codion_meta is None:
                logger.debug("[codion] stage '%s' has no Codion phase — skipping push", stage_name)
                return

            # Skip if pipeline already marked as failed (soft-failure upstream)
            # so downstream workers (e.g. memory) don't overwrite final_status.
            state_pre = _load_codion_state(run_id)
            if state_pre.get("pipeline_failed"):
                logger.debug("[codion] pipeline already failed — skipping phase_update for '%s'", stage_name)
                return

            phase_name, order = codion_meta

            # Load shared state (crun_id + all previously completed Codion phases)
            state = _load_codion_state(run_id)
            crun_id = state.get("crun_id") or self._init_crun_id(run_id, jira_id)

            # Build new Codion phase entry
            phase_entry: Dict[str, Any] = {
                "order":       order,
                "name":        phase_name,
                "status":      "done" if term == "completed" else "skipped",
                "duration_ms": int(elapsed_sec * 1000),
                "exit_code":   0,
                "skip_reason": None if term == "completed" else "skipped by worker",
                "run_id":      crun_id,
                "executed_at": _now_iso(),
            }
            if input_tokens or output_tokens:
                phase_entry["token_usage"] = {
                    "input":  input_tokens,
                    "output": output_tokens,
                }

            # Accumulate: replace existing entry for this order (idempotent on retry),
            # then sort so the timeline is always in correct sequence.
            existing_phases: List[Dict[str, Any]] = state.get("phases", [])
            existing_phases = [p for p in existing_phases if p.get("order") != order]
            existing_phases.append(phase_entry)
            existing_phases.sort(key=lambda p: p.get("order", 0))

            # Persist updated state for the next worker in the chain
            state["crun_id"] = crun_id
            state["phases"]  = existing_phases
            _save_codion_state(run_id, state)

            # Build Codion doc — send full accumulated phases[]
            is_last = (stage_name == _LAST_CODION_STAGE)
            next_codion = _CODION_ORDER_TO_PHASE.get(order + 1)  # next Codion phase

            execution_patch: Dict[str, Any] = {
                "run_id":       crun_id,
                "executed_by":  os.environ.get("USER", "qa-copilot"),
                "agent_name":   "QACopilot",
                "final_status": "completed" if is_last else "in_progress",
                "current_phase": (
                    None if is_last
                    else (
                        {"order": next_codion[1], "name": next_codion[0]}
                        if next_codion else None
                    )
                ),
            }
            if is_last:
                execution_patch["completed_at"] = _now_iso()
                execution_patch["failed_phase"] = None

            doc: Dict[str, Any] = {
                "doc_id":        _doc_id(jira_id),
                "jira_id":       jira_id,
                "pipeline_name": PIPELINE_NAME,
                "run_id":        crun_id,
                "execution":     execution_patch,
                "phases":        existing_phases,   # ← FULL accumulated list
            }
            if pr_url:
                doc["artifacts"] = {
                    "pr_urls": [
                        {"repo": "pgp_automation", "url": pr_url, "status": "open"}
                    ]
                }
            self._post(doc, context=f"phase_update({jira_id}/{stage_name}→{phase_name})")
        except Exception as exc:
            logger.warning("[codion] push_phase_update error (non-fatal): %s", exc)

    def push_phase_failed(
        self,
        run_id: str,
        jira_id: str,
        stage_name: str,
        elapsed_sec: float,
    ) -> None:
        """
        Push a soft-failure for a stage whose process() returned success=False
        instead of raising an exception (e.g. DeploymentWorker, VerificationWorker).

        Adds the phase to accumulated phases[] with ``status: "failed"``,
        sets ``execution.final_status = "failed"``, and persists to codion_state.json
        so subsequent workers (e.g. MemoryWorker) don't overwrite the terminal state.
        """
        if not self._enabled:
            return
        try:
            codion_meta = _STAGE_TO_CODION.get(stage_name)
            if codion_meta is None:
                logger.debug("[codion] stage '%s' has no Codion phase — skipping failed push", stage_name)
                return

            phase_name, order = codion_meta

            state = _load_codion_state(run_id)
            crun_id = state.get("crun_id") or self._init_crun_id(run_id, jira_id)

            # Add failed phase entry to accumulated list
            phase_entry: Dict[str, Any] = {
                "order":       order,
                "name":        phase_name,
                "status":      "failed",
                "duration_ms": int(elapsed_sec * 1000),
                "exit_code":   1,
                "skip_reason": None,
                "run_id":      crun_id,
                "executed_at": _now_iso(),
            }
            existing_phases: List[Dict[str, Any]] = state.get("phases", [])
            existing_phases = [p for p in existing_phases if p.get("order") != order]
            existing_phases.append(phase_entry)
            existing_phases.sort(key=lambda p: p.get("order", 0))

            # Persist — mark pipeline as failed so downstream workers skip their push
            state["crun_id"]        = crun_id
            state["phases"]         = existing_phases
            state["pipeline_failed"] = True   # sentinel for downstream workers
            _save_codion_state(run_id, state)

            doc: Dict[str, Any] = {
                "doc_id":        _doc_id(jira_id),
                "jira_id":       jira_id,
                "pipeline_name": PIPELINE_NAME,
                "run_id":        crun_id,
                "execution": {
                    "run_id":        crun_id,
                    "executed_by":   os.environ.get("USER", "qa-copilot"),
                    "agent_name":    "QACopilot",
                    "final_status":  "failed",
                    "failed_phase":  phase_name,
                    "completed_at":  _now_iso(),
                    "current_phase": None,
                },
                "phases": existing_phases,  # ← full list including the failed phase
            }
            self._post(doc, context=f"phase_failed({jira_id}/{stage_name}→{phase_name})")
        except Exception as exc:
            logger.warning("[codion] push_phase_failed error (non-fatal): %s", exc)

    def push_pipeline_failed(
        self,
        run_id: str,
        jira_id: str,
        failed_stage: str,
        error: str,
    ) -> None:
        """
        Push a failed terminal state when a stage sends its event to DLQ.

        Includes all phases completed so far so the dashboard shows how far
        the pipeline got before failing.
        """
        if not self._enabled:
            return
        try:
            state = _load_codion_state(run_id)
            crun_id = state.get("crun_id") or self._init_crun_id(run_id, jira_id)
            codion_meta = _STAGE_TO_CODION.get(failed_stage)
            display_name = codion_meta[0] if codion_meta else failed_stage

            doc: Dict[str, Any] = {
                "doc_id":        _doc_id(jira_id),
                "jira_id":       jira_id,
                "pipeline_name": PIPELINE_NAME,
                "run_id":        crun_id,
                "execution": {
                    "run_id":        crun_id,
                    "executed_by":   os.environ.get("USER", "qa-copilot"),
                    "agent_name":    "QACopilot",
                    "final_status":  "failed",
                    "failed_phase":  display_name,
                    "completed_at":  _now_iso(),
                    "current_phase": None,
                },
                "phases": state.get("phases", []),  # ← completed phases up to failure
            }
            self._post(doc, context=f"pipeline_failed({jira_id}/{failed_stage})")
        except Exception as exc:
            logger.warning("[codion] push_pipeline_failed error (non-fatal): %s", exc)

    def push_pipeline_cancelled(
        self,
        run_id: str,
        jira_id: str,
        cancelled_at_stage: str,
    ) -> None:
        """
        Push a ``cancelled`` terminal state when the user cancels a run.

        Includes all phases completed before cancellation.
        """
        if not self._enabled:
            return
        try:
            state = _load_codion_state(run_id)
            crun_id = state.get("crun_id") or self._init_crun_id(run_id, jira_id)

            doc: Dict[str, Any] = {
                "doc_id":        _doc_id(jira_id),
                "jira_id":       jira_id,
                "pipeline_name": PIPELINE_NAME,
                "run_id":        crun_id,
                "execution": {
                    "run_id":        crun_id,
                    "executed_by":   os.environ.get("USER", "qa-copilot"),
                    "agent_name":    "QACopilot",
                    "final_status":  "cancelled",
                    "failed_phase":  None,
                    "completed_at":  _now_iso(),
                    "current_phase": None,
                },
                "phases": state.get("phases", []),  # ← phases completed before cancel
            }
            self._post(doc, context=f"pipeline_cancelled({jira_id}/{cancelled_at_stage})")
        except Exception as exc:
            logger.warning("[codion] push_pipeline_cancelled error (non-fatal): %s", exc)

    def sync_pending(self) -> int:
        """
        Retry all locally-saved pending documents.

        Called at pipeline start so stale docs from previous network-blip runs
        are drained before the new run begins.  Returns the count of docs synced.
        """
        if not self._enabled:
            return 0
        count = 0
        try:
            import requests  # noqa: PLC0415
            for p in _pending_dir().glob("*.json"):
                try:
                    doc = json.loads(p.read_text(encoding="utf-8"))
                    resp = requests.post(
                        self._endpoint, json=doc,
                        timeout=5,
                        headers={"Content-Type": "application/json"},
                    )
                    if resp.status_code < 300:
                        p.unlink(missing_ok=True)
                        count += 1
                except Exception:
                    pass
        except Exception as exc:
            logger.warning("[codion] sync_pending error: %s", exc)
        if count:
            logger.info("[codion] synced %d pending doc(s)", count)
        return count

    # ── Internal ───────────────────────────────────────────────────────────────

    def _init_crun_id(self, run_id: str, jira_id: str) -> str:
        """
        Create and persist the Codion run_id for this pipeline run.

        If ``codion_state.json`` already has a ``crun_id`` (written by
        push_pipeline_start), returns that — ensuring all workers use the same id.
        Only generates a new epoch_ms id if no state file exists yet.
        """
        state = _load_codion_state(run_id)
        if state.get("crun_id"):
            return state["crun_id"]
        # First time — create and persist
        crun_id = f"{jira_id}_{int(time.time() * 1000)}"
        state["crun_id"] = crun_id
        state.setdefault("phases", [])
        _save_codion_state(run_id, state)
        return crun_id

    def _post(self, doc: Dict[str, Any], context: str = "") -> None:
        """
        POST the doc to Codion.  Saves a local fallback file FIRST, then POSTs.
        On success the local file is deleted.  On failure the file remains for
        sync_pending() to retry.

        This method may raise — callers wrap it in try/except.
        """
        import requests  # noqa: PLC0415 — lazy; not in all envs

        # 1. Write local fallback (atomic-safe: always write before network call)
        local_path: Optional[Path] = _pending_dir() / f"{doc['doc_id']}.json"
        try:
            tmp = local_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")
            tmp.replace(local_path)
        except Exception as write_err:
            logger.debug("[codion] local fallback write failed: %s", write_err)
            local_path = None

        # 2. POST to Codion API
        try:
            resp = requests.post(
                self._endpoint,
                json=doc,
                timeout=5,
                headers={"Content-Type": "application/json"},
            )
            if resp.status_code < 300:
                logger.debug("[codion] ✓ %s → HTTP %d", context, resp.status_code)
                if local_path:
                    try:
                        local_path.unlink(missing_ok=True)
                    except Exception:
                        pass
            else:
                logger.warning(
                    "[codion] ✗ %s → HTTP %d: %s",
                    context, resp.status_code, resp.text[:300],
                )
        except Exception as net_err:
            logger.warning("[codion] ✗ %s → %s  (doc saved locally for retry)", context, net_err)


# ── Singleton access ───────────────────────────────────────────────────────────

_publisher: Optional[CodionPublisher] = None


def get_publisher() -> CodionPublisher:
    """Return the process-wide CodionPublisher singleton (lazy-initialised)."""
    global _publisher
    if _publisher is None:
        _publisher = CodionPublisher()
    return _publisher
