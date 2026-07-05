"""Corporate TLS helpers for the Node @cursor/sdk bridge (Zscaler / custom CA bundles)."""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Mapping, MutableMapping

from ..core.config import get_platform_root

logger = logging.getLogger(__name__)

_ENSURE_SCRIPT = "scripts/ensure_node_ca_bundle.sh"
_DEFAULT_BUNDLE = ".certs/node-ca-bundle.pem"


def resolve_node_ca_bundle() -> Path | None:
    """Return path to a CA bundle suitable for NODE_EXTRA_CA_CERTS, or None."""
    override = os.environ.get("QACOPILOT_NODE_CA_BUNDLE", "").strip()
    if override:
        path = Path(override).expanduser()
        return path if path.is_file() else None

    root = get_platform_root()
    cached = root / _DEFAULT_BUNDLE
    if cached.is_file():
        return cached

    script = root / _ENSURE_SCRIPT
    if not script.is_file():
        return None

    try:
        proc = subprocess.run(
            ["bash", str(script)],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(root),
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("cursor_auto: could not build Node CA bundle: %s", exc)
        return None

    if proc.returncode != 0:
        logger.warning(
            "cursor_auto: ensure_node_ca_bundle failed (exit %s): %s",
            proc.returncode,
            (proc.stderr or proc.stdout or "").strip()[:300],
        )
        return None

    line = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout else ""
    if line:
        path = Path(line).expanduser()
        if path.is_file():
            return path
    return cached if cached.is_file() else None


def apply_node_tls_env(env: MutableMapping[str, str]) -> MutableMapping[str, str]:
    """Set NODE_EXTRA_CA_CERTS before Node starts (undici does not read SSL_CERT_FILE)."""
    explicit = env.get("QACOPILOT_NODE_CA_BUNDLE", "").strip()
    if explicit:
        env["NODE_EXTRA_CA_CERTS"] = str(Path(explicit).expanduser())
        return env

    # Last resort for locked-down laptops (explicit opt-in only).
    if env.get("QACOPILOT_CURSOR_TLS_INSECURE", "").strip().lower() in ("1", "true", "yes"):
        env["NODE_TLS_REJECT_UNAUTHORIZED"] = "0"
        logger.warning(
            "cursor_auto: QACOPILOT_CURSOR_TLS_INSECURE=1 — TLS verification disabled for Node bridge"
        )
        return env

    # Prefer auto-built bundle over inherited NODE_EXTRA_CA_CERTS (often SSL_CERT_FILE only — insufficient for Node).
    bundle = resolve_node_ca_bundle()
    if bundle:
        env["NODE_EXTRA_CA_CERTS"] = str(bundle)
    elif not env.get("NODE_EXTRA_CA_CERTS", "").strip():
        logger.warning(
            "cursor_auto: no NODE_EXTRA_CA_CERTS; run: bash scripts/ensure_node_ca_bundle.sh "
            "(or set QACOPILOT_NODE_CA_BUNDLE / QACOPILOT_CURSOR_TLS_INSECURE=1)"
        )
    return env


def cursor_bridge_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build subprocess env for cursor_llm_prompt.mjs with corporate TLS fixes."""
    env = dict(os.environ if base is None else base)
    return apply_node_tls_env(env)
