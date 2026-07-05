"""
Regression deployment orchestrator.

Defines a multi-step deployment pipeline and executes it with
parallel/sequential semantics, build monitoring, and failure diagnosis.

NO job is skipped on failure — every job runs regardless.
Failures are collected and reported at the end with console log excerpts.

Progress is reported via Python logging so it works in both CLI
(Rich handler) and MCP server (log notifications) contexts.

Pipeline structure (3 phases):
  Phase 1: Three parallel chains (core services + their dependents)
  Phase 2: Three parallel chains of sequential services
  Phase 3: One sequential chain of UI deployments
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jenkins_client import JenkinsClient
from cascade_rules import fill_reactive_params

logger = logging.getLogger(__name__)

# ── Job config loaded from external file ──────────────────────────
_CONFIG_PATH = Path(__file__).resolve().parent / "regression_config.json"


def _load_regression_config() -> dict[str, dict]:
    """Load job configuration from regression_config.json."""
    if not _CONFIG_PATH.exists():
        logger.error("regression_config.json not found at %s", _CONFIG_PATH)
        raise FileNotFoundError(
            f"regression_config.json not found — expected at {_CONFIG_PATH}"
        )
    with open(_CONFIG_PATH) as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith("_")}


REGRESSION_JOBS: dict[str, dict] = _load_regression_config()

# ── Pipeline definition ──────────────────────────────────────────

REGRESSION_PIPELINE = [
    {
        "name": "Step 1+2 — Core Services + Dependents",
        "description": "FF4j→Instaproxy, Mapping→PgProxy, Theia→POS in parallel",
        "chains": [
            ["ff4j-service-fatJar-e2e", "Preprod-BnR/middleware+insta-service-e2e"],
            ["Preprod-BnR/Deploy-mapping-service-e2e", "Preprod-BnR/Deploy-pgproxy-notification-service-e2e"],
            ["Preprod-BnR/Deploy-theia-service-e2e", "Preprod-BnR/Deploy-PaymentOptionService-e2e"],
        ],
    },
    {
        "name": "Step 3 — Service Chains",
        "description": "MerchantStatus→Refund→SavedCard | NotifQueue→CommGateway | Subscription→Link",
        "chains": [
            [
                "Preprod-BnR/merchant-status-service-e2e",
                "Preprod-BnR/refund-service-e2e",
                "Preprod-BnR/Deploy-saved-card-service-e2e",
            ],
            [
                "Preprod-BnR/Deploy-notification-queue-handler-e2e",
                "Preprod-BnR/Deploy-communication-gateway-e2e",
            ],
            [
                "Preprod-BnR/subscription-service-e2e",
                "Preprod-BnR/link-based-service-e2e",
            ],
        ],
    },
    {
        "name": "Step 4 — UI Deployments",
        "description": "PaymentPlus → MerchantPGPUI Client → CheckoutJS → MerchantPGPUI Server (sequential)",
        "chains": [
            [
                "Preprod-BnR/payment-plus-appui-e2e",
                "Preprod-BnR/build-merchantpgpui-client-e2e",
                "Preprod-BnR/checkoutjs-deployui-e2e",
                "Preprod-BnR/Deploy-pgp-merchantpgpui-node20-e2e",
            ],
        ],
    },
]


@dataclass
class JobResult:
    job: str
    label: str
    build_number: int | None = None
    result: str = "PENDING"
    duration_ms: int | None = None
    url: str | None = None
    failure_log: str | None = None


@dataclass
class RegressionReport:
    profile: str
    branch: str
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    succeeded: list[JobResult] = field(default_factory=list)
    failed: list[JobResult] = field(default_factory=list)

    @property
    def overall_result(self) -> str:
        if self.failed:
            return "FAILURE"
        return "SUCCESS"

    @property
    def elapsed_minutes(self) -> float:
        end = self.finished_at or time.time()
        return (end - self.started_at) / 60

    def to_dict(self) -> dict:
        def _jr(jr: JobResult) -> dict:
            d: dict[str, Any] = {"job": jr.job, "label": jr.label, "result": jr.result}
            if jr.build_number:
                d["build_number"] = jr.build_number
            if jr.duration_ms:
                d["duration_s"] = round(jr.duration_ms / 1000, 1)
            if jr.url:
                d["url"] = jr.url
            if jr.failure_log:
                d["failure_log_tail"] = jr.failure_log[-1500:]
            return d

        return {
            "overall_result": self.overall_result,
            "profile": self.profile,
            "branch": self.branch,
            "elapsed_minutes": round(self.elapsed_minutes, 1),
            "total_jobs": len(self.succeeded) + len(self.failed),
            "succeeded": [_jr(j) for j in self.succeeded],
            "failed": [_jr(j) for j in self.failed],
        }


class RegressionRunner:
    """Executes the regression deployment pipeline with monitoring and diagnosis."""

    def __init__(self, client: JenkinsClient, cascade_rules: dict[str, dict]):
        self.client = client
        self.cascade_rules = cascade_rules

    def run(
        self,
        profile: str,
        branch: str,
        on_phase_start=None,
        on_job_start=None,
        on_job_done=None,
        job_stacks: dict | None = None,
    ) -> dict:
        """
        Execute the full regression pipeline.
        Every job runs regardless of failures in other jobs or phases.
        Returns a structured report dict suitable for the LLM.

        Optional callbacks (used by RegressionManager for live progress tracking):
          on_phase_start(phase_name: str)
          on_job_start(job_key: str, label: str)
          on_job_done(jr: JobResult)
        """
        report = RegressionReport(profile=profile, branch=branch)

        total_jobs = sum(len(c) for phase in REGRESSION_PIPELINE for c in phase["chains"])
        logger.info("=== Regression Deployment: %s / %s — %d phases, %d jobs ===",
                     profile, branch, len(REGRESSION_PIPELINE), total_jobs)

        for phase_idx, phase in enumerate(REGRESSION_PIPELINE, 1):
            logger.info("--- Phase %d: %s ---", phase_idx, phase["name"])
            if phase.get("description"):
                logger.info("    %s", phase["description"])

            if on_phase_start:
                on_phase_start(phase["name"])

            chains = phase["chains"]

            with ThreadPoolExecutor(max_workers=len(chains)) as pool:
                future_to_idx = {
                    pool.submit(
                        self._run_chain, chain, profile, branch,
                        on_job_start, on_job_done, job_stacks,
                    ): i
                    for i, chain in enumerate(chains)
                }
                idx_to_results: dict[int, list[JobResult]] = {}
                for future in as_completed(future_to_idx):
                    idx = future_to_idx[future]
                    try:
                        idx_to_results[idx] = future.result()
                    except Exception as exc:
                        logger.error("Chain %d crashed: %s", idx, exc, exc_info=True)
                        for job_key in chains[idx]:
                            cfg = REGRESSION_JOBS.get(job_key, {})
                            jr = JobResult(
                                job=job_key, label=cfg.get("label", job_key),
                                result="ERROR", failure_log=str(exc),
                            )
                            if on_job_done:
                                on_job_done(jr)
                            idx_to_results.setdefault(idx, []).append(jr)

                for i in range(len(chains)):
                    for jr in idx_to_results.get(i, []):
                        if jr.result == "SUCCESS":
                            report.succeeded.append(jr)
                        else:
                            report.failed.append(jr)

        report.finished_at = time.time()
        self._log_summary(report)
        return report.to_dict()

    def _run_chain(
        self,
        chain: list[str],
        profile: str,
        branch: str,
        on_job_start=None,
        on_job_done=None,
        job_stacks: dict | None = None,
    ) -> list[JobResult]:
        """
        Run a sequential chain of jobs.
        Every job runs even if earlier ones in the chain fail.
        """
        results: list[JobResult] = []
        upstream_failed = False

        for job_key in chain:
            cfg = REGRESSION_JOBS.get(job_key, {})
            label = cfg.get("label", job_key)
            params = self._build_params(job_key, profile, branch, job_stacks)
            if upstream_failed:
                logger.warning("⚠ %s running despite upstream failure in chain", label)

            logger.info("▶ %s — triggering…", label)

            if on_job_start:
                on_job_start(job_key, label)

            jr = self._trigger_and_monitor(job_key, label, params)
            results.append(jr)

            if on_job_done:
                on_job_done(jr)

            if jr.result == "SUCCESS":
                dur = f" ({jr.duration_ms // 1000}s)" if jr.duration_ms else ""
                logger.info("✓ %s #%s — SUCCESS%s", label, jr.build_number, dur)
            else:
                logger.warning("✗ %s #%s — %s", label, jr.build_number or "?", jr.result)
                upstream_failed = True

        return results

    def _trigger_and_monitor(self, job_key: str, label: str, params: dict) -> JobResult:
        """Trigger one job, wait for completion, diagnose on failure."""
        jr = JobResult(job=job_key, label=label)
        try:
            status = self.client.trigger_and_wait(
                job_key, params,
                queue_timeout=300,
                build_timeout=1800,
                poll_interval=15,
            )
            jr.build_number = status.get("number")
            jr.result = status.get("result", "UNKNOWN")
            jr.duration_ms = status.get("duration_ms")
            jr.url = status.get("url")

            if jr.result != "SUCCESS" and jr.build_number:
                try:
                    jr.failure_log = self.client.get_console_log(job_key, jr.build_number, tail=2000)
                except Exception as exc:
                    jr.failure_log = f"(Could not fetch log: {exc})"
                    logger.warning("Failed to fetch console log for %s #%d: %s", job_key, jr.build_number, exc)

        except Exception as exc:
            jr.result = "ERROR"
            jr.failure_log = str(exc)
            logger.error("Build lifecycle error for %s: %s", job_key, exc, exc_info=True)

        return jr

    def _build_params(
        self,
        job_key: str,
        profile: str,
        branch: str,
        job_stacks: dict | None = None,
    ) -> dict:
        """Assemble the full parameter dict for a job (Profile + branches + stack + cascade)."""
        cfg = REGRESSION_JOBS.get(job_key, {})
        params: dict[str, str] = {"Profile": profile}
        for key, value in cfg.get("fixed_params", {}).items():
            params[key] = str(value)
        for bp in cfg.get("branch_params", ["Branch"]):
            params[bp] = branch
        # Inject runtime stack params when available for this job.
        if job_stacks:
            stack = job_stacks.get(job_key)
            if stack:
                if stack.get("java") is not None:
                    params["javaVersion"] = f"java{stack['java']}"
                if stack.get("tomcat") is not None:
                    params["TomcatVersion"] = f"tomcat-{stack['tomcat']}"
        params = fill_reactive_params(params, self.cascade_rules)
        return params

    @staticmethod
    def _log_summary(report: RegressionReport) -> None:
        logger.info("=== Regression Summary: %s | %s / %s | %.1f min ===",
                     report.overall_result, report.profile, report.branch,
                     report.elapsed_minutes)
        for jr in report.succeeded:
            dur = f" ({jr.duration_ms // 1000}s)" if jr.duration_ms else ""
            logger.info("  ✓ %s #%s%s", jr.label, jr.build_number or "", dur)
        for jr in report.failed:
            logger.warning("  ✗ %s #%s — %s", jr.label, jr.build_number or "?", jr.result)


# ── Background execution manager ─────────────────────────────────

@dataclass
class _RunState:
    """Tracks a single background regression run."""
    run_id: str
    profile: str
    branch: str
    status: str = "RUNNING"  # RUNNING | COMPLETED | ERROR
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    current_phase: str = ""
    current_job: str = ""
    completed_jobs: list[dict] = field(default_factory=list)
    report: dict | None = None
    error: str | None = None


class RegressionManager:
    """
    Non-blocking wrapper around RegressionRunner.

    start() launches the pipeline in a background thread and returns
    immediately with a run_id.  get_status() returns live progress.
    The MCP server stays fully responsive throughout.

    Each call to start() creates a fresh RegressionRunner so concurrent
    regression runs do not share any mutable state.

    If a RunStore is provided, run state is persisted to SQLite so
    get_status() continues to work after a server restart.
    """

    def __init__(
        self,
        client: JenkinsClient,
        cascade_rules: dict,
        store=None,
    ):
        self._client = client
        self._cascade_rules = cascade_rules
        self._store = store
        self._runs: dict[str, _RunState] = {}
        self._lock = threading.Lock()

    # -- public API ------------------------------------------------

    def start(self, profile: str, branch: str) -> dict:
        run_id = uuid.uuid4().hex[:12]
        state = _RunState(run_id=run_id, profile=profile, branch=branch)

        with self._lock:
            self._runs[run_id] = state

        if self._store:
            self._store.save(run_id, "regression", self._snapshot(state))

        thread = threading.Thread(
            target=self._execute,
            args=(run_id, profile, branch),
            daemon=True,
            name=f"regression-{run_id}",
        )
        thread.start()

        return {
            "run_id": run_id,
            "status": "RUNNING",
            "message": (
                f"Regression pipeline started in the background for "
                f"profile={profile}, branch={branch}. "
                f"Use get_regression_status(run_id='{run_id}') to poll progress. "
                f"The server remains fully responsive for other queries."
            ),
        }

    def get_status(self, run_id: str) -> dict:
        with self._lock:
            state = self._runs.get(run_id)

        if state is not None:
            return self._snapshot(state)

        # Not in memory — check persistent store (e.g. after server restart)
        if self._store:
            persisted = self._store.get(run_id)
            if persisted:
                return persisted

        return {"error": f"No regression run found with id '{run_id}'"}

    def list_runs(self) -> list[dict]:
        with self._lock:
            hot_ids = set(self._runs.keys())
            hot = [self._snapshot(s) for s in self._runs.values()]

        if self._store:
            cold = [
                r for r in self._store.list_recent("regression")
                if r.get("run_id") not in hot_ids
            ]
            return hot + cold

        return hot

    # -- internal --------------------------------------------------

    def _snapshot(self, state: _RunState) -> dict[str, Any]:
        elapsed = (state.finished_at or time.time()) - state.started_at
        snap: dict[str, Any] = {
            "run_id": state.run_id,
            "status": state.status,
            "profile": state.profile,
            "branch": state.branch,
            "started_at": state.started_at,
            "elapsed_minutes": round(elapsed / 60, 1),
            "current_phase": state.current_phase,
            "current_job": state.current_job,
            "jobs_completed": len(state.completed_jobs),
            "completed_jobs": state.completed_jobs,
        }
        if state.finished_at:
            snap["finished_at"] = state.finished_at
        if state.report:
            snap["report"] = state.report
        if state.error:
            snap["error"] = state.error
        return snap

    def _execute(self, run_id: str, profile: str, branch: str) -> None:
        """
        Runs in a background thread.
        Creates a fresh RegressionRunner so this run is fully isolated
        from any other concurrent runs — no shared mutable state.
        """
        with self._lock:
            state = self._runs[run_id]

        def on_phase_start(phase_name: str) -> None:
            with self._lock:
                state.current_phase = phase_name

        def on_job_start(job_key: str, label: str) -> None:
            with self._lock:
                state.current_job = label

        def on_job_done(jr: JobResult) -> None:
            with self._lock:
                state.completed_jobs.append({
                    "job": jr.job,
                    "label": jr.label,
                    "result": jr.result,
                    "build_number": jr.build_number,
                })
            if self._store:
                with self._lock:
                    snap = self._snapshot(state)
                self._store.save(run_id, "regression", snap)

        try:
            runner = RegressionRunner(self._client, self._cascade_rules)
            report = runner.run(
                profile, branch,
                on_phase_start=on_phase_start,
                on_job_start=on_job_start,
                on_job_done=on_job_done,
            )

            with self._lock:
                state.status = "COMPLETED"
                state.finished_at = time.time()
                state.current_phase = "Done"
                state.current_job = ""
                state.report = report

            if self._store:
                self._store.save(run_id, "regression", self._snapshot(state))

        except Exception as exc:
            logger.error("Regression run %s crashed: %s", run_id, exc, exc_info=True)
            with self._lock:
                state.status = "ERROR"
                state.finished_at = time.time()
                state.error = str(exc)

            if self._store:
                self._store.save(run_id, "regression", self._snapshot(state))
