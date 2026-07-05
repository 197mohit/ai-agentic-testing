"""Claude Code provider — uses `claude --print` CLI via the logged-in Pro/Teams session.

No ANTHROPIC_API_KEY needed.  Requires Claude Code CLI installed and authenticated
(`claude --version` should work in the same shell environment).

Prompt is passed via stdin (not as a CLI arg) so large QA prompts (50KB+) work without
hitting OS ARG_MAX limits.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from typing import Any, Dict, Optional

from .base import LLMProvider, LLMResponse, approximate_token_count

logger = logging.getLogger(__name__)

_RATE_LIMIT_MARKERS = (
    "hit your limit",
    "rate limit",
    "too many requests",
    "usage limit",
)
_MAX_RATE_LIMIT_RETRIES = 2
_RATE_LIMIT_RETRY_SECONDS = 45


def _parse_cli_json(stdout: str) -> Optional[Dict[str, Any]]:
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _cli_error_message(
    returncode: int,
    stdout: str,
    stderr: str,
) -> str:
    """Build a human-readable CLI error; rate-limit text is often only in stdout JSON."""
    data = _parse_cli_json(stdout)
    if data:
        if data.get("is_error"):
            msg = (data.get("result") or "").strip()
            if msg:
                return msg
        if data.get("type") == "error":
            msg = (data.get("message") or data.get("error") or "").strip()
            if msg:
                return msg

    err = (stderr or "").strip()
    if err:
        return err

    raw = (stdout or "").strip()
    if raw:
        return raw[:500]

    return f"no output from CLI (exit {returncode})"


def _is_rate_limit_message(message: str) -> bool:
    lower = message.lower()
    return any(marker in lower for marker in _RATE_LIMIT_MARKERS)


class ClaudeCodeProvider(LLMProvider):
    provider_name = "claudecode"
    default_model = "claude-sonnet-4-6"

    def __init__(self, model: Optional[str] = None) -> None:
        self._cli = shutil.which("claude")
        if not self._cli:
            raise RuntimeError(
                "Claude Code CLI not found in PATH. "
                "Install it or ensure it is accessible from this shell."
            )
        self.model = model or self.default_model

    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        logger.debug("claudecode: model=%s prompt_len=%d", self.model, len(prompt))
        last_err: Optional[RuntimeError] = None

        for attempt in range(_MAX_RATE_LIMIT_RETRIES + 1):
            try:
                return self._complete_once(prompt, system)
            except RuntimeError as exc:
                last_err = exc
                if (
                    attempt < _MAX_RATE_LIMIT_RETRIES
                    and _is_rate_limit_message(str(exc))
                ):
                    wait = _RATE_LIMIT_RETRY_SECONDS * (attempt + 1)
                    logger.warning(
                        "claudecode rate limited (attempt %d/%d), sleeping %ds: %s",
                        attempt + 1,
                        _MAX_RATE_LIMIT_RETRIES + 1,
                        wait,
                        exc,
                    )
                    time.sleep(wait)
                    continue
                raise

        assert last_err is not None
        raise last_err

    def _complete_once(self, prompt: str, system: Optional[str] = None) -> LLMResponse:
        cmd = [
            self._cli, "--print",
            "--model", self.model,
            "--output-format", "json",
        ]
        if system:
            cmd += ["--system-prompt", system]

        # Strip ANTHROPIC_API_KEY from subprocess env so Claude Code CLI uses
        # the claude.ai oauth session (Pro/Teams) instead of the API key.
        # When ANTHROPIC_API_KEY is present in env, the CLI prefers API-key auth
        # even if the user is logged in via `claude auth login` — causing
        # "Credit balance too low" errors despite having a Pro subscription.
        _env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}

        result = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=300,
            env=_env,
        )

        data = _parse_cli_json(result.stdout)

        if result.returncode != 0:
            msg = _cli_error_message(result.returncode, result.stdout, result.stderr)
            hint = (
                " Claude Code subscription limit reached — wait for reset or use "
                "`--llm gemini` / `--llm claude` (API key)."
                if _is_rate_limit_message(msg)
                else ""
            )
            raise RuntimeError(f"Claude Code CLI error (exit {result.returncode}): {msg}{hint}")

        if data is None:
            raw = (result.stdout or "").strip()
            if not raw:
                raise RuntimeError("Claude Code CLI returned empty output")
            logger.warning(
                "claudecode: JSON parse failed — CLI may not support --output-format json. "
                "Upgrade Claude Code or check the raw output: %r",
                raw[:200],
            )
            return LLMResponse(
                text=raw,
                provider=self.provider_name,
                model=self.model,
                input_tokens=approximate_token_count((system or "") + prompt),
                output_tokens=approximate_token_count(raw),
            )

        if data.get("is_error"):
            msg = (data.get("result") or "").strip() or str(data)
            hint = (
                " Use `--llm gemini` or wait for the Claude Code limit to reset."
                if _is_rate_limit_message(msg)
                else ""
            )
            raise RuntimeError(f"Claude Code error: {msg}{hint}")

        text = data.get("result", "")
        usage = data.get("usage") or {}

        def _ug(*keys: str) -> int:
            for k in keys:
                if k in usage and usage[k] is not None:
                    return int(usage[k])
            return 0

        in_tok = _ug("input_tokens", "prompt_tokens")
        out_tok = _ug("output_tokens", "completion_tokens")
        if in_tok == 0 and out_tok == 0 and text:
            out_tok = approximate_token_count(text)
            in_tok = approximate_token_count((system or "") + prompt)

        return LLMResponse(
            text=text,
            provider=self.provider_name,
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
        )
