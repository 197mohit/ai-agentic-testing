"""
Jenkins REST API client.

Wraps the Jenkins HTTP API into typed Python methods that the agent
calls as tools. Each method returns a plain dict / str so the agent
can serialize it back to the LLM.

Supports folder-based job paths like "Preprod-BnR/Deploy-theia-service-e2e".
"""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from config import JenkinsConfig

logger = logging.getLogger(__name__)


class JenkinsClient:
    def __init__(self, cfg: JenkinsConfig):
        self.base = cfg.url.rstrip("/")
        self.auth = (cfg.user, cfg.api_token)
        self.session = requests.Session()
        self.session.auth = self.auth
        self.session.headers.update({"Accept": "application/json"})

        retry = Retry(total=3, backoff_factor=1, status_forcelist=[502, 503, 504])
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    @staticmethod
    def _job_path(job_name: str) -> str:
        """
        Convert a human-readable job path into a Jenkins API path.

        "Preprod-BnR/Deploy-theia-service-e2e"
        becomes "job/Preprod-BnR/job/Deploy-theia-service-e2e"
        """
        return "/".join(f"job/{segment}" for segment in job_name.split("/"))

    # ── read operations ──────────────────────────────────────────

    def list_jobs(self, folder: str | None = None, recursive: bool = True) -> list[dict]:
        """
        Return jobs with name, color, and latest build info.

        When recursive is True, jobs inside folders are flattened into
        the list with their full path (e.g. "FolderA/my-job").
        """
        if folder:
            url = f"{self.base}/{self._job_path(folder)}/api/json"
        else:
            url = f"{self.base}/api/json"

        params = {"tree": "jobs[name,color,url,lastBuild[number,result,timestamp]]"}
        resp = self.session.get(url, params=params, timeout=30)
        resp.raise_for_status()
        raw_jobs = resp.json().get("jobs", [])

        if not recursive:
            return raw_jobs

        result = []
        for job in raw_jobs:
            job_class = job.get("_class", "")
            name = job.get("name", "")
            full_path = f"{folder}/{name}" if folder else name

            if "folder" in job_class.lower():
                result.append({
                    "name": full_path,
                    "type": "folder",
                    "color": job.get("color"),
                })
                try:
                    result.extend(self.list_jobs(folder=full_path, recursive=True))
                except Exception as exc:
                    logger.warning("Failed to list jobs in folder '%s': %s", full_path, exc)
            else:
                result.append({
                    "name": full_path,
                    "color": job.get("color"),
                    "url": job.get("url"),
                    "lastBuild": job.get("lastBuild"),
                })
        return result

    def get_job_info(self, job_name: str) -> dict:
        """Return detailed information about a single job (supports folder paths)."""
        url = f"{self.base}/{self._job_path(job_name)}/api/json"
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return {
            "name": job_name,
            "fullName": data.get("fullName", job_name),
            "url": data.get("url"),
            "buildable": data.get("buildable"),
            "inQueue": data.get("inQueue"),
            "lastBuild": data.get("lastBuild"),
            "lastSuccessfulBuild": data.get("lastSuccessfulBuild"),
            "lastFailedBuild": data.get("lastFailedBuild"),
            "healthReport": data.get("healthReport"),
        }

    def get_job_parameters(self, job_name: str) -> list[dict]:
        """
        Return the parameter definitions for a job — name, type, default
        value, choices, and description. Cascade/reactive parameters are
        flagged so the agent knows to auto-derive them.
        """
        url = f"{self.base}/{self._job_path(job_name)}/api/json"
        params = {
            "tree": "property[parameterDefinitions[name,type,defaultParameterValue[value],description,choices]]"
        }
        resp = self.session.get(url, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        result = []
        for prop in data.get("property", []):
            for pdef in prop.get("parameterDefinitions", []):
                ptype = pdef.get("type", "")
                is_reactive = "cascade" in ptype.lower() or "active" in ptype.lower()
                entry = {
                    "name": pdef.get("name"),
                    "type": ptype.replace("ParameterDefinition", ""),
                    "default": pdef.get("defaultParameterValue", {}).get("value"),
                    "description": pdef.get("description", ""),
                }
                choices = pdef.get("choices", [])
                if choices:
                    entry["choices"] = choices
                if is_reactive:
                    entry["reactive"] = True
                result.append(entry)
        return result

    def get_build_status(self, job_name: str, build_number: int) -> dict:
        """Return result, duration, and URL for a specific build (supports folder paths)."""
        url = f"{self.base}/{self._job_path(job_name)}/{build_number}/api/json"
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return {
            "job": job_name,
            "number": data.get("number"),
            "result": data.get("result"),
            "building": data.get("building"),
            "duration_ms": data.get("duration"),
            "url": data.get("url"),
            "timestamp": data.get("timestamp"),
        }

    def get_console_log(self, job_name: str, build_number: int, tail: int = 3000) -> str:
        """
        Return the console output for a build (supports folder paths).

        Only the last `tail` characters are returned so the text fits
        inside the LLM context window.
        """
        url = f"{self.base}/{self._job_path(job_name)}/{build_number}/consoleText"
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        text = resp.text
        if len(text) > tail:
            text = f"…(truncated, showing last {tail} chars)…\n" + text[-tail:]
        return text

    def get_build_params(self, job_name: str, build_number: int) -> dict:
        """Return the parameters and triggering user for a specific build."""
        url = f"{self.base}/{self._job_path(job_name)}/{build_number}/api/json"
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        params = {}
        triggered_by: dict[str, str] = {}
        for action in data.get("actions", []):
            if not action:
                continue
            action_class = action.get("_class", "")
            if action_class == "hudson.model.ParametersAction":
                for p in action.get("parameters", []):
                    params[p.get("name", "")] = p.get("value", "")
            elif action_class == "hudson.model.CauseAction":
                for cause in action.get("causes", []):
                    if cause.get("userName"):
                        triggered_by = {
                            "user": cause.get("userName", ""),
                            "userId": cause.get("userId", ""),
                        }
                        break
                    elif cause.get("shortDescription"):
                        triggered_by = {"description": cause["shortDescription"]}
                        break
        result: dict = {
            "job": job_name,
            "build": data.get("number"),
            "result": data.get("result"),
            "timestamp": data.get("timestamp"),
            "params": params,
        }
        if triggered_by:
            result["triggered_by"] = triggered_by
        return result

    def find_builds_by_param(
        self, job_name: str, param_name: str, param_value: str,
        max_builds: int = 100, max_matches: int = 5,
    ) -> list[dict]:
        """
        Search recent builds for ones where a parameter matches a value.
        Useful for questions like "which branch was deployed to QA12?"

        Scans up to max_builds and stops after finding max_matches results.
        Uses a thread pool to fetch build details in parallel for speed.
        """
        path = self._job_path(job_name)
        url = f"{self.base}/{path}/api/json"
        resp = self.session.get(
            url,
            params={"tree": f"builds[number,result,timestamp]{{0,{max_builds}}}"},
            timeout=30,
        )
        resp.raise_for_status()
        builds = resp.json().get("builds", [])

        target = param_value.lower()
        matches: list[dict] = []

        with ThreadPoolExecutor(max_workers=8) as pool:
            future_to_num = {
                pool.submit(self.get_build_params, job_name, b["number"]): b["number"]
                for b in builds
            }
            for future in as_completed(future_to_num):
                try:
                    detail = future.result()
                except Exception as exc:
                    logger.warning("Failed to fetch build #%d: %s", future_to_num[future], exc)
                    continue
                if detail["params"].get(param_name, "").lower() == target:
                    matches.append(detail)
                    if len(matches) >= max_matches:
                        break

        matches.sort(key=lambda d: d.get("build", 0), reverse=True)
        return matches

    def get_queue_info(self) -> list[dict]:
        """Return items currently waiting in the build queue."""
        url = f"{self.base}/queue/api/json"
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        items = resp.json().get("items", [])
        return [
            {
                "id": item.get("id"),
                "task": item.get("task", {}).get("name"),
                "why": item.get("why"),
                "inQueueSince": item.get("inQueueSince"),
            }
            for item in items
        ]

    # ── write operations ─────────────────────────────────────────

    def trigger_build(self, job_name: str, params: dict | None = None) -> dict:
        """
        Queue a new build for the given job (supports folder paths).
        """
        job_path = self._job_path(job_name)
        if params:
            url = f"{self.base}/{job_path}/buildWithParameters"
            resp = self.session.post(url, params=params, timeout=15)
        else:
            url = f"{self.base}/{job_path}/build"
            resp = self.session.post(url, timeout=15)
        resp.raise_for_status()
        queue_url = resp.headers.get("Location", "")
        return {
            "status": "queued",
            "job": job_name,
            "params": params or {},
            "queue_url": queue_url,
        }

    def abort_build(self, job_name: str, build_number: int) -> dict:
        """Stop a running build (supports folder paths)."""
        url = f"{self.base}/{self._job_path(job_name)}/{build_number}/stop"
        resp = self.session.post(url, timeout=15)
        resp.raise_for_status()
        return {"status": "abort_requested", "job": job_name, "build": build_number}

    # ── build monitoring ─────────────────────────────────────────

    def wait_for_queue(self, queue_url: str, timeout: int = 300, poll_interval: int = 5) -> int:
        """
        Poll a Jenkins queue item until it starts executing.
        Returns the build number once assigned.
        """
        if not queue_url:
            raise ValueError("No queue URL provided — cannot track build")
        api_url = queue_url.rstrip("/") + "/api/json"
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                resp = self.session.get(api_url, timeout=30)
                resp.raise_for_status()
                data = resp.json()
                if data.get("cancelled"):
                    raise RuntimeError("Queue item was cancelled by Jenkins")
                executable = data.get("executable")
                if executable and "number" in executable:
                    return executable["number"]
            except requests.RequestException as exc:
                logger.warning("Queue poll error (will retry): %s", exc)
            time.sleep(poll_interval)
        raise TimeoutError(f"Build did not leave queue within {timeout}s")

    def wait_for_build(
        self, job_name: str, build_number: int,
        timeout: int = 1800, poll_interval: int = 15,
    ) -> dict:
        """
        Poll a build until it finishes (building=False).
        Returns the final build status dict.
        Default timeout is 30 minutes.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                status = self.get_build_status(job_name, build_number)
                if not status.get("building", True):
                    return status
            except requests.RequestException as exc:
                logger.warning("Build poll error for %s #%d (will retry): %s", job_name, build_number, exc)
            time.sleep(poll_interval)
        raise TimeoutError(f"{job_name} #{build_number} did not complete within {timeout}s")

    def find_docker_deploy_sub_build(
        self,
        job_name: str,
        build_number: int,
        hint: str = "Build-And-Deploy-Docker",
        parent_build: int | None = None,
    ) -> int | None:
        """
        Locate the docker image push sub-build under a pipeline deploy job.

        Tries Jenkins subBuilds API first, then parses parent console for
        instaproxy:profile-parent_docker when parent_build is known.
        """
        hint_lower = hint.lower()
        path = self._job_path(job_name)
        url = f"{self.base}/{path}/{build_number}/api/json"

        for tree in (
            "subBuilds[buildNumber,jobName,name,result]",
            "actions[subBuilds[buildNumber,jobName,name,result]]",
        ):
            try:
                resp = self.session.get(url, params={"tree": tree}, timeout=30)
                if not resp.ok:
                    continue
                data = resp.json()
                sub_builds: list[dict] = list(data.get("subBuilds") or [])
                for action in data.get("actions") or []:
                    if action and action.get("subBuilds"):
                        sub_builds.extend(action["subBuilds"])
                for sub in sub_builds:
                    job_label = " ".join(
                        str(sub.get(k) or "")
                        for k in ("jobName", "name", "displayName")
                    ).lower()
                    if hint_lower in job_label:
                        num = sub.get("buildNumber")
                        if num is not None:
                            logger.info(
                                "Docker sub-build for %s #%s: %s #%s",
                                job_name, build_number, sub.get("jobName") or sub.get("name"), num,
                            )
                            return int(num)
            except requests.RequestException as exc:
                logger.debug("subBuilds lookup failed (%s): %s", tree, exc)

        parsed = self.extract_instaproxy_image_tag_from_console(
            job_name, build_number, parent_build=parent_build,
        )
        if parsed:
            return parsed.get("docker_build_number")
        return None

    def extract_instaproxy_image_tag_from_console(
        self,
        job_name: str,
        build_number: int,
        parent_build: int | None = None,
        tail: int = 80000,
    ) -> dict[str, Any] | None:
        """Parse instaproxy:profile-parent_docker from deploy job console."""
        try:
            text = self.get_console_log(job_name, build_number, tail=tail)
        except requests.RequestException as exc:
            logger.debug("Console parse skipped for %s #%s: %s", job_name, build_number, exc)
            return None

        patterns = [r"instaproxy:([a-zA-Z0-9]+)-(\d+)_(\d+)"]
        if parent_build is not None:
            patterns.append(rf"instaproxy:([a-zA-Z0-9]+)-{parent_build}_(\d+)")

        for pattern in patterns:
            matches = list(re.finditer(pattern, text, re.IGNORECASE))
            if not matches:
                continue
            m = matches[-1]
            if parent_build is not None and len(m.groups()) == 2:
                profile, docker = m.group(1), int(m.group(2))
                parent = int(parent_build)
            else:
                profile, parent, docker = m.group(1), int(m.group(2)), int(m.group(3))
            tag = f"{profile}-{parent}_{docker}"
            logger.info(
                "Image tag from console %s #%s: %s",
                job_name, build_number, tag,
            )
            return {
                "profile": profile,
                "jenkins_build_number": parent,
                "docker_build_number": docker,
                "expected_image_tag": tag,
            }
        return None

    def trigger_and_wait(
        self, job_name: str, params: dict | None = None,
        queue_timeout: int = 300, build_timeout: int = 1800,
        poll_interval: int = 15,
    ) -> dict:
        """
        Trigger a build, wait for it to leave the queue, then wait for
        it to complete. Returns the final build status with the build number.
        """
        trigger_result = self.trigger_build(job_name, params)
        queue_url = trigger_result.get("queue_url", "")
        build_number = self.wait_for_queue(queue_url, timeout=queue_timeout)
        logger.info("%s started as build #%d", job_name, build_number)
        status = self.wait_for_build(job_name, build_number, timeout=build_timeout, poll_interval=poll_interval)
        return status

    # ── connectivity check ───────────────────────────────────────

    def ping(self) -> bool:
        """Return True if Jenkins is reachable and credentials are valid."""
        try:
            resp = self.session.get(f"{self.base}/api/json", timeout=30)
            return resp.status_code == 200
        except requests.RequestException:
            return False
