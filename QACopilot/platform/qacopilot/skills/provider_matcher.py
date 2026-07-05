"""Keyword + service gate detection for provider packs under skills/providers/."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List

import yaml

from ..core.config import get_platform_root
from .skill_loader import providers_root as PROVIDERS_ROOT

logger = logging.getLogger(__name__)


def _iter_matchable_specs() -> List[Dict[str, Any]]:
    """Load all provider YAML files except underscore-prefixed names (_base.yaml)."""
    if not PROVIDERS_ROOT.is_dir():
        return []
    specs: List[Dict[str, Any]] = []
    for path in sorted(PROVIDERS_ROOT.rglob("*.yaml")):
        if path.name.startswith("_"):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        except Exception as exc:
            logger.warning("provider spec unreadable %s: %s", path, exc)
            continue
        pid = data.get("id")
        if not pid:
            logger.debug("skip provider yaml without id: %s", path)
            continue
        data["_path"] = path
        specs.append(data)
    return specs


def detect_providers(
    *,
    service: str,
    issue_summary: str = "",
    issue_description: str = "",
    diff_text: str = "",
    labels: List[str] | None = None,
    components: List[str] | None = None,
) -> List[str]:
    """
    Return provider ids to activate.

    Corpus: summary + description + diff ONLY.
    Jira comments, labels, and components are intentionally excluded — comments
    carry noise (review chatter, NB/UPI references unrelated to the ticket scope)
    that causes false-positive provider matches and biases the prompt towards the
    wrong payment mode.

    Matching:
      - ``match_services`` gate (empty list → any service).
      - At least one ``match_keywords`` hits the corpus.
      - ``min_keyword_hits`` (default 1) — minimum hits required to activate.

    Arbitration:
      - Specs may define ``family`` (e.g. ``netbanking``). Within the same family only the
        strongest candidate survives: sort by (-priority, -keyword_hit_count, id).
      - Specs without ``family`` default to their own id as family → never deduped against others.
    """
    corpus = " ".join(
        [
            issue_summary,
            issue_description,
            diff_text,
        ]
    ).upper()

    raw_hits: List[Dict[str, Any]] = []
    for spec in _iter_matchable_specs():
        match_sv = spec.get("match_services") or []
        if match_sv and service not in match_sv:
            continue
        keywords = spec.get("match_keywords") or []
        if not keywords:
            continue
        kupper = [str(kw).upper() for kw in keywords]
        matched_kw = [kw for kw in kupper if kw in corpus]
        if not matched_kw:
            continue
        min_hits = int(spec.get("min_keyword_hits") or 1)
        if len(matched_kw) < min_hits:
            logger.debug(
                "provider %s: only %d/%d keyword hits (min_keyword_hits=%d) — skipped",
                spec.get("id"), len(matched_kw), len(kupper), min_hits,
            )
            continue
        pri = int(spec.get("priority") or 0)
        pid = str(spec["id"])
        fam = str(spec.get("family") or pid)
        raw_hits.append(
            {
                "id": pid,
                "priority": pri,
                "kw_hits": len(matched_kw),
                "family": fam,
            }
        )

    # Strongest within each family first (priority, keyword coverage, stable id).
    raw_hits.sort(key=lambda h: (-h["priority"], -h["kw_hits"], h["id"]))

    seen_family: set[str] = set()
    result: List[str] = []
    for h in raw_hits:
        fam = h["family"]
        if fam in seen_family:
            continue
        seen_family.add(fam)
        result.append(h["id"])

    if result:
        logger.info("detect_providers service=%s matched=%s", service, result)
    return result


def detection_corpus_from_testcase(
    *,
    precondition: str,
    assertion: str,
    api_under_test: str,
    steps: List[str],
) -> str:
    """Mini corpus for TestImplAgent when Jira issue object is unavailable."""
    parts = [precondition, assertion, api_under_test, " ".join(steps)]
    return " ".join(p for p in parts if p)
