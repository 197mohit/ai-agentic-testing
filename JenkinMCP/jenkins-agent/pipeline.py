"""
Pipeline orchestrator — deploy + regression + test in one workflow.

Two modes controlled by pre_deploy:
  pre_deploy given  → Deploy ONLY those services in parallel (monitored)
                      → All SUCCESS → run tests
                      → Any FAILURE → ABORT immediately, no tests run
  pre_deploy empty  → Full regression deployment (17 services, 4 phases)
                      → All SUCCESS → run tests
                      → Any FAILURE → skip tests, mark COMPLETED with warning

run_tests=False skips the final test phase in both modes.
State is persisted to RunStore (run_type="pipeline") for cross-restart recovery.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

from jenkins_client import JenkinsClient
from cascade_rules import fill_reactive_params
from service_registry import lookup_service, get_deploy_job_for_java, build_job_stacks
from regression import RegressionRunner, JobResult

logger = logging.getLogger(__name__)

_DEFAULT_TEST_JOB = "pgp-ondemand-regression"
_DEFAULT_TEST_ENV_PARAM = "environment"
_DEFAULT_TEST_BRANCH_PARAM = "BRANCH"


# ── State ─────────────────────────────────────────────────────────

@dataclass
class _PipelineState:
    run_id: str
    profile: str
    branch: str
    pre_deploy: list[str]
    run_tests: bool
    test_job: str

    test_branch: str | None = None    # None → use same as branch
    test_params: dict = field(default_factory=dict)  # extra params for test job
    jira_id: str = ""                 # Jira ticket key injected into deploy jobs that expose JIRA_ID param

    # Java + Tomcat versions for targeted pre-deploy services.
    # None → use whichever version is the Jenkins job default.
    java_version: int | None = None
    tomcat_version: int | None = None
    # Per-service stack overrides: svc_name → {"java": int, "tomcat": int}
    # Populated by JenkinsMCPClient for targeted deploys. _deploy_one() reads
    # from here first, falls back to state.java_version / state.tomcat_version.
    service_stacks: dict = field(default_factory=dict)

    status: str = "RUNNING"          # RUNNING | COMPLETED | ABORTED | ERROR
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    current_phase: str = "STARTING"

    # Phase 0 — pre-deploy (only when pre_deploy is non-empty)
    # svc → "SUCCESS" | "ERROR" (legacy) or dict with jenkins_build_number, etc.
    pre_deploy_results: dict[str, Any] = field(default_factory=dict)

    # Phase 1-4 — regression (only when pre_deploy is empty)
    regression_jobs: list[dict] = field(default_factory=list)
    regression_result: str | None = None   # SUCCESS | FAILURE

    # Phase Final — test
    test_build_number: int | None = None
    test_result: str | None = None         # SUCCESS | FAILURE | SKIPPED | ERROR
    test_url: str | None = None

    error: str | None = None
    abort_reason: str | None = None


# ── Manager ───────────────────────────────────────────────────────

class PipelineManager:
    """
    Non-blocking pipeline orchestrator.

    start() returns immediately with a run_id — server stays responsive.
    get_status() returns live progress.
    list_runs() lists all pipeline runs (in-memory + persisted).

    Each call creates an isolated execution thread — concurrent pipelines
    do not share mutable state.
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
        self._runs: dict[str, _PipelineState] = {}
        self._lock = threading.Lock()

    # ── public API ─────────────────────────────────────────────────

    def start(
        self,
        profile: str,
        branch: str,
        pre_deploy: list[str] | None = None,
        run_tests: bool = True,
        test_job: str = _DEFAULT_TEST_JOB,
        test_branch: str | None = None,
        test_params: dict | None = None,
        java_version: int | None = None,
        tomcat_version: int | None = None,
        service_stacks: dict | None = None,
        jira_id: str = "",
    ) -> dict:
        run_id = uuid.uuid4().hex[:12]
        services = [s.strip() for s in (pre_deploy or []) if s.strip()]
        state = _PipelineState(
            run_id=run_id,
            profile=profile,
            branch=branch,
            pre_deploy=services,
            run_tests=run_tests,
            test_job=test_job,
            test_branch=test_branch,
            test_params=test_params or {},
            java_version=java_version,
            tomcat_version=tomcat_version,
            service_stacks=service_stacks or {},
            jira_id=jira_id,
        )

        with self._lock:
            self._runs[run_id] = state

        if self._store:
            self._store.save(run_id, "pipeline", self._snapshot(state))

        mode = (
            f"targeted deploy [{', '.join(services)}] → test"
            if services
            else "full regression → test"
        )
        effective_test_branch = test_branch or branch
        stack_note = ""
        if java_version:
            stack_note += f" java={java_version}"
        if tomcat_version:
            stack_note += f" tomcat={tomcat_version}"

        thread = threading.Thread(
            target=self._execute,
            args=(run_id,),
            daemon=True,
            name=f"pipeline-{run_id}",
        )
        thread.start()

        return {
            "run_id": run_id,
            "status": "RUNNING",
            "mode": mode,
            "profile": profile,
            "deploy_branch": branch,
            "test_branch": effective_test_branch,
            "run_tests": run_tests,
            "java_version": java_version,
            "tomcat_version": tomcat_version,
            "message": (
                f"Pipeline started [{mode}]{stack_note} for profile={profile}, "
                f"deploy_branch={branch}, test_branch={effective_test_branch}. "
                f"Use get_pipeline_status('{run_id}') to poll live progress."
            ),
        }

    def get_status(self, run_id: str) -> dict:
        with self._lock:
            state = self._runs.get(run_id)
        if state is not None:
            return self._snapshot(state)
        if self._store:
            persisted = self._store.get(run_id)
            if persisted:
                return persisted
        return {"error": f"No pipeline run found with id '{run_id}'"}

    def list_runs(self) -> list[dict]:
        with self._lock:
            hot_ids = set(self._runs.keys())
            hot = [self._snapshot(s) for s in self._runs.values()]
        if self._store:
            cold = [
                r for r in self._store.list_recent("pipeline")
                if r.get("run_id") not in hot_ids
            ]
            return hot + cold
        return hot

    # ── internals ──────────────────────────────────────────────────

    def _snapshot(self, state: _PipelineState) -> dict[str, Any]:
        elapsed = (state.finished_at or time.time()) - state.started_at
        snap: dict[str, Any] = {
            "run_id": state.run_id,
            "type": "pipeline",
            "status": state.status,
            "profile": state.profile,
            "branch": state.branch,
            "pre_deploy": state.pre_deploy,
            "run_tests": state.run_tests,
            "test_job": state.test_job,
            "deploy_branch": state.branch,
            "test_branch": state.test_branch or state.branch,
            "current_phase": state.current_phase,
            "elapsed_minutes": round(elapsed / 60, 1),
            "started_at": state.started_at,
            "java_version": state.java_version,
            "tomcat_version": state.tomcat_version,
        }
        if state.pre_deploy:
            snap["pre_deploy_results"] = state.pre_deploy_results
        if state.regression_jobs:
            snap["regression_jobs_completed"] = len(state.regression_jobs)
            snap["regression_jobs"] = state.regression_jobs
        if state.regression_result:
            snap["regression_result"] = state.regression_result
        if state.run_tests:
            snap["test_result"] = state.test_result
            if state.test_build_number:
                snap["test_build_number"] = state.test_build_number
            if state.test_url:
                snap["test_url"] = state.test_url
        if state.finished_at:
            snap["finished_at"] = state.finished_at
        if state.abort_reason:
            snap["abort_reason"] = state.abort_reason
        if state.error:
            snap["error"] = state.error
        return snap

    def _persist(self, state: _PipelineState) -> None:
        if self._store:
            with self._lock:
                snap = self._snapshot(state)
            self._store.save(state.run_id, "pipeline", snap)

    def _execute(self, run_id: str) -> None:
        """Runs in background thread. Fully isolated per run."""
        with self._lock:
            state = self._runs[run_id]
        try:
            if state.pre_deploy:
                # Mode A: targeted deploy → test
                self._phase_pre_deploy(state)
                if state.status == "ABORTED":
                    return
            else:
                # Mode B: full regression → test (if regression succeeded)
                self._phase_regression(state)
                if state.regression_result != "SUCCESS":
                    with self._lock:
                        state.current_phase = "DONE"
                        state.status = "COMPLETED"
                        state.finished_at = time.time()
                        if state.run_tests:
                            state.test_result = "SKIPPED"
                    self._persist(state)
                    logger.warning(
                        "Pipeline %s: regression had failures — tests skipped", run_id
                    )
                    return

            if state.run_tests:
                self._phase_test(state)

            with self._lock:
                state.status = "COMPLETED"
                state.current_phase = "DONE"
                state.finished_at = time.time()
            self._persist(state)

        except Exception as exc:
            logger.error("Pipeline %s crashed: %s", run_id, exc, exc_info=True)
            with self._lock:
                state.status = "ERROR"
                state.finished_at = time.time()
                state.error = str(exc)
            self._persist(state)

    # ── Phase 0: Pre-deploy ────────────────────────────────────────

    def _phase_pre_deploy(self, state: _PipelineState) -> None:
        """Deploy specified services in parallel. Any failure → ABORT."""
        with self._lock:
            state.current_phase = "PRE_DEPLOY"
        self._persist(state)

        logger.info(
            "=== Pipeline %s | Phase 0: Pre-Deploy [%s] java=%s tomcat=%s ===",
            state.run_id, ", ".join(state.pre_deploy),
            state.java_version, state.tomcat_version,
        )

        workers = min(len(state.pre_deploy), 6)
        failures: list[str] = []

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(self._deploy_one, svc, state): svc
                for svc in state.pre_deploy
            }
            for future in as_completed(futures):
                svc_name, result, err_msg = future.result()
                with self._lock:
                    state.pre_deploy_results[svc_name] = result
                self._persist(state)
                status = result if isinstance(result, str) else result.get("result", "UNKNOWN")
                if status != "SUCCESS":
                    detail = f"{svc_name}: {status}"
                    if err_msg:
                        detail += f" — {err_msg}"
                    failures.append(detail)
                    logger.warning("Pre-deploy FAILED: %s", detail)

        if failures:
            with self._lock:
                state.status = "ABORTED"
                state.current_phase = "ABORTED"
                state.finished_at = time.time()
                state.abort_reason = "Pre-deploy failures: " + "; ".join(failures)
            self._persist(state)
            logger.error(
                "Pipeline %s ABORTED — %s", state.run_id, state.abort_reason
            )

    def _deploy_one(
        self, svc_name: str, state: _PipelineState
    ) -> tuple[str, str | dict[str, Any], str | None]:
        """Trigger + wait for one service. Returns (svc_name, result, error_msg).

        On success, result is a dict with jenkins_build_number, docker_build_number,
        profile, expected_image_tag, and deploy job metadata for Argo CD verification.

        Java version is passed as the javaVersion Jenkins build parameter
        (Active Choices dropdown: java8 | java17 | java21).  When a service
        also has a version-specific deploy job in deploy_jobs, that job is
        preferred — but the javaVersion param is always injected regardless.
        """
        svc = lookup_service({"service_name": svc_name})
        if "error" in svc:
            return svc_name, "ERROR", svc["error"]

        env_param = svc.get("env_param", "Profile")
        branch_param = svc.get("branch_param")

        if not branch_param:
            return svc_name, "ERROR", f"No branch_param configured for '{svc_name}'"

        # Per-service stack takes priority over state-level fallbacks.
        per_svc = state.service_stacks.get(svc_name) or {}
        java_version = per_svc.get("java") if per_svc else state.java_version
        tomcat_version = per_svc.get("tomcat") if per_svc else state.tomcat_version

        # Job selection: prefer version-specific job if declared, else default.
        if java_version is not None:
            job_info = get_deploy_job_for_java({
                "service_name": svc_name,
                "java_version": java_version,
            })
            if "error" in job_info:
                return svc_name, "ERROR", job_info["error"]
            deploy_job = job_info["deploy_job"]
        else:
            deploy_job = svc.get("deploy_job")

        if not deploy_job:
            return svc_name, "ERROR", f"No deploy_job configured for '{svc_name}'"

        params = fill_reactive_params(
            {env_param: state.profile, branch_param: state.branch},
            self._cascade_rules,
        )

        # Inject javaVersion and TomcatVersion Jenkins params.
        if java_version is not None:
            params["javaVersion"] = f"java{java_version}"
        if tomcat_version is not None:
            params["TomcatVersion"] = f"tomcat-{tomcat_version}"

        # Inject JIRA_ID if the deploy job exposes that parameter — silently skip if not.
        if state.jira_id:
            try:
                import os
                jira_id_param = os.environ.get("JIRA_ID_PARAM_NAME", "JIRA_ID")
                job_param_names = {p["name"] for p in self._client.get_job_parameters(deploy_job)}
                if jira_id_param in job_param_names:
                    params[jira_id_param] = state.jira_id
                    logger.info("▶ %s: injecting %s=%s", svc_name, jira_id_param, state.jira_id)
                else:
                    logger.debug(
                        "▶ %s: deploy job has no '%s' param — skipping injection",
                        svc_name, jira_id_param,
                    )
            except Exception as exc:
                logger.warning("▶ %s: JIRA_ID probe failed (skipping): %s", svc_name, exc)

        if java_version is not None or tomcat_version is not None:
            logger.info(
                "▶ Pre-deploy: %s → %s  javaVersion=%s  TomcatVersion=%s",
                svc_name, deploy_job,
                params.get("javaVersion", "job-default"),
                params.get("TomcatVersion", "job-default"),
            )
        else:
            logger.info("▶ Pre-deploy: %s → %s", svc_name, deploy_job)

        try:
            status = self._client.trigger_and_wait(
                deploy_job, params,
                queue_timeout=300,
                build_timeout=1800,
                poll_interval=15,
            )
            result = status.get("result", "UNKNOWN")
            build_number = status.get("number")
            icon = "✓" if result == "SUCCESS" else "✗"
            logger.info("%s Pre-deploy %s → %s", icon, svc_name, result)

            if result != "SUCCESS" or build_number is None:
                return svc_name, result, None

            profile = state.profile
            try:
                bp = self._client.get_build_params(deploy_job, int(build_number))
                profile = bp.get("params", {}).get(env_param) or profile
            except Exception as exc:
                logger.warning(
                    "Could not read %s from Jenkins build #%s: %s",
                    env_param, build_number, exc,
                )

            docker_build = self._client.find_docker_deploy_sub_build(
                deploy_job,
                int(build_number),
                parent_build=int(build_number),
            )

            console_tag = self._client.extract_instaproxy_image_tag_from_console(
                deploy_job, int(build_number), parent_build=int(build_number),
            )

            deploy_meta: dict[str, Any] = {
                "result": "SUCCESS",
                "jenkins_deploy_job": deploy_job,
                "jenkins_build_number": int(build_number),
                "jenkins_build_url": status.get("url", ""),
                "docker_build_number": docker_build,
                "profile": profile,
                "service_branch": state.branch,
            }

            if console_tag:
                deploy_meta["expected_image_tag"] = console_tag["expected_image_tag"]
                deploy_meta["profile"] = console_tag.get("profile") or profile
                if console_tag.get("docker_build_number"):
                    deploy_meta["docker_build_number"] = console_tag["docker_build_number"]
            elif profile and docker_build is not None:
                deploy_meta["expected_image_tag"] = (
                    f"{profile}-{build_number}_{docker_build}"
                )

            if deploy_meta.get("expected_image_tag"):
                logger.info(
                    "Pre-deploy %s image tag: %s (jenkins #%s, docker #%s)",
                    svc_name,
                    deploy_meta["expected_image_tag"],
                    build_number,
                    deploy_meta.get("docker_build_number"),
                )

            return svc_name, deploy_meta, None
        except Exception as exc:
            return svc_name, "ERROR", str(exc)

    # ── Phase 1-4: Full regression ─────────────────────────────────

    def _phase_regression(self, state: _PipelineState) -> None:
        """Full 17-service regression deployment using RegressionRunner."""
        with self._lock:
            state.current_phase = "REGRESSION"
        self._persist(state)

        logger.info(
            "=== Pipeline %s | Phase 1-4: Full Regression Deployment ===",
            state.run_id,
        )

        def on_phase_start(phase_name: str) -> None:
            with self._lock:
                state.current_phase = f"REGRESSION:{phase_name}"

        def on_job_done(jr: JobResult) -> None:
            with self._lock:
                state.regression_jobs.append({
                    "job": jr.job,
                    "label": jr.label,
                    "result": jr.result,
                    "build_number": jr.build_number,
                })
            self._persist(state)

        # Build per-job stack map for the regression runner so each Jenkins job
        # gets the correct javaVersion + TomcatVersion params.
        # If service_stacks were passed in (QACopilot path), use those; otherwise
        # derive from services.json via build_job_stacks().
        if state.service_stacks:
            # Convert svc_name-keyed stacks to job-path-keyed stacks
            from service_registry import SERVICES, build_job_stacks as _bjs
            _all_job_stacks = _bjs()
            job_stacks = {}
            for svc_name, stack in state.service_stacks.items():
                entry = SERVICES.get(svc_name, {})
                for fld in ("deploy_job", "deploy_job_alt"):
                    jk = entry.get(fld)
                    if jk:
                        job_stacks[jk] = stack
                for jk in (entry.get("deploy_jobs") or {}).values():
                    if jk:
                        job_stacks[jk] = stack
            # Fill in any regression jobs not covered by the passed stacks
            for jk, st in _all_job_stacks.items():
                job_stacks.setdefault(jk, st)
        else:
            job_stacks = build_job_stacks()

        runner = RegressionRunner(self._client, self._cascade_rules)
        report = runner.run(
            state.profile,
            state.branch,
            on_phase_start=on_phase_start,
            on_job_start=None,
            on_job_done=on_job_done,
            job_stacks=job_stacks,
        )

        with self._lock:
            state.regression_result = report.get("overall_result", "FAILURE")
        self._persist(state)
        logger.info("Regression result: %s", state.regression_result)

    # ── Phase Final: Test execution ────────────────────────────────

    def _phase_test(self, state: _PipelineState) -> None:
        """Trigger and monitor test job."""
        with self._lock:
            state.current_phase = "TESTING"
        self._persist(state)

        logger.info(
            "=== Pipeline %s | Phase Final: Test Execution — %s ===",
            state.run_id, state.test_job,
        )

        # Resolve via services.json first, fall back to direct job name
        svc = lookup_service({"service_name": state.test_job})
        if "error" not in svc:
            test_job_path = svc.get("deploy_job", state.test_job)
            test_env_param = svc.get("env_param", _DEFAULT_TEST_ENV_PARAM)
            test_branch_param = svc.get("branch_param") or _DEFAULT_TEST_BRANCH_PARAM
        else:
            test_job_path = state.test_job
            test_env_param = _DEFAULT_TEST_ENV_PARAM
            test_branch_param = _DEFAULT_TEST_BRANCH_PARAM

        effective_test_branch = state.test_branch or state.branch
        params = {test_env_param: state.profile, test_branch_param: effective_test_branch}
        params.update(state.test_params)   # e.g. SuiteFileName from QACopilot
        logger.info("Triggering %s with %s", test_job_path, params)

        try:
            status = self._client.trigger_and_wait(
                test_job_path, params,
                queue_timeout=120,
                build_timeout=3600,
                poll_interval=30,
            )
            with self._lock:
                state.test_build_number = status.get("number")
                state.test_result = status.get("result", "UNKNOWN")
                state.test_url = status.get("url")

            icon = "✓" if state.test_result == "SUCCESS" else "✗"
            logger.info(
                "%s Test: %s #%s — %s",
                icon, state.test_job, state.test_build_number, state.test_result,
            )
        except Exception as exc:
            with self._lock:
                state.test_result = "ERROR"
                state.error = f"Test trigger failed: {exc}"
            logger.error("Test execution error for pipeline %s: %s", state.run_id, exc)

        self._persist(state)
