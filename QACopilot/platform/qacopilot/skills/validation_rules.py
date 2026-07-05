"""Load skill validation YAML rules (skills/validation/*.yaml) for CodeValidator."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from ..core.config import get_platform_root

logger = logging.getLogger(__name__)

_VALIDATION_ROOT = get_platform_root() / "skills" / "validation"
_rules_cache: Optional[List[Dict[str, Any]]] = None


def invalidate_validation_rules_cache() -> None:
    global _rules_cache
    _rules_cache = None


def load_all_validation_rules() -> List[Dict[str, Any]]:
    """Return flattened rule dicts from all skills/validation/*.yaml files."""
    global _rules_cache
    if _rules_cache is not None:
        return _rules_cache
    rules: List[Dict[str, Any]] = []
    if not _VALIDATION_ROOT.is_dir():
        _rules_cache = rules
        return rules
    for path in sorted(_VALIDATION_ROOT.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        except Exception as exc:
            logger.warning("validation rules unreadable %s: %s", path, exc)
            continue
        for raw in data.get("rules") or []:
            if isinstance(raw, dict) and raw.get("id"):
                raw["_source"] = path.name
                rules.append(raw)
    _rules_cache = rules
    return rules


def applicable_rules(
    *,
    service: str,
    providers: Optional[List[str]],
    java_source: str,
) -> List[Dict[str, Any]]:
    """Filter rules by optional service gate + provider overlap + token triggers."""
    prov = set(providers or [])
    body = java_source or ""
    out: List[Dict[str, Any]] = []
    for rule in load_all_validation_rules():
        svc_any = rule.get("applies_when_services_any") or []
        if svc_any and service not in svc_any:
            continue

        prov_any = set(rule.get("applies_when_providers_any") or [])
        if prov_any and not (prov_any & prov):
            continue

        tokens_any = rule.get("applies_when_tokens_any") or []
        if tokens_any and not any(str(t) in body for t in tokens_any):
            continue

        out.append(rule)
    return out


def check_declarative_rules(java_source: str, rules: List[Dict[str, Any]]) -> List[tuple[str, str]]:
    """
    Return list of (rule_id, message) for violated forbid_regex patterns.
    """
    violations: List[tuple[str, str]] = []
    for rule in rules:
        pattern = rule.get("forbid_regex")
        if not pattern:
            continue
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            logger.warning("invalid forbid_regex in rule %s: %s", rule.get("id"), exc)
            continue
        if rx.search(java_source):
            violations.append((str(rule.get("id", "?")), str(rule.get("message") or "rule violated")))
    return violations
