"""
JenkinsMCPClient — adapter over JenkinMCP's PipelineManager.

Resolves JenkinMCP's location dynamically, loads credentials from JenkinMCP's
own .env file, and delegates all Jenkins execution to PipelineManager.

Does NOT reimplement Jenkins logic — every deploy/test call goes through
JenkinMCP's existing PipelineManager, JenkinsClient, and CascadeRules.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import sys
import types
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_AGENT_DIR: Optional[Path] = None


def _get_agent_dir() -> Path:
    """Locate JenkinMCP's jenkins-agent/ directory and add it to sys.path once."""
    global _AGENT_DIR
    if _AGENT_DIR is not None:
        return _AGENT_DIR

    from ...core.config import get_platform_root, load_jenkins_config

    root_str = os.getenv("JENKINSMCP_ROOT", "").strip()
    if root_str:
        root = Path(root_str).expanduser().resolve()
    else:
        cfg = load_jenkins_config()
        raw = (cfg.get("jenkinsmcp") or {}).get("root", "").strip()
        if raw:
            root = Path(raw).expanduser().resolve()
        else:
            # Auto-detect: QACopilot and JenkinMCP sit side-by-side
            root = (get_platform_root().parent / "JenkinMCP").resolve()

    agent_dir = root / "jenkins-agent"
    if not agent_dir.is_dir():
        raise FileNotFoundError(
            f"JenkinMCP jenkins-agent/ not found at {agent_dir}. "
            "Set JENKINSMCP_ROOT env var or jenkinsmcp.root in configs/jenkins.yaml."
        )

    if str(agent_dir) not in sys.path:
        sys.path.insert(0, str(agent_dir))
        logger.debug("Added JenkinMCP to sys.path: %s", agent_dir)

    _AGENT_DIR = agent_dir
    return agent_dir


def _load_jmcp_module(name: str, agent_dir: Path) -> types.ModuleType:
    """
    Load a JenkinMCP module with a collision-safe sys.modules key (_jmcp_<name>).

    JenkinMCP modules import from each other with bare names, so we register
    each one under both its bare name and a prefixed name. Bare-name entries are
    only created the first time — they will not overwrite previously loaded modules.
    """
    prefixed = f"_jmcp_{name}"
    if prefixed in sys.modules:
        return sys.modules[prefixed]

    path = agent_dir / f"{name}.py"
    if not path.exists():
        raise ImportError(f"JenkinMCP module not found: {path}")

    spec = importlib.util.spec_from_file_location(prefixed, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[prefixed] = mod
    # Also register under the bare name so internal JenkinMCP imports resolve
    if name not in sys.modules:
        sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _read_jmcp_env(agent_dir: Path) -> Dict[str, str]:
    """Read JenkinMCP's .env without modifying os.environ.

    Tries agent_dir/.env first (JenkinMCP/jenkins-agent/.env),
    then falls back to agent_dir.parent/.env (JenkinMCP/.env).
    """
    env_path = agent_dir / ".env"
    if not env_path.exists():
        env_path = agent_dir.parent / ".env"
    if not env_path.exists():
        raise FileNotFoundError(
            f"JenkinMCP .env not found. "
            "JenkinMCP credentials (JENKINS_URL, JENKINS_USER, JENKINS_API_TOKEN) "
            "must be set in JenkinMCP/jenkins-agent/.env or JenkinMCP/.env."
        )
    try:
        from dotenv import dotenv_values
        return {k: v for k, v in dotenv_values(str(env_path)).items() if v is not None}
    except ImportError:
        # fallback: manual parse
        creds: Dict[str, str] = {}
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                creds[k.strip()] = v.strip().strip('"').strip("'")
        return creds


class JenkinsMCPClient:
    """
    Thin adapter over JenkinMCP's PipelineManager.

    Usage:
        client = JenkinsMCPClient()
        run_id = client.deploy_and_test(
            service="theia",
            environment="qa12",
            service_branch="RU_2_Feb_2026",
            automation_branch="PG-2157-branch",
            suite_xml="temp/PG-2157.xml",
        )
        # poll
        status = client.get_pipeline_status(run_id)
    """

    def __init__(self) -> None:
        agent_dir = _get_agent_dir()
        creds = _read_jmcp_env(agent_dir)

        # Load JenkinMCP modules (sys.path already has agent_dir)
        _load_jmcp_module("config", agent_dir)
        _load_jmcp_module("jenkins_client", agent_dir)
        _load_jmcp_module("cascade_rules", agent_dir)
        _load_jmcp_module("store", agent_dir)
        _load_jmcp_module("regression", agent_dir)
        _load_jmcp_module("pipeline", agent_dir)
        _load_jmcp_module("service_registry", agent_dir)

        jmcp_config = sys.modules["_jmcp_config"]
        jmcp_service_registry = sys.modules["_jmcp_service_registry"]
        jmcp_jenkins_client = sys.modules["_jmcp_jenkins_client"]
        jmcp_cascade_rules = sys.modules["_jmcp_cascade_rules"]
        jmcp_store = sys.modules["_jmcp_store"]
        jmcp_pipeline = sys.modules["_jmcp_pipeline"]

        jenkins_url = creds.get("JENKINS_URL", "").strip()
        jenkins_user = creds.get("JENKINS_USER", "").strip()
        jenkins_token = creds.get("JENKINS_API_TOKEN", "").strip()

        if not all([jenkins_url, jenkins_user, jenkins_token]):
            missing = [k for k, v in {
                "JENKINS_URL": jenkins_url,
                "JENKINS_USER": jenkins_user,
                "JENKINS_API_TOKEN": jenkins_token,
            }.items() if not v]
            raise ValueError(
                f"JenkinMCP .env is missing required keys: {missing}"
            )

        # Instantiate JenkinMCP objects directly — no env var manipulation needed
        jenkins_cfg = jmcp_config.JenkinsConfig(
            url=jenkins_url,
            user=jenkins_user,
            api_token=jenkins_token,
        )
        cascade = jmcp_cascade_rules.build_cascade_rules(
            creds.get("AWS_ACCOUNT_ID", "")
        )

        from ...core.config import load_jenkins_config
        jcfg = load_jenkins_config()
        jenkins_section = jcfg.get("jenkins") or {}

        self._test_job: str = jenkins_section.get("test_job", "pgp-ondemand-regression")
        self._deploy_timeout: int = int(jenkins_section.get("deploy_timeout", 1800))
        self._suite_timeout: int = int(jenkins_section.get("suite_timeout", 3600))
        self._queue_timeout: int = int(jenkins_section.get("queue_timeout", 300))

        # test_job is a services.json key; Jenkins job path comes from deploy_job
        svc = jmcp_service_registry.lookup_service({"service_name": self._test_job})
        if "error" not in svc:
            self._resolved_test_job: str = svc.get("deploy_job", self._test_job)
            self._test_env_param: str = svc.get("env_param", "environment")
            self._test_branch_param: str = svc.get("branch_param") or "BRANCH"
        else:
            self._resolved_test_job = self._test_job
            self._test_env_param = "environment"
            self._test_branch_param = "BRANCH"

        self._jenkins = jmcp_jenkins_client.JenkinsClient(jenkins_cfg)
        store = jmcp_store.RunStore(agent_dir / "runs.db")
        self._pipeline = jmcp_pipeline.PipelineManager(self._jenkins, cascade, store)

    def deploy_and_test(
        self,
        service: str,
        environment: str,
        service_branch: str,
        automation_branch: str,
        suite_xml: str,
        java_version: Optional[int] = None,
        tomcat_version: Optional[int] = None,
        jira_id: str = "",
    ) -> str:
        """
        Start a targeted deploy → test pipeline in JenkinMCP.

        java_version is passed so _deploy_one() selects the correct Jenkins job
        (version-specific job if configured, otherwise the default deploy_job).
        tomcat_version is passed as the TomcatVersion Jenkins parameter
        (tomcat-8 | tomcat-9) so Jenkins uses the correct Tomcat runtime.

        Returns the pipeline run_id immediately — execution is non-blocking.
        Poll with get_pipeline_status(run_id) for live progress.
        """
        logger.info(
            "deploy_and_test: service=%s java=%s tomcat=%s env=%s "
            "svc_branch=%s auto_branch=%s suite=%s",
            service, java_version, tomcat_version, environment,
            service_branch, automation_branch, suite_xml,
        )
        # Build per-service stack map so _deploy_one() uses the correct
        # javaVersion + TomcatVersion for each service independently.
        service_stacks: dict = {}
        if java_version is not None or tomcat_version is not None:
            service_stacks[service] = {
                "java": java_version,
                "tomcat": tomcat_version,
            }

        result = self._pipeline.start(
            profile=environment,
            branch=service_branch,
            pre_deploy=[service],
            run_tests=True,
            test_job=self._test_job,
            test_branch=automation_branch,
            test_params={"SuiteFileName": suite_xml},
            java_version=java_version,
            tomcat_version=tomcat_version,
            service_stacks=service_stacks,
            jira_id=jira_id,
        )
        pipeline_run_id: str = result["run_id"]
        logger.info("JenkinMCP pipeline started: run_id=%s", pipeline_run_id)
        return pipeline_run_id

    def deploy_only(
        self,
        service: str,
        environment: str,
        service_branch: str,
        java_version: Optional[int] = None,
        tomcat_version: Optional[int] = None,
        jira_id: str = "",
    ) -> str:
        """
        Start a deploy-only pipeline (no regression trigger).

        Calls pipeline.start() with run_tests=False so the pipeline stops
        after the Jenkins deploy job completes. Regression is triggered
        separately by RegressionTriggerWorker after ArgoCD verification passes.

        Returns the pipeline run_id for polling via get_pipeline_status().
        """
        service_stacks: dict = {}
        if java_version is not None or tomcat_version is not None:
            service_stacks[service] = {
                "java": java_version,
                "tomcat": tomcat_version,
            }

        logger.info(
            "deploy_only: service=%s java=%s tomcat=%s env=%s branch=%s",
            service, java_version, tomcat_version, environment, service_branch,
        )
        result = self._pipeline.start(
            profile=environment,
            branch=service_branch,
            pre_deploy=[service],
            run_tests=False,
            java_version=java_version,
            tomcat_version=tomcat_version,
            service_stacks=service_stacks,
            jira_id=jira_id,
        )
        pipeline_run_id: str = result["run_id"]
        logger.info("JenkinMCP deploy-only pipeline started: run_id=%s", pipeline_run_id)
        return pipeline_run_id

    @staticmethod
    def _job_url_path(job_name: str) -> str:
        """Jenkins web UI path segment for a job (supports folder paths)."""
        return "/".join(f"job/{segment}" for segment in job_name.split("/"))

    def _find_inflight_build(
        self,
        automation_branch: str,
        suite_xml: str,
        environment: str,
        limit: int = 10,
    ) -> Optional[int]:
        """Return build_number of an already-running build with matching params, or None.

        Idempotency guard: prevents duplicate Jenkins builds when QACopilot retries
        after transient errors. If a build is currently ``building=true`` AND its
        parameters match the requested (branch, suite, environment), return that
        build_number so the caller can resume polling instead of triggering a new run.

        Uses the JenkinsClient's public ``session`` attribute (a ``requests.Session``)
        directly — this is the same pattern used by ``find_builds_by_param`` and
        ``get_queue_info`` in the upstream client. There is no public batch endpoint
        in JenkinsClient for "list builds with parameters", so we issue one
        ``?tree=...`` query here.
        """
        job_path = self._job_url_path(self._resolved_test_job)
        list_url = f"{self._jenkins.base}/{job_path}/api/json"
        tree_param = (
            f"builds[number,building,actions[parameters[name,value]]]"
            f"{{0,{limit}}}"
        )
        try:
            resp = self._jenkins.session.get(
                list_url, params={"tree": tree_param}, timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.debug("Inflight build check failed (non-fatal): %s", exc)
            return None

        expected = {
            self._test_env_param: environment,
            self._test_branch_param: automation_branch,
            "SuiteFileName": suite_xml,
        }

        for build in data.get("builds", []) or []:
            if not build.get("building"):
                continue
            params: Dict[str, Any] = {}
            for action in build.get("actions", []) or []:
                for p in action.get("parameters", []) or []:
                    name = p.get("name", "")
                    if name:
                        params[name] = p.get("value")
            if all(params.get(k) == v for k, v in expected.items()):
                return int(build.get("number"))
        return None

    def trigger_regression(
        self,
        automation_branch: str,
        suite_xml: str,
        environment: str,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> int:
        """
        Trigger on-demand regression via JenkinMCP JenkinsClient public API.

        Resolves test_job (services.json key) to the real Jenkins job path and
        uses the same parameter names as PipelineManager._phase_test().

        Idempotency: if a Jenkins build with the same (branch, suite, env) is
        already running, returns that build_number instead of triggering a new
        build. Prevents duplicate triggers on QACopilot retry / re-run.

        Uses trigger_build + wait_for_queue (not private _get/_post helpers).
        Returns the Jenkins build number once the job leaves the queue.
        """
        # Idempotency guard — reuse in-flight build if same params already running
        inflight = self._find_inflight_build(
            automation_branch=automation_branch,
            suite_xml=suite_xml,
            environment=environment,
        )
        if inflight is not None:
            logger.info(
                "Reusing in-flight regression build #%d for branch=%s suite=%s env=%s "
                "(skipped duplicate trigger)",
                inflight, automation_branch, suite_xml, environment,
            )
            return inflight

        params: Dict[str, Any] = {
            self._test_env_param: environment,
            self._test_branch_param: automation_branch,
            "SuiteFileName": suite_xml,
        }
        if extra_params:
            params.update(extra_params)

        trigger_result = self._jenkins.trigger_build(self._resolved_test_job, params)
        queue_url = (trigger_result.get("queue_url") or "").strip()
        if not queue_url:
            raise RuntimeError(
                f"Regression job '{self._resolved_test_job}' queued but Jenkins "
                "returned no queue URL"
            )

        build_number = self._jenkins.wait_for_queue(
            queue_url, timeout=self._queue_timeout
        )
        logger.info(
            "Regression job '%s' triggered: build #%d (env=%s branch=%s suite=%s)",
            self._resolved_test_job, build_number, environment,
            automation_branch, suite_xml,
        )
        return int(build_number)

    def get_build_result(
        self,
        build_number: int,
        poll_interval: int = 30,
    ) -> Dict[str, Any]:
        """
        Poll a Jenkins build until it completes.

        Uses the upstream ``JenkinsClient.get_build_status()`` public method
        (which already handles folder-path job names) instead of constructing
        URLs and calling a private ``_get`` helper that doesn't exist.

        Returns dict with keys: result, building, duration, url.
        result values: "SUCCESS", "FAILURE", "ABORTED", "UNSTABLE", or None (still running).
        Raises TimeoutError after suite_timeout seconds.
        """
        import time as _time

        deadline = _time.monotonic() + self._suite_timeout

        while _time.monotonic() < deadline:
            try:
                status = self._jenkins.get_build_status(
                    self._resolved_test_job, build_number,
                )
            except Exception as exc:
                logger.warning("Error polling build #%d: %s — retrying", build_number, exc)
                _time.sleep(poll_interval)
                continue

            # get_build_status() may return building=None when the build is queued
            # but not started; treat None as "still building" (default True).
            if not status.get("building", True):
                duration_ms = status.get("duration_ms") or status.get("duration") or 0
                logger.info(
                    "Build #%d completed: result=%s duration=%s",
                    build_number, status.get("result"), duration_ms,
                )
                return {
                    "result": status.get("result"),
                    "building": False,
                    "duration": duration_ms,
                    "url": status.get("url", ""),
                }

            elapsed = int((_time.monotonic() - (deadline - self._suite_timeout)) / 60)
            logger.debug(
                "Build #%d still running (%dm elapsed) — polling in %ds",
                build_number, elapsed, poll_interval,
            )
            _time.sleep(poll_interval)

        raise TimeoutError(
            f"Build #{build_number} did not complete within {self._suite_timeout}s"
        )

    def get_pipeline_status(self, pipeline_run_id: str) -> Dict[str, Any]:
        """Return live pipeline status snapshot from JenkinMCP's PipelineManager."""
        return self._pipeline.get_status(pipeline_run_id)

    def get_console_log(self, job: str, build_number: int, tail: int = 3000) -> str:
        """Fetch last `tail` chars of a Jenkins build console log."""
        return self._jenkins.get_console_log(job, build_number, tail=tail)

    def ping(self) -> bool:
        """Return True if Jenkins is reachable and credentials are valid."""
        return self._jenkins.ping()

    def lookup_service(self, service_name: str) -> Dict[str, Any]:
        """Resolve service name → Jenkins job mapping via JenkinMCP's ServiceRegistry."""
        _load_jmcp_module("service_registry", _get_agent_dir())
        svc_reg = sys.modules["_jmcp_service_registry"]
        return svc_reg.lookup_service({"service_name": service_name})
