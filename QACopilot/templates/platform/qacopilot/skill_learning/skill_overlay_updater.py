"""
P3 — Overlay confidence updater.

Closes the learning loop after every scaffold run:

  compile_ok=True  → successful_uses += 1 for all active overlay entries
                     (any entry loaded during a successful run gets credit)

  compile_ok=False → for entries whose class stem is STILL in missing_symbols,
                     confidence -= _DECAY_STEP  (entry path wrong or unhelpful)

  recurrence:      if a missing symbol stem matches an existing entry that has
                   already been loaded at least once, occurrence_count += 1 and
                   confidence += _RECURRENCE_STEP  (symbol confirmed needed →
                   raise priority toward READY-TO-PROMOTE threshold)

Governance:
  - Only writes to skills/services/<service>/learned/minimal-api-overrides.yaml
  - Never touches canonical files
  - Non-raising — all errors are logged and swallowed
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

import yaml

logger = logging.getLogger(__name__)

_DECAY_STEP       = 0.05   # confidence penalty when entry exists but symbol still failing
_RECURRENCE_STEP  = 0.05   # confidence bonus when symbol recurs (confirms real need)
_MAX_CONFIDENCE   = 0.95
_MIN_CONFIDENCE   = 0.0
_MAX_SUCCESSFUL_USES = 20  # cap against unbounded accumulation
_OVERLAY_FILE_NAME = "minimal-api-overrides.yaml"


def _skills_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "skills" / "services"


def _overlay_path(service: str) -> Path:
    return _skills_root() / service / "learned" / _OVERLAY_FILE_NAME


def _load_overlay(service: str) -> dict:
    path = _overlay_path(service)
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    except Exception as exc:
        logger.warning("[overlay_updater:%s] failed to load overlay: %s", service, exc)
        return {}


def _save_overlay(service: str, data: dict) -> None:
    import os
    path = _overlay_path(service)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            yaml.dump(data, default_flow_style=False, allow_unicode=True),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except Exception as exc:
        logger.warning("[overlay_updater:%s] failed to save overlay: %s", service, exc)


def update_overlay_after_run(
    service: str,
    run_id: str,
    compile_ok: bool,
    missing_symbols: Optional[List[str]] = None,
    active_overlay_paths: Optional[List[str]] = None,
) -> int:
    """
    Update overlay entry confidence and use-counts after a scaffold run.

    active_overlay_paths: the set of overlay entry paths that were actually loaded
    during this run (from skill_overlay_loader.get_active_overlay_paths). When
    provided, successful_uses is only credited for entries in this set, preventing
    unrelated entries from accumulating uses toward auto-promotion.

    Returns count of entries modified. Never raises.
    """
    try:
        return _update_inner(service, run_id, compile_ok, missing_symbols or [], active_overlay_paths)
    except Exception as exc:
        logger.warning(
            "[overlay_updater:%s] update failed (non-fatal): %s", service, exc, exc_info=True
        )
        return 0


def _update_inner(
    service: str,
    run_id: str,
    compile_ok: bool,
    missing_symbols: List[str],
    active_overlay_paths: Optional[List[str]],
) -> int:
    overlay = _load_overlay(service)
    entries = overlay.get("learned_additions") or []
    if not entries:
        return 0

    # Normalise active set for O(1) lookup; None means "credit all" (legacy behaviour)
    active_set: Optional[set] = (
        {p.replace("\\", "/") for p in active_overlay_paths}
        if active_overlay_paths is not None
        else None
    )

    # Class stems of still-missing symbols for O(1) lookup
    missing_stems = {s.split(".")[-1] for s in missing_symbols}

    modified = 0

    for entry in entries:
        path_str = entry.get("path", "").replace("\\", "/")
        entry_stem = Path(path_str).stem   # e.g. "ProcessTxnV1Request"
        conf = float(entry.get("confidence", 0.75))
        uses = int(entry.get("successful_uses", 0))
        occ  = int(entry.get("occurrence_count", 1))

        if compile_ok:
            # Only credit entries that were actually loaded during this run.
            # When active_set is None (caller didn't provide it) fall back to
            # crediting all entries to preserve backward-compatibility.
            if active_set is not None and path_str not in active_set:
                continue
            new_uses = min(uses + 1, _MAX_SUCCESSFUL_USES)
            if new_uses != uses:
                entry["successful_uses"] = new_uses
                entry["last_successful_run_id"] = run_id
                modified += 1
                logger.debug(
                    "[overlay_updater:%s] success credit %s: uses %d→%d",
                    service, path_str, uses, new_uses,
                )
        else:
            if entry_stem in missing_stems:
                if occ > 1:
                    # Symbol recurs AND entry already present — confirm it's needed,
                    # but also check if it's genuinely resolving (entry present but
                    # compile still failing → possible wrong path → mild decay)
                    new_conf = round(min(conf + _RECURRENCE_STEP, _MAX_CONFIDENCE), 4)
                    entry["confidence"] = new_conf
                    entry["occurrence_count"] = occ + 1
                    modified += 1
                    logger.debug(
                        "[overlay_updater:%s] recurrence bonus %s: conf %.2f→%.2f occ=%d",
                        service, path_str, conf, new_conf, occ + 1,
                    )
                else:
                    # Entry was just added (occ=1) and symbol still failing on next run →
                    # possible the resolved path is wrong → decay confidence
                    new_conf = round(max(conf - _DECAY_STEP, _MIN_CONFIDENCE), 4)
                    entry["confidence"] = new_conf
                    entry["occurrence_count"] = occ + 1
                    modified += 1
                    logger.debug(
                        "[overlay_updater:%s] first-run decay %s: conf %.2f→%.2f",
                        service, path_str, conf, new_conf,
                    )

    if modified:
        overlay["learned_additions"] = entries
        _save_overlay(service, overlay)
        logger.info(
            "[overlay_updater:%s] updated %d overlay entries (compile_ok=%s run=%s)",
            service, modified, compile_ok, run_id,
        )

    return modified
