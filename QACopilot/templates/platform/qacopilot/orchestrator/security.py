"""Orchestrator API authentication — shared secret via environment (never commit keys)."""
from __future__ import annotations

import os
import secrets
from typing import Optional

from fastapi import Header, HTTPException

_ENV_KEY = "QACOPILOT_ORCHESTRATOR_API_KEY"


def configured_orchestrator_api_key() -> Optional[str]:
    """Return the configured secret, or None if unset / empty."""
    raw = os.environ.get(_ENV_KEY, "")
    s = raw.strip()
    return s or None


def require_orchestrator_api_key(
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    """Reject unless ``Authorization: Bearer <key>`` or ``X-API-Key: <key>`` matches the env secret.

    Requires ``QACOPILOT_ORCHESTRATOR_API_KEY`` to be set on the server; otherwise returns 503.
    """
    expected = configured_orchestrator_api_key()
    if not expected:
        raise HTTPException(
            status_code=403,
            detail="Delete operations are not enabled. Contact your administrator.",
        )

    token: Optional[str] = None
    if authorization:
        parts = authorization.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1].strip() or None
    if token is None and x_api_key:
        token = x_api_key.strip() or None

    if not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def require_orchestrator_api_key_when_configured(
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    """Like :func:`require_orchestrator_api_key`, but no-op when the env secret is unset."""
    expected = configured_orchestrator_api_key()
    if not expected:
        return
    require_orchestrator_api_key(authorization=authorization, x_api_key=x_api_key)
