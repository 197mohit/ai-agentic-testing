"""
Code Coverage workflow orchestrator.

Three-step pipeline:
  Step 1: Run Preprod-BnR/CodeCoverage — build & generate coverage dumps
  Step 2: Run PGP_CodeCoverage_Uploader for each service sequentially
  Step 3: Run PGP_JacocoReportComparison for each service (LRD = Step 1 date)

Each step runs in a background thread so the MCP server stays responsive.
Steps are dependent — Step 2 requires Step 1 SUCCESS, Step 3 requires Step 2 SUCCESS.
The LLM handles user interaction (param collection, proceed confirmation) between steps.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from jenkins_client import JenkinsClient

logger = logging.getLogger(__name__)

# ── Job paths & service lists ─────────────────────────────────────

CODECOVERAGE_JOB = "Preprod-BnR/CodeCoverage"
UPLOADER_JOB = "PGP_CodeCoverage_Uploader"
JACOCO_JOB = "PGP_JacocoReportComparison"

UPLOADER_SERVICES = [
    "Communication-Gateway",
    "InstaProxy",
    "Mapping-Service",
    "Merchant-Status",
    "Notification-Queue-Handler",
    "Pgproxy-Notification",
    "Refund",
    "SavedCard",
    "Subscription",
    "Theia",
    "upi-psp-processor",
]

JACOCO_SERVICES = [
    "Communication-Gateway",
    "InstaProxy",
    "Merchant-Status",
    "Notification-Queue-Handler",
    "Pgproxy-Notification",
    "Refund",
    "SavedCard",
    "Subscription",
    "Theia",
    "upi-psp-processor",
]

# ── Data classes ──────────────────────────────────────────────────


@dataclass
class _ServiceResult:
    service: str
    status: str = "PENDING"
    build_number: int | None = None
    duration_s: float | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"service": self.service, "status": self.status}
        if self.build_number:
            d["build_number"] = self.build_number
        if self.duration_s:
            d["duration_s"] = round(self.duration_s, 1)
        if self.error:
            d["error"] = self.error
        return d


@dataclass
class _CCState:
    run_id: str
    started_at: float = field(default_factory=time.time)

    # Step 1
    step1_status: str = "PENDING"
    step1_params: dict = field(default_factory=dict)
    step1_build_number: int | None = None
    step1_last_successful_date: str | None = None  # saved BEFORE running the job
    step1_error: str | None = None

    # Step 2
    step2_status: str = "PENDING"
    step2_current_service: str = ""
    step2_results: list[_ServiceResult] = field(default_factory=list)

    # Step 3
    step3_status: str = "PENDING"
    step3_current_service: str = ""
    step3_results: list[_ServiceResult] = field(default_factory=list)


# ── Manager ───────────────────────────────────────────────────────


class CodeCoverageManager:
    """
    Non-blocking orchestrator for the 3-step CodeCoverage workflow.

    If a RunStore is provided, step state is persisted to SQLite so
    get_status() continues to work after a server restart.
    """

    def __init__(self, client: JenkinsClient, store=None):
        self._client = client
        self._store = store
        self._runs: dict[str, _CCState] = {}
        self._lock = threading.Lock()

    # ── Step 1: CodeCoverage ──────────────────────────────────────

    def start_step1(self, params: dict) -> dict:
        """Trigger CodeCoverage job in background. Returns immediately with run_id."""
        run_id = uuid.uuid4().hex[:12]
        state = _CCState(run_id=run_id, step1_params=params, step1_status="RUNNING")

        # Save the last successful build date BEFORE triggering the new job
        saved_date = self._fetch_last_successful_date()
        state.step1_last_successful_date = saved_date

        with self._lock:
            self._runs[run_id] = state

        if self._store:
            self._store.save(run_id, "codecoverage", self._snapshot(state))

        threading.Thread(
            target=self._execute_step1, args=(run_id,),
            daemon=True, name=f"cc-step1-{run_id}",
        ).start()

        return {
            "run_id": run_id,
            "status": "RUNNING",
            "step": 1,
            "job": CODECOVERAGE_JOB,
            "last_successful_date": saved_date,
            "message": (
                f"CodeCoverage job triggered in background. "
                f"Last successful build date saved: {saved_date} (will be used as LRD in Step 3). "
                f"Use get_codecoverage_status(run_id='{run_id}') to poll progress. "
                f"Once Step 1 completes, ask the user if they want to proceed with Step 2."
            ),
        }

    # ── Step 2: CodeCoverage Uploader ─────────────────────────────

    def start_step2(
        self, run_id: str, date: str | None = None,
        executed_on: str = "CodeCoverage",
    ) -> dict:
        """Run Uploader for all 11 services sequentially. Requires Step 1 SUCCESS."""
        with self._lock:
            state = self._runs.get(run_id)

        if not state:
            return {"error": f"No CodeCoverage run found with id '{run_id}'"}
        if state.step1_status != "SUCCESS":
            return {
                "error": (
                    f"Step 1 status is '{state.step1_status}'. "
                    f"Step 2 requires Step 1 to be SUCCESS."
                ),
            }
        if state.step2_status == "RUNNING":
            return {"error": "Step 2 is already running"}

        # PGP_CodeCoverage_Uploader expects Date in YYYY/MM/DD format
        upload_date = date or datetime.now().strftime("%Y/%m/%d")

        with self._lock:
            state.step2_status = "RUNNING"
            state.step2_results = []

        threading.Thread(
            target=self._execute_step2,
            args=(run_id, upload_date, executed_on),
            daemon=True, name=f"cc-step2-{run_id}",
        ).start()

        return {
            "run_id": run_id,
            "status": "RUNNING",
            "step": 2,
            "job": UPLOADER_JOB,
            "services_count": len(UPLOADER_SERVICES),
            "date": upload_date,
            "executed_on": executed_on,
            "message": (
                f"CodeCoverage Uploader started for {len(UPLOADER_SERVICES)} services "
                f"(Date={upload_date}). "
                f"Use get_codecoverage_status(run_id='{run_id}') to poll progress. "
                f"Once Step 2 completes, ask the user if they want to proceed with Step 3."
            ),
        }

    # ── Step 3: Jacoco Report Comparison ──────────────────────────

    def start_step3(self, run_id: str) -> dict:
        """Run Jacoco Comparison for all 10 services. Requires Step 2 SUCCESS."""
        with self._lock:
            state = self._runs.get(run_id)

        if not state:
            return {"error": f"No CodeCoverage run found with id '{run_id}'"}
        if state.step2_status != "SUCCESS":
            return {
                "error": (
                    f"Step 2 status is '{state.step2_status}'. "
                    f"Step 3 requires Step 2 to be SUCCESS."
                ),
            }
        if state.step3_status == "RUNNING":
            return {"error": "Step 3 is already running"}

        # LRD = last successful build date saved before Step 1 ran
        lrd = state.step1_last_successful_date
        if not lrd:
            return {"error": "No last successful build date was saved in Step 1 — cannot set LRD"}

        with self._lock:
            state.step3_status = "RUNNING"
            state.step3_results = []

        threading.Thread(
            target=self._execute_step3, args=(run_id, lrd),
            daemon=True, name=f"cc-step3-{run_id}",
        ).start()

        return {
            "run_id": run_id,
            "status": "RUNNING",
            "step": 3,
            "job": JACOCO_JOB,
            "services_count": len(JACOCO_SERVICES),
            "lrd": lrd,
            "message": (
                f"Jacoco Report Comparison started for {len(JACOCO_SERVICES)} services "
                f"(LRD={lrd}). "
                f"Use get_codecoverage_status(run_id='{run_id}') to poll progress."
            ),
        }

    # ── Status & listing ──────────────────────────────────────────

    def get_status(self, run_id: str) -> dict:
        """Return full status of all three steps for a run."""
        with self._lock:
            state = self._runs.get(run_id)

        if state is not None:
            return self._snapshot(state)

        # Not in memory — check persistent store (e.g. after server restart)
        if self._store:
            persisted = self._store.get(run_id)
            if persisted:
                return persisted

        return {"error": f"No CodeCoverage run found with id '{run_id}'"}

    def list_runs(self) -> list[dict]:
        """List all CodeCoverage runs."""
        with self._lock:
            hot_ids = set(self._runs.keys())
            hot = [self._snapshot(s) for s in self._runs.values()]

        if self._store:
            cold = [
                r for r in self._store.list_recent("codecoverage")
                if r.get("run_id") not in hot_ids
            ]
            return hot + cold

        return hot

    # ── Snapshot helper ───────────────────────────────────────────

    def _snapshot(self, state: _CCState) -> dict:
        """Build the full status dict for a run (used for get_status and persistence)."""
        elapsed = time.time() - state.started_at
        return {
            "run_id": state.run_id,
            "status": (
                state.step3_status if state.step3_status != "PENDING"
                else state.step2_status if state.step2_status != "PENDING"
                else state.step1_status
            ),
            "started_at": state.started_at,
            "elapsed_minutes": round(elapsed / 60, 1),
            "step1": {
                "status": state.step1_status,
                "job": CODECOVERAGE_JOB,
                "build_number": state.step1_build_number,
                "last_successful_date": state.step1_last_successful_date,
                **({"error": state.step1_error} if state.step1_error else {}),
            },
            "step2": self._step_status(
                state.step2_status, state.step2_current_service,
                state.step2_results, UPLOADER_JOB,
            ),
            "step3": self._step_status(
                state.step3_status, state.step3_current_service,
                state.step3_results, JACOCO_JOB,
                lrd=state.step1_last_successful_date,
            ),
        }

    # ── Internal execution ────────────────────────────────────────

    def _execute_step1(self, run_id: str) -> None:
        state = self._runs[run_id]
        try:
            logger.info(
                "▶ CodeCoverage Step 1: triggering %s (LRD saved: %s)",
                CODECOVERAGE_JOB, state.step1_last_successful_date,
            )
            status = self._client.trigger_and_wait(
                CODECOVERAGE_JOB, state.step1_params,
                queue_timeout=300, build_timeout=3600, poll_interval=20,
            )
            build_num = status.get("number")
            result = status.get("result", "UNKNOWN")

            with self._lock:
                state.step1_build_number = build_num
                if result == "SUCCESS":
                    state.step1_status = "SUCCESS"
                    logger.info("✓ CodeCoverage Step 1 #%s — SUCCESS", build_num)
                else:
                    state.step1_status = "FAILURE"
                    state.step1_error = f"Build #{build_num} result: {result}"
                    logger.warning("✗ CodeCoverage Step 1 #%s — %s", build_num, result)

        except Exception as exc:
            logger.error("CodeCoverage Step 1 error: %s", exc, exc_info=True)
            with self._lock:
                state.step1_status = "ERROR"
                state.step1_error = str(exc)

        finally:
            if self._store:
                with self._lock:
                    snap = self._snapshot(state)
                self._store.save(run_id, "codecoverage", snap)

    def _execute_step2(self, run_id: str, date: str, executed_on: str) -> None:
        state = self._runs[run_id]
        all_ok = True
        try:
            for svc in UPLOADER_SERVICES:
                sr = _ServiceResult(service=svc, status="RUNNING")
                with self._lock:
                    state.step2_results.append(sr)
                    state.step2_current_service = svc

                logger.info("▶ Step 2: Uploading %s (Date=%s)", svc, date)
                try:
                    status = self._client.trigger_and_wait(
                        UPLOADER_JOB,
                        {"Service": svc, "Date": date, "Executed_On": executed_on},
                        queue_timeout=300, build_timeout=1200, poll_interval=15,
                    )
                    sr.build_number = status.get("number")
                    sr.duration_s = (status.get("duration_ms") or 0) / 1000
                    sr.status = status.get("result", "UNKNOWN")
                    if sr.status != "SUCCESS":
                        all_ok = False
                    logger.info(
                        "  %s %s #%s — %s",
                        "✓" if sr.status == "SUCCESS" else "✗",
                        svc, sr.build_number, sr.status,
                    )
                except Exception as exc:
                    sr.status = "ERROR"
                    sr.error = str(exc)
                    all_ok = False
                    logger.error("  ✗ %s — %s", svc, exc)

            with self._lock:
                state.step2_status = "SUCCESS" if all_ok else "FAILURE"
                state.step2_current_service = ""
            logger.info("CodeCoverage Step 2 complete: %s", state.step2_status)

        except Exception as exc:
            logger.error("CodeCoverage Step 2 crashed: %s", exc, exc_info=True)
            with self._lock:
                state.step2_status = "ERROR"

        finally:
            if self._store:
                with self._lock:
                    snap = self._snapshot(state)
                self._store.save(run_id, "codecoverage", snap)

    def _execute_step3(self, run_id: str, lrd: str) -> None:
        state = self._runs[run_id]
        all_ok = True
        try:
            for svc in JACOCO_SERVICES:
                sr = _ServiceResult(service=svc, status="RUNNING")
                with self._lock:
                    state.step3_results.append(sr)
                    state.step3_current_service = svc

                logger.info("▶ Step 3: Jacoco Comparison %s (LRD=%s)", svc, lrd)
                try:
                    status = self._client.trigger_and_wait(
                        JACOCO_JOB,
                        {"Service": svc, "LRD": lrd},
                        queue_timeout=300, build_timeout=1200, poll_interval=15,
                    )
                    sr.build_number = status.get("number")
                    sr.duration_s = (status.get("duration_ms") or 0) / 1000
                    sr.status = status.get("result", "UNKNOWN")
                    if sr.status != "SUCCESS":
                        all_ok = False
                    logger.info(
                        "  %s %s #%s — %s",
                        "✓" if sr.status == "SUCCESS" else "✗",
                        svc, sr.build_number, sr.status,
                    )
                except Exception as exc:
                    sr.status = "ERROR"
                    sr.error = str(exc)
                    all_ok = False
                    logger.error("  ✗ %s — %s", svc, exc)

            with self._lock:
                state.step3_status = "SUCCESS" if all_ok else "FAILURE"
                state.step3_current_service = ""
            logger.info("CodeCoverage Step 3 complete: %s", state.step3_status)

        except Exception as exc:
            logger.error("CodeCoverage Step 3 crashed: %s", exc, exc_info=True)
            with self._lock:
                state.step3_status = "ERROR"

        finally:
            if self._store:
                with self._lock:
                    snap = self._snapshot(state)
                self._store.save(run_id, "codecoverage", snap)

    # ── Helpers ───────────────────────────────────────────────────

    def _fetch_last_successful_date(self) -> str | None:
        """Query Jenkins for the last successful CodeCoverage build date (YYYY-MM-DD)."""
        try:
            info = self._client.get_job_info(CODECOVERAGE_JOB)
            last_ok = info.get("lastSuccessfulBuild")
            if not last_ok or not last_ok.get("number"):
                logger.warning("No previous successful build found for %s", CODECOVERAGE_JOB)
                return None

            build = self._client.get_build_status(CODECOVERAGE_JOB, last_ok["number"])
            ts = build.get("timestamp")
            if ts:
                dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
                # PGP_JacocoReportComparison expects LRD in YYYY-MM-DD format
                date_str = dt.strftime("%Y-%m-%d")
                logger.info(
                    "Last successful CodeCoverage build: #%s on %s",
                    last_ok["number"], date_str,
                )
                return date_str

            logger.warning("Build #%s has no timestamp", last_ok["number"])
            return None

        except Exception as exc:
            logger.error("Failed to fetch last successful build date: %s", exc)
            return None

    @staticmethod
    def _step_status(
        status: str, current_service: str,
        results: list[_ServiceResult], job: str,
        lrd: str | None = None,
    ) -> dict:
        done = [r for r in results if r.status not in ("PENDING", "RUNNING")]
        d: dict[str, Any] = {
            "status": status,
            "job": job,
            "current_service": current_service,
            "completed": len(done),
            "total": len(results) if status != "PENDING" else 0,
            "results": [r.to_dict() for r in results],
        }
        if lrd:
            d["lrd"] = lrd
        return d
