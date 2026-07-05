"""TA (Test Design) doc generation via PGP staging API → Confluence."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import requests

from ..core.config import get_ta_doc_config

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 120


def generate_ta_doc(jira_key: str) -> Dict[str, Any]:
    """
    Invoke TA doc generation for *jira_key*.

    Returns a result dict with keys: success, skipped, error, response (optional).
    Never raises — callers treat failure as non-fatal.
    """
    cfg = get_ta_doc_config()
    if not cfg.get("enabled", True):
        return {"success": False, "skipped": True, "reason": "ta_doc disabled in config"}

    url = (cfg.get("url") or "").strip()
    if not url:
        return {"success": False, "skipped": True, "reason": "ta_doc.url not configured"}

    payload = {
        "jira_key": jira_key,
        "confluence_path": cfg.get(
            "confluence_path",
            "https://paytmpayments.atlassian.net/wiki/spaces/PG2/",
        ),
        "post_jira_comment": bool(cfg.get("post_jira_comment", True)),
    }

    try:
        resp = requests.post(
            url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=int(cfg.get("timeout_seconds") or _DEFAULT_TIMEOUT),
        )
        body: Any = None
        try:
            body = resp.json()
        except Exception:
            body = resp.text[:2000] if resp.text else None

        if resp.ok:
            logger.info("TA doc generated for %s (HTTP %s)", jira_key, resp.status_code)
            return {
                "success": True,
                "skipped": False,
                "status_code": resp.status_code,
                "response": body,
            }

        err = f"HTTP {resp.status_code}"
        if isinstance(body, dict) and body.get("message"):
            err = f"{err}: {body['message']}"
        elif body:
            err = f"{err}: {str(body)[:500]}"
        logger.warning("TA doc generation failed for %s — %s", jira_key, err)
        return {
            "success": False,
            "skipped": False,
            "error": err,
            "status_code": resp.status_code,
            "response": body,
        }
    except requests.RequestException as exc:
        err = str(exc)
        logger.warning("TA doc generation failed for %s — %s", jira_key, err)
        return {"success": False, "skipped": False, "error": err}
