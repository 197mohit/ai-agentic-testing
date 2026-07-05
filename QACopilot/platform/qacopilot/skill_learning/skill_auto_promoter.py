"""
P7 — Auto-promotion to canonical java-api-index.yaml.

Promotes overlay entries that cross a high-confidence threshold directly into
the canonical java-api-index.yaml — without requiring human CLI intervention.

Governance:
  - ONLY fires when `auto_promote: true` in skills/services/<svc>/skill-config.yaml
  - ONLY appends entries — never removes or reorders canonical entries
  - Canonical wins: skips if entry already present
  - Every promotion is appended to learned/promotion-log.yaml for audit
  - Non-raising — never blocks scaffold
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import yaml

logger = logging.getLogger(__name__)

_OVERLAY_FILE    = "minimal-api-overrides.yaml"
_PROMO_LOG_FILE  = "promotion-log.yaml"
_CONFIG_FILE     = "skill-config.yaml"

_DEFAULT_MIN_CONFIDENCE = 0.90
_DEFAULT_MIN_USES       = 5


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


def _load_service_config(service: str) -> dict:
    path = _skills_root() / service / _CONFIG_FILE
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    except Exception as exc:
        logger.warning("[auto_promoter:%s] failed to load skill-config.yaml: %s", service, exc)
        return {}


def _load_overlay(service: str) -> dict:
    path = _skills_root() / service / "learned" / _OVERLAY_FILE
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    except Exception as exc:
        logger.warning("[auto_promoter:%s] failed to load overlay: %s", service, exc)
        return {}


def _atomic_yaml_write(path: Path, data: dict) -> None:
    """Write YAML atomically via tmp + os.replace to prevent partial reads under concurrency."""
    import os
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(yaml.dump(data, default_flow_style=False, allow_unicode=True), encoding="utf-8")
    os.replace(tmp, path)


def _save_overlay(service: str, data: dict) -> None:
    _atomic_yaml_write(_skills_root() / service / "learned" / _OVERLAY_FILE, data)


def _append_promotion_log(service: str, entries: List[dict], run_id: str) -> None:
    path = _skills_root() / service / "learned" / _PROMO_LOG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if path.exists():
        try:
            existing = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or []
        except Exception:
            existing = []
    now = datetime.now(timezone.utc).isoformat()
    for e in entries:
        existing.append({
            "path": e.get("path"),
            "section": e.get("section"),
            "promoted_at": now,
            "promoted_by": "auto_promoter",
            "run_id": run_id,
            "confidence": e.get("confidence"),
            "successful_uses": e.get("successful_uses"),
        })
    path.write_text(yaml.dump(existing, default_flow_style=False, allow_unicode=True), encoding="utf-8")


def auto_promote_if_configured(service: str, run_id: str = "unknown") -> List[str]:
    """
    Check service config and promote threshold-meeting overlay entries to canonical.

    Returns list of paths promoted. Never raises.
    """
    try:
        return _promote_inner(service, run_id)
    except Exception as exc:
        logger.warning("[auto_promoter:%s] promotion failed (non-fatal): %s", service, exc, exc_info=True)
        return []


def _promote_inner(service: str, run_id: str) -> List[str]:
    cfg = _load_service_config(service)
    if not cfg.get("auto_promote", False):
        return []

    min_confidence = float(cfg.get("auto_promote_min_confidence", _DEFAULT_MIN_CONFIDENCE))
    min_uses       = int(cfg.get("auto_promote_min_uses", _DEFAULT_MIN_USES))

    overlay = _load_overlay(service)
    entries = overlay.get("learned_additions") or []
    if not entries:
        return []

    # Load canonical index
    index_path = _skills_root() / service / "java-api-index.yaml"
    if not index_path.exists():
        logger.warning("[auto_promoter:%s] java-api-index.yaml not found — skipping auto-promote", service)
        return []

    index_data = yaml.safe_load(index_path.read_text(encoding="utf-8", errors="ignore")) or {}

    # Build set of all existing canonical paths
    existing_paths: set = set()
    for key in ("api_classes", "dto_classes", "helper_classes", "shared_classes", "autumn_classes"):
        for p in (index_data.get(key) or []):
            existing_paths.add(str(p).replace("\\", "/"))

    to_promote = [
        e for e in entries
        if float(e.get("confidence", 0)) >= min_confidence
        and int(e.get("successful_uses", 0)) >= min_uses
        and e.get("path", "").replace("\\", "/") not in existing_paths
    ]

    if not to_promote:
        return []

    # Append each to its canonical section
    for entry in to_promote:
        section = entry.get("section", "api_classes")
        rel = entry.get("path", "").replace("\\", "/")
        if section not in index_data:
            index_data[section] = []
        if not isinstance(index_data[section], list):
            index_data[section] = list(index_data[section])
        index_data[section].append(rel)
        logger.info(
            "[auto_promoter:%s] AUTO-PROMOTED %s → %s (conf=%.2f uses=%d run=%s)",
            service, rel, section,
            entry.get("confidence", 0), entry.get("successful_uses", 0), run_id,
        )

    _atomic_yaml_write(index_path, index_data)

    # Remove promoted entries from overlay
    promoted_paths = {e.get("path", "").replace("\\", "/") for e in to_promote}
    overlay["learned_additions"] = [
        e for e in entries
        if e.get("path", "").replace("\\", "/") not in promoted_paths
    ]
    _save_overlay(service, overlay)

    # Append to audit log
    _append_promotion_log(service, to_promote, run_id)

    # Update ES: promoted entries should rank at canonical weight
    _update_promoted_in_es(service, to_promote)

    return [e.get("path", "") for e in to_promote]


def _update_promoted_in_es(service: str, promoted_entries: List[dict]) -> None:
    """Update promoted overlay chunks in ES to canonical compile_success_weight.

    Uses chunk_ids stored in overlay entry — no Java file parsing needed.
    Only updates compile_success_weight (canonical field not used for java_api_chunks retrieval).
    Non-raising.
    """
    chunk_ids = []
    for e in promoted_entries:
        chunk_ids.extend(e.get("chunk_ids") or [])

    if not chunk_ids:
        logger.debug("[auto_promoter:%s] no stored chunk_ids for promoted entries — skipping ES update", service)
        return

    try:
        from ..retrieval import es_client
        from ..retrieval.schemas import JAVA_API_CHUNKS_INDEX

        if not es_client.is_available():
            logger.warning(
                "[auto_promoter:%s] ES unavailable — %d promoted chunks not updated in ES. "
                "Run `skill index %s` to sync.", service, len(chunk_ids), service,
            )
            return

        updated = 0
        for cid in chunk_ids:
            if es_client.update_doc(JAVA_API_CHUNKS_INDEX, cid, {"compile_success_weight": 1.0}):
                updated += 1
        if updated:
            logger.info("[auto_promoter:%s] ES: updated compile_success_weight for %d/%d promoted chunks",
                        service, updated, len(chunk_ids))
    except Exception as exc:
        logger.debug("[auto_promoter] ES update failed (non-fatal): %s", exc)
