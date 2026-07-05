"""Cursor Auto provider — local Agent.prompt via @cursor/sdk (Node bridge)."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from ..core.config import get_platform_root
from .base import LLMProvider, LLMResponse, approximate_token_count
from .errors import (
    ProviderQuotaExhausted,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
)
from .cursor_node_tls import cursor_bridge_env
from .routing_config import load_routing_config

logger = logging.getLogger(__name__)


class CursorAutoProvider(LLMProvider):
    provider_name = "cursor_auto"
    default_model = "composer-2"

    def __init__(self, model: Optional[str] = None, cwd: Optional[Path] = None) -> None:
        cfg = (load_routing_config().get("cursor_auto") or {})
        self.model = model or cfg.get("model") or self.default_model
        env_timeout = os.environ.get("CURSOR_LLM_TIMEOUT_SECONDS", "").strip()
        if env_timeout.isdigit():
            self._timeout = int(env_timeout)
        else:
            self._timeout = int(cfg.get("timeout_seconds", 900))
        self._cwd = cwd or self._resolve_cwd()
        self._script = get_platform_root() / "scripts" / "cursor_llm_prompt.mjs"
        self._node = shutil.which("node")
        if not self._node:
            raise ProviderUnavailable("node not found in PATH", provider=self.provider_name)
        if not self._script.exists():
            raise ProviderUnavailable(
                f"cursor bridge script missing: {self._script}",
                provider=self.provider_name,
            )

    @staticmethod
    def _resolve_cwd() -> Path:
        env = os.environ.get("CURSOR_LLM_CWD", "").strip()
        if env:
            return Path(env).expanduser().resolve()
        from ..core.config import get_pgp_automation_root

        try:
            return get_pgp_automation_root()
        except Exception:
            return get_platform_root()

    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        if not os.environ.get("CURSOR_API_KEY", "").strip():
            raise ProviderUnavailable(
                "CURSOR_API_KEY not set — add to .env or disable cursor_auto in chain",
                provider=self.provider_name,
            )

        full_prompt = prompt
        if system:
            full_prompt = f"{system.strip()}\n\n{prompt}"

        env = cursor_bridge_env(
            {
                **os.environ,
                "CURSOR_API_KEY": os.environ.get("CURSOR_API_KEY", ""),
                "CURSOR_MODEL": self.model,
                "CURSOR_LLM_CWD": str(self._cwd),
            }
        )

        try:
            proc = subprocess.run(
                [self._node, str(self._script)],
                input=full_prompt,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                env=env,
                cwd=str(get_platform_root()),
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderTimeout(str(exc), provider=self.provider_name) from exc

        raw_out = (proc.stdout or "").strip()
        raw_err = (proc.stderr or "").strip()

        try:
            data = json.loads(raw_out) if raw_out else {}
        except json.JSONDecodeError:
            raise ProviderError(
                f"cursor_auto: invalid JSON from bridge: {raw_out[:300]!r} stderr={raw_err[:200]!r}",
                provider=self.provider_name,
            )

        if proc.returncode != 0 or data.get("error"):
            err_msg = data.get("error") or raw_err or f"exit {proc.returncode}"
            lower = err_msg.lower()
            if any(x in lower for x in ("quota", "usage limit", "billing")):
                raise ProviderQuotaExhausted(err_msg, provider=self.provider_name)
            if any(x in lower for x in ("rate limit", "429", "too many")):
                raise ProviderRateLimited(err_msg, provider=self.provider_name)
            if data.get("retryable"):
                raise ProviderRateLimited(err_msg, provider=self.provider_name)
            raise ProviderUnavailable(err_msg, provider=self.provider_name)

        text = (data.get("text") or "").strip()
        if not text:
            raise ProviderUnavailable("cursor_auto returned empty text", provider=self.provider_name)

        return LLMResponse(
            text=text,
            provider=self.provider_name,
            model=data.get("model") or self.model,
            input_tokens=approximate_token_count(full_prompt),
            output_tokens=approximate_token_count(text),
        )


# Avoid circular import at module level for classify
from .errors import ProviderError  # noqa: E402
