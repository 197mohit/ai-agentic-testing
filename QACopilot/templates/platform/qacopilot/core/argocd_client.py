"""
ArgoCDClient — session-authenticated ArgoCD API client for deployment verification.

Auth flow:
  POST /api/v1/session with ARGOCD_USERNAME / ARGOCD_PASSWORD → token cached for token_ttl seconds.
  Auto-refresh on 401 or TTL expiry.

Four verification checks (verify()):
  1. App healthy   — status.health.status == "Healthy"
  2. App synced    — status.sync.status == "Synced"
  3. New tag       — expected_tag (or candidates) substring in status.summary.images[]
     e.g. openstackqa-5316_3639 from Jenkins parent+docker build numbers
  4. Pods healthy  — all kind=Pod nodes in resource-tree have health.status == "Healthy"
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

import requests

from .config import load_k8s_config

logger = logging.getLogger(__name__)

# ArgoCD health/sync constants
_HEALTHY = "Healthy"
_SYNCED = "Synced"
_DEGRADED_STATES = {"Degraded", "Unknown", "Missing"}


class ArgoCDAuthError(Exception):
    """Raised when session login fails (bad credentials or unreachable server)."""


class ArgoCDAppNotFoundError(Exception):
    """Raised when the ArgoCD app name does not exist (404)."""


@dataclass
class ArgoCDHealthResult:
    app_name: str
    check_healthy: bool = False      # status.health.status == "Healthy"
    check_synced: bool = False       # status.sync.status == "Synced"
    check_tag: bool = False          # expected_tag in status.summary.images[]
    check_pods: bool = False         # all resource-tree Pods health.status == "Healthy"
    check_pod_restart: bool = True   # at least one pod created after deploy started (when checked)
    passed: bool = False             # all 4 checks True (+ pod restart when min_pod_created_after set)
    actual_images: List[str] = field(default_factory=list)
    pod_statuses: dict = field(default_factory=dict)   # {pod_name: health_status}
    raw_health: str = ""
    raw_sync: str = ""
    failure_reasons: List[str] = field(default_factory=list)


class ArgoCDClient:
    """
    Thin client over the ArgoCD REST API.

    Thread-safe for read-only verify() calls. Token is refreshed under a simple
    monotonic-clock guard — acceptable for single-threaded worker use.
    """

    def __init__(self) -> None:
        cfg = load_k8s_config()
        argocd_cfg = cfg.get("argocd") or {}
        self._base_url = (
            os.getenv("ARGOCD_URL", "").strip()
            or argocd_cfg.get("url", "").rstrip("/")
        )
        if not self._base_url:
            raise ValueError(
                "ArgoCD URL not configured. Set ARGOCD_URL env var or argocd.url in configs/k8s.yaml."
            )
        self._username = os.getenv("ARGOCD_USERNAME", "").strip()
        self._password = os.getenv("ARGOCD_PASSWORD", "").strip()
        if not self._username or not self._password:
            raise ValueError(
                "ArgoCD credentials missing. Set ARGOCD_USERNAME and ARGOCD_PASSWORD in .env."
            )
        self._token_ttl: int = int(argocd_cfg.get("token_ttl", 82800))
        self._app_name_template: str = argocd_cfg.get("app_name_template", "{env}-pg-{slug}")
        self._services_cfg: dict = cfg.get("services") or {}

        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._session = requests.Session()

    # ── public interface ──────────────────────────────────────────────────────

    def resolve_app_name(self, service: str, environment: str) -> str:
        """Compute ArgoCD app name from service + environment.

        e.g. service="insta", environment="qa8" → "qa8-pg-instaproxy"
        """
        svc_cfg = self._services_cfg.get(service) or {}
        slug = svc_cfg.get("argocd_slug") or service
        return self._app_name_template.format(env=environment, slug=slug)

    def verify(
        self,
        service: str,
        environment: str,
        expected_tag: str = "",
        expected_tag_candidates: Optional[List[str]] = None,
        min_pod_created_after: Optional[float] = None,
    ) -> ArgoCDHealthResult:
        """
        Run all four deployment checks (+ optional pod-restart confirmation) for a service.

        Args:
            service:                 Service key matching services.yaml (e.g. "insta").
            environment:             Deployment environment (e.g. "qa8").
            expected_tag:            Expected image tag substring (e.g. "feat/PG-5920").
                                     Pass "" to skip the tag check (check_tag will be True).
            expected_tag_candidates: Additional tag substrings to accept (any match → pass).
            min_pod_created_after:   Epoch seconds.  When set, at least one pod must have
                                     createdAt > this value (confirms pods actually restarted).

        Returns:
            ArgoCDHealthResult with per-check booleans and failure_reasons.
        """
        app_name = self.resolve_app_name(service, environment)
        result = ArgoCDHealthResult(app_name=app_name)

        try:
            app_data = self._get_app(app_name)
        except ArgoCDAppNotFoundError:
            result.failure_reasons.append(
                f"ArgoCD app '{app_name}' not found — check argocd_slug in configs/k8s.yaml"
            )
            return result

        status = app_data.get("status") or {}

        # Check 1 — App healthy
        health_status = (status.get("health") or {}).get("status", "")
        result.raw_health = health_status
        result.check_healthy = health_status == _HEALTHY
        if not result.check_healthy:
            result.failure_reasons.append(
                f"App health is '{health_status}' (expected '{_HEALTHY}')"
            )

        # Check 2 — App synced
        sync_status = (status.get("sync") or {}).get("status", "")
        result.raw_sync = sync_status
        result.check_synced = sync_status == _SYNCED
        if not result.check_synced:
            result.failure_reasons.append(
                f"App sync is '{sync_status}' (expected '{_SYNCED}')"
            )

        # Check 3 — Expected image tag in summary.images[]
        images: List[str] = (status.get("summary") or {}).get("images") or []
        result.actual_images = images
        if not expected_tag:
            result.check_tag = True  # skip tag check
        else:
            # Accept primary tag OR any candidate tag (fallback branch names).
            all_candidates = [expected_tag] + (expected_tag_candidates or [])
            result.check_tag = any(
                any(cand in img for img in images)
                for cand in all_candidates
            )
            if not result.check_tag:
                result.failure_reasons.append(
                    f"Expected tag '{expected_tag}' (candidates: {expected_tag_candidates}) "
                    f"not found in images: {images}"
                )

        # Check 4 — All pods healthy in resource tree (+ optional restart confirmation)
        try:
            (
                result.check_pods,
                result.check_pod_restart,
                result.pod_statuses,
                pod_failures,
            ) = self._check_pods(app_name, min_pod_created_after=min_pod_created_after)
            result.failure_reasons.extend(pod_failures)
        except Exception as exc:
            result.failure_reasons.append(f"Pod health check failed: {exc}")

        result.passed = (
            result.check_healthy
            and result.check_synced
            and result.check_tag
            and result.check_pods
            and result.check_pod_restart
        )
        return result

    # ── private helpers ───────────────────────────────────────────────────────

    def _get_token(self) -> str:
        """Return cached token, refreshing if expired or missing."""
        if self._token and time.monotonic() < self._token_expires_at:
            return self._token
        self._login()
        return self._token  # type: ignore[return-value]

    def _login(self) -> None:
        """POST /api/v1/session → cache token."""
        url = f"{self._base_url}/api/v1/session"
        try:
            resp = self._session.post(
                url,
                json={"username": self._username, "password": self._password},
                timeout=30,
            )
        except requests.RequestException as exc:
            raise ArgoCDAuthError(f"ArgoCD login failed (network): {exc}") from exc

        if resp.status_code != 200:
            raise ArgoCDAuthError(
                f"ArgoCD login failed: HTTP {resp.status_code} — {resp.text[:200]}"
            )
        token = resp.json().get("token", "")
        if not token:
            raise ArgoCDAuthError("ArgoCD login response missing 'token' field")
        self._token = token
        self._token_expires_at = time.monotonic() + self._token_ttl
        logger.debug("ArgoCD session token refreshed (TTL=%ds)", self._token_ttl)

    def _get(self, path: str) -> dict:
        """Authenticated GET with one auto-retry on 401."""
        for attempt in range(2):
            token = self._get_token()
            try:
                resp = self._session.get(
                    f"{self._base_url}{path}",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=30,
                )
            except requests.RequestException as exc:
                raise RuntimeError(f"ArgoCD GET {path} failed: {exc}") from exc

            if resp.status_code == 401 and attempt == 0:
                logger.warning("ArgoCD 401 — refreshing token and retrying")
                self._token = None
                continue
            if resp.status_code == 404:
                raise ArgoCDAppNotFoundError(path)
            if not resp.ok:
                raise RuntimeError(
                    f"ArgoCD GET {path} returned HTTP {resp.status_code}: {resp.text[:300]}"
                )
            return resp.json()

        raise ArgoCDAuthError("ArgoCD authentication failed after token refresh")

    def _get_app(self, app_name: str) -> dict:
        """GET /api/v1/applications/{app_name}"""
        return self._get(f"/api/v1/applications/{app_name}")

    def _get_resource_tree(self, app_name: str) -> dict:
        """GET /api/v1/applications/{app_name}/resource-tree"""
        return self._get(f"/api/v1/applications/{app_name}/resource-tree")

    def _check_pods(
        self,
        app_name: str,
        min_pod_created_after: Optional[float] = None,
    ) -> tuple[bool, bool, dict, list[str]]:
        """
        Check all Pod nodes in the resource tree.

        Args:
            app_name:              ArgoCD application name.
            min_pod_created_after: Epoch seconds.  When set, confirms that at least one pod
                                   has createdAt > this timestamp (i.e. pods actually restarted
                                   after the deploy was triggered, not just currently healthy
                                   from a previous deploy).

        Returns:
            (all_healthy: bool, pod_restart_confirmed: bool,
             pod_statuses: dict, failure_reasons: list[str])
        """
        tree = self._get_resource_tree(app_name)
        nodes = tree.get("nodes") or []
        pods = [n for n in nodes if n.get("kind") == "Pod"]

        if not pods:
            msg = f"No Pod nodes found in ArgoCD resource tree for '{app_name}'"
            logger.warning(msg)
            return False, False, {}, [msg]

        pod_statuses: dict = {}
        failures: list[str] = []

        for pod in pods:
            name = pod.get("name") or pod.get("uid") or "unknown"
            health = (pod.get("health") or {}).get("status", "Unknown")
            pod_statuses[name] = health
            if health != _HEALTHY:
                failures.append(f"Pod '{name}' health is '{health}' (expected '{_HEALTHY}')")

        all_healthy = len(failures) == 0

        # Pod restart confirmation: at least one pod must have createdAt after deploy started.
        pod_restart_confirmed = True
        if min_pod_created_after is not None:
            newest_pod_ts: Optional[float] = None
            for pod in pods:
                created_raw = pod.get("createdAt", "")
                if created_raw:
                    try:
                        dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                        ts = dt.timestamp()
                        if newest_pod_ts is None or ts > newest_pod_ts:
                            newest_pod_ts = ts
                    except ValueError:
                        pass  # malformed timestamp — skip

            if newest_pod_ts is None:
                # createdAt not available in this ArgoCD version — skip gracefully
                logger.debug(
                    "[%s] pod restart check skipped — createdAt not available in resource tree",
                    app_name,
                )
            elif newest_pod_ts <= min_pod_created_after:
                pod_restart_confirmed = False
                deploy_dt = datetime.fromtimestamp(min_pod_created_after, tz=timezone.utc)
                newest_dt = datetime.fromtimestamp(newest_pod_ts, tz=timezone.utc)
                failures.append(
                    f"No new pods detected after deploy started "
                    f"(deploy_started={deploy_dt.strftime('%H:%M:%SZ')}, "
                    f"newest_pod={newest_dt.strftime('%H:%M:%SZ')}) "
                    f"— pods may not have restarted yet"
                )

        return all_healthy, pod_restart_confirmed, pod_statuses, failures
