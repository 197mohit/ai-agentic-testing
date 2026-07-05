"""
DeploymentVerificationWorker — ArgoCD 4-check gate between deploy and regression.

Consumes: deployment_deployed
Emits:    deployment_verified   (all checks pass → RegressionTriggerWorker continues)
          deployment_verification_failed  (any check fails after retries → run stops)

Multi-service support:
  If event.payload["services_count"] > 1 this worker accumulates per-service results
  in the deployment_verification_state table.  It emits deployment_verified only when
  ALL expected services have passed, matching the ContextBarrierWorker pattern.

Multi-Jira batch support:
  If event.batch_id is set, Argo runs only after ALL batch members have deployed.
  deployment_verified is emitted for every batch member only after ALL have passed
  ArgoCD checks (regression barrier), matching ContextBarrierWorker.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict

from ..agents.deployment_verification_agent import DeploymentVerificationAgent, ServiceVerifySpec
from ..core.config import load_k8s_config
from ..core.kafka_config import get_topic
from ..core.run_state import load_artifact, save_artifact
from ..events.schema import QACopilotEvent
from ..orchestrator import state as db
from .base_worker import BaseWorker, TransientError

logger = logging.getLogger(__name__)


class DeploymentVerificationWorker(BaseWorker):

    topic_in  = get_topic("deployment_deployed")
    topic_out = get_topic("deployment_verified")
    stage_name = "verification"
    group_key  = "deployment_verification"

    def __init__(self) -> None:
        super().__init__()
        self._fired_runs: dict[str, float] = {}

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        payload = event.payload
        batch_id = event.batch_id

        if batch_id:
            if db.batch_has_deploy_failures(batch_id):
                reason = "batch deploy failed for one or more Jiras"
                self._emit_verification_failed(event, payload, reason)
                return {"skipped": True, "reason": reason}
            batch_row = db.get_batch(batch_id) or {}
            if batch_row.get("status") == "failed":
                reason = batch_row.get("error") or "batch already failed (prior verification failure)"
                self._emit_verification_failed(event, payload, reason)
                return {"skipped": True, "reason": reason}
            if not db.all_batch_deploys_ready(batch_id):
                pending = db.get_batch(batch_id) or {}
                members = pending.get("members") or []
                n_pending = sum(1 for m in members if m.get("deploy_status") == "pending")
                raise TransientError(
                    f"batch deploy barrier: {n_pending} Jira(s) still deploying"
                )

        service       = payload.get("service", event.service or "")
        environment   = payload.get("environment", "")
        expected_tag = payload.get("expected_tag", "")
        tag_candidates = payload.get("expected_tag_candidates") or []
        if expected_tag and expected_tag not in tag_candidates:
            tag_candidates = [expected_tag] + list(tag_candidates)
        elif not tag_candidates and expected_tag:
            tag_candidates = [expected_tag]
        services_count = int(payload.get("services_count", 1))

        if not service or not environment:
            raise ValueError(
                f"deployment_deployed event missing service ({service!r}) "
                f"or environment ({environment!r})"
            )

        # Load k8s config to check for verify_as (delegation) and skip_tag_check overrides.
        k8s_cfg = load_k8s_config()
        svc_k8s = (k8s_cfg.get("services") or {}).get(service) or {}
        verify_as: list[str] = svc_k8s.get("verify_as") or []
        skip_tag: bool = bool(svc_k8s.get("skip_tag_check", False))

        # primary_tag is the first (preferred) candidate; tag_candidates was already
        # built from payload["expected_tag_candidates"] + expected_tag at lines above.
        # DO NOT overwrite tag_candidates here — multi-candidate support must be preserved.
        primary_tag = tag_candidates[0] if tag_candidates else expected_tag

        if verify_as:
            # Service has no dedicated ArgoCD app — check the delegated apps instead.
            # e.g. checkoutjs deploys restart merchantpgpui + theia pods.
            # Tag check is always skipped for delegated services (Node.js / no ECR tag).
            logger.info(
                "[%s] Starting ArgoCD verification: service=%s delegates to %s env=%s "
                "(tag check skipped)",
                event.run_id[:8], service, verify_as, environment,
            )
            specs = [
                ServiceVerifySpec(
                    service=svc,
                    environment=environment,
                    expected_tag="",
                    expected_tag_candidates=[],
                    skip_tag_check=True,
                )
                for svc in verify_as
            ]
            result_service_key = verify_as[0]
        else:
            logger.info(
                "[%s] Starting ArgoCD verification: service=%s env=%s tag=%s",
                event.run_id[:8], service, environment, expected_tag or "(any)",
            )
            specs = [
                ServiceVerifySpec(
                    service=service,
                    environment=environment,
                    expected_tag=primary_tag,
                    expected_tag_candidates=tag_candidates,
                    skip_tag_check=skip_tag,
                )
            ]
            result_service_key = service

        try:
            verification = DeploymentVerificationAgent().verify(specs)
        except Exception as exc:
            # Transient — ArgoCD network error etc.  Retry via Kafka retry mechanism.
            raise TransientError(f"ArgoCD client error: {exc}") from exc

        # Persist per-service results — persist ALL verified services (not just the
        # first delegate). When `verify_as` delegates to multiple ArgoCD apps (e.g.
        # checkoutjs → merchant-pgpui + theia), we need every row in the DB so the
        # UI / artifact reflects the full picture instead of dropping subsequent
        # delegates on the floor.
        persisted_services: list[str] = []
        for svc_key, svc_res in verification.per_service.items():
            row: Dict[str, Any] = {
                "argocd_app": svc_res.app_name,
                # Delegated services skip the tag check — clear expected_tag for them
                # so DB / artifact don't mislead UI with an inapplicable tag.
                "expected_tag": "" if verify_as else expected_tag,
                "check_healthy": svc_res.check_healthy,
                "check_synced": svc_res.check_synced,
                "check_tag": svc_res.check_tag,
                "check_pods": svc_res.check_pods,
                "passed": svc_res.passed,
                "failure_reasons": svc_res.failure_reasons,
                "actual_images": svc_res.actual_images,
                "pod_statuses": svc_res.pod_statuses,
                "raw_health": svc_res.raw_health,
                "raw_sync": svc_res.raw_sync,
            }
            db.upsert_verification(event.run_id, svc_key, row)
            persisted_services.append(svc_key)

        # Fallback: if per_service was empty (defensive), keep legacy single-row
        # behaviour so downstream `all_services_verified` / UI don't see an empty set.
        if not persisted_services:
            db.upsert_verification(event.run_id, service, {})

        # Save artifact for UI / debugging
        verification_rows = db.get_verification(event.run_id)
        save_artifact(event.run_id, "verification", {
            "services": verification_rows,
            "elapsed_seconds": verification.elapsed_seconds,
            "overall_passed": verification.overall_passed,
        })

        if not verification.overall_passed:
            failure_summary = "; ".join(verification.failure_reasons)
            logger.warning(
                "[%s] ArgoCD verification FAILED for service=%s: %s",
                event.run_id[:8], service, failure_summary,
            )
            self._emit_verification_failed(event, payload, failure_summary)
            return {"skipped": True, "reason": failure_summary}

        logger.info(
            "[%s] ArgoCD verification PASSED for service=%s (%.1fs)",
            event.run_id[:8], service, verification.elapsed_seconds,
        )

        # Multi-service (one Jira, multiple components): wait for all Argo checks on this run
        if services_count > 1:
            if not db.all_services_verified(event.run_id, services_count):
                verified_count = len([r for r in db.get_verification(event.run_id) if r.get("passed")])
                logger.info(
                    "[%s] Multi-service barrier: %d/%d services verified — waiting",
                    event.run_id[:8], verified_count, services_count,
                )
                return {"partial": True, "service": service, "verified": verified_count}

            if db.has_event(event.run_id, "deployment_verified_emitted", "verification"):
                logger.info("[%s] deployment_verified already emitted — skipping duplicate", event.run_id[:8])
                return {"skipped": True, "reason": "already emitted"}
            db.add_event(event.run_id, "deployment_verified_emitted", "verification", "ok")

        # Multi-Jira batch: wait until every batch member has passed Argo before regression
        if batch_id:
            ready_run_ids = db.try_advance_batch_to_regression(batch_id, event.run_id)
            if not ready_run_ids:
                batch = db.get_batch(batch_id) or {}
                members = batch.get("members") or []
                n_ready = sum(1 for m in members if m.get("verify_status") == "ready")
                total = batch.get("total_count") or len(members)
                logger.info(
                    "[BATCH %s] regression barrier: %d/%s Jiras verified — waiting",
                    batch_id[:8], n_ready, total,
                )
                return {"partial": True, "batch_id": batch_id, "verified": n_ready}

            import time as _time
            self._fired_runs[event.run_id] = _time.monotonic()
            logger.info(
                "[BATCH %s] ── REGRESSION BARRIER FIRED ── %d Jira(s) verified",
                batch_id[:8], len(ready_run_ids),
            )
            return {
                "barrier_fired": True,
                "batch_id": batch_id,
                "fired_run_ids": ready_run_ids,
                "verification_passed": True,
                "elapsed_seconds": verification.elapsed_seconds,
            }

        # Single Jira — emit deployment_verified for this run only
        return {
            **payload,
            "verification_passed": True,
            "services_verified": db.get_verification(event.run_id),
            "elapsed_seconds": verification.elapsed_seconds,
        }

    # ── private ───────────────────────────────────────────────────────────────

    def _emit_verification_failed(
        self, event: QACopilotEvent, payload: dict, reason: str
    ) -> None:
        from ..core.run_state import fail_run
        if event.batch_id:
            db.mark_batch_member_verify_failed(event.run_id)
        error_msg = f"ArgoCD verification failed: {reason}"
        db.update_run(event.run_id, status="failed", error=error_msg)
        try:
            fail_run(event.run_id, "verification", error_msg)
        except Exception:
            pass

        failed_event = event.next(
            "deployment.verification.failed",
            "verification",
            {**payload, "error": error_msg, "failure_reasons": reason},
        )
        self._producer.produce(
            get_topic("deployment_verification_failed"),
            failed_event.to_bytes(),
            key=event.run_id.encode(),
        )
        # Also emit deployment_failed so MemoryWorker closes the run
        deploy_failed_event = event.next(
            "deployment.failed",
            "verification",
            {**payload, "error": error_msg},
        )
        self._producer.produce(
            get_topic("deployment_failed"),
            deploy_failed_event.to_bytes(),
            key=event.run_id.encode(),
        )
        self._producer.flush()

    def _emit(self, event: QACopilotEvent, payload: dict) -> None:
        if payload.get("skipped") or payload.get("partial"):
            self._producer.flush()
            return

        if payload.get("barrier_fired"):
            self._emit_batch_regression_barrier(event, payload)
            return

        super()._emit(event, payload)

    def _emit_batch_regression_barrier(self, event: QACopilotEvent, payload: dict) -> None:
        """Publish deployment_verified for every batch member after all deploy+Argo pass."""
        batch_id = payload.get("batch_id", event.batch_id or "")
        topic = self.topic_out
        fired_by_process = event.run_id in self._fired_runs
        self._fired_runs.pop(event.run_id, None)

        run_ids = list(payload.get("fired_run_ids", []))
        if not fired_by_process:
            run_ids = db.get_run_ids_for_batch_regression_replay(batch_id)
            if run_ids:
                logger.info(
                    "[BATCH %s] re-publishing deployment_verified after worker restart",
                    batch_id[:8],
                )

        published = 0
        for run_id in run_ids:
            if db.has_event(run_id, "deployment_verified_emitted", "verification"):
                continue
            self._produce_deployment_verified_for_run(batch_id, run_id, topic)
            db.add_event(run_id, "deployment_verified_emitted", "verification", "ok")
            published += 1
        self._producer.flush()
        if published:
            logger.info(
                "[BATCH %s] deployment_verified published for %d member(s)",
                batch_id[:8], published,
            )

    def _produce_deployment_verified_for_run(
        self, batch_id: str, run_id: str, topic: str
    ) -> None:
        run = db.get_run(run_id)
        if not run:
            logger.error("[BATCH %s] run %s missing — skip deployment_verified", batch_id[:8], run_id[:8])
            return
        deploy_art = load_artifact(run_id, "deployment")
        if not deploy_art:
            logger.error(
                "[BATCH %s] deployment artifact missing for %s — skip",
                batch_id[:8], run_id[:8],
            )
            return
        verification_rows = db.get_verification(run_id)
        out_payload = {
            **deploy_art,
            "verification_passed": True,
            "services_verified": verification_rows,
            "batch_id": batch_id,
        }
        out = QACopilotEvent(
            event_type="deployment.verified",
            jira_id=run["jira_id"],
            run_id=run_id,
            service=run.get("service") or deploy_art.get("service", ""),
            stage="verification",
            payload=out_payload,
            batch_id=batch_id,
        )
        self._produce(topic, out)
        logger.info(
            "[BATCH %s] → deployment.verified for %s (%s)",
            batch_id[:8], run_id[:8], run["jira_id"],
        )
