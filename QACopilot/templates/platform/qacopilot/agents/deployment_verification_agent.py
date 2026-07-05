"""
DeploymentVerificationAgent — retries ArgoCD 4-check verification for one or more services.

Per service, runs up to max_retries attempts with retry_interval sleep between each.
All services are verified in parallel (ThreadPoolExecutor). Overall result is PASS only
when every service passes all four checks.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import List

from ..core.argocd_client import ArgoCDClient, ArgoCDHealthResult
from ..core.config import load_k8s_config

logger = logging.getLogger(__name__)


@dataclass
class ServiceVerifySpec:
    service: str                   # services.yaml key, e.g. "insta"
    environment: str               # e.g. "qa8"
    expected_tag: str              # e.g. "feat/PG-5920"; pass "" to skip tag check
    expected_tag_candidates: List[str] = field(default_factory=list)
    skip_tag_check: bool = False   # True for Node.js / non-Docker services (no ECR tag)
    min_pod_created_after: float = 0.0  # epoch seconds; when > 0, confirm pods restarted after this time


@dataclass
class VerificationResult:
    overall_passed: bool
    per_service: dict          # service → ArgoCDHealthResult
    failure_reasons: List[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0


class DeploymentVerificationAgent:

    def __init__(self) -> None:
        cfg = load_k8s_config()
        v = cfg.get("verification") or {}
        self._max_retries: int = int(v.get("max_retries", 20))
        self._retry_interval: int = int(v.get("retry_interval", 30))

    def verify(self, specs: List[ServiceVerifySpec]) -> VerificationResult:
        """
        Verify all services in parallel.

        Each service is independently retried up to max_retries times.
        Returns overall PASS only when every service passes.
        """
        start = time.monotonic()
        per_service: dict = {}
        all_failures: list[str] = []

        with ThreadPoolExecutor(max_workers=min(len(specs), 4)) as pool:
            futures = {
                pool.submit(self._verify_one, spec): spec
                for spec in specs
            }
            for future in as_completed(futures):
                spec = futures[future]
                try:
                    result: ArgoCDHealthResult = future.result()
                    per_service[spec.service] = result
                    if not result.passed:
                        all_failures.extend(
                            f"[{spec.service}] {r}" for r in result.failure_reasons
                        )
                except Exception as exc:
                    logger.error(
                        "Verification thread crashed for service '%s': %s",
                        spec.service, exc, exc_info=True,
                    )
                    from ..core.argocd_client import ArgoCDHealthResult as _R
                    failed = _R(app_name=spec.service, failure_reasons=[str(exc)])
                    per_service[spec.service] = failed
                    all_failures.append(f"[{spec.service}] thread error: {exc}")

        overall_passed = all(r.passed for r in per_service.values())
        elapsed = time.monotonic() - start

        level = logging.INFO if overall_passed else logging.WARNING
        logger.log(
            level,
            "Deployment verification %s — %d/%d services passed (%.1fs)",
            "PASSED" if overall_passed else "FAILED",
            sum(1 for r in per_service.values() if r.passed),
            len(per_service),
            elapsed,
        )

        return VerificationResult(
            overall_passed=overall_passed,
            per_service=per_service,
            failure_reasons=all_failures,
            elapsed_seconds=elapsed,
        )

    # ── private ───────────────────────────────────────────────────────────────

    def _verify_one(self, spec: ServiceVerifySpec) -> ArgoCDHealthResult:
        """Retry ArgoCD verify for a single service until pass or max_retries exhausted."""
        client = ArgoCDClient()
        last_result: ArgoCDHealthResult | None = None

        # For Node.js / non-Docker services skip the image tag check.
        effective_tag = "" if spec.skip_tag_check else spec.expected_tag
        effective_candidates = [] if spec.skip_tag_check else spec.expected_tag_candidates

        for attempt in range(1, self._max_retries + 1):
            result = client.verify(
                service=spec.service,
                environment=spec.environment,
                expected_tag=effective_tag,
                expected_tag_candidates=effective_candidates,
                min_pod_created_after=spec.min_pod_created_after if spec.min_pod_created_after else None,
            )

            if result.passed:
                logger.info(
                    "[%s/%s] ArgoCD verification PASSED on attempt %d/%d",
                    spec.service, result.app_name, attempt, self._max_retries,
                )
                return result

            logger.info(
                "[%s/%s] attempt %d/%d — health=%s sync=%s tag=%s pods=%s restart=%s — retrying in %ds",
                spec.service, result.app_name,
                attempt, self._max_retries,
                "✓" if result.check_healthy else "✗",
                "✓" if result.check_synced else "✗",
                "✓" if result.check_tag else "✗",
                "✓" if result.check_pods else "✗",
                "✓" if result.check_pod_restart else "✗",
                self._retry_interval,
            )
            if result.failure_reasons:
                for reason in result.failure_reasons:
                    logger.debug("  → %s", reason)

            last_result = result

            if attempt < self._max_retries:
                time.sleep(self._retry_interval)

        logger.warning(
            "[%s] ArgoCD verification FAILED after %d attempts",
            spec.service, self._max_retries,
        )
        return last_result  # type: ignore[return-value]
