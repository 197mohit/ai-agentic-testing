"""Google Gemini provider — large context summarization and docs processing."""
from __future__ import annotations

import os
import re
import time
from typing import Optional

from .base import LLMProvider, LLMResponse, approximate_token_count


class GeminiQuotaExhaustedError(Exception):
    """Daily/minute Gemini quota hit — retrying burns free-tier request budget."""


def is_gemini_quota_exhausted(exc: BaseException) -> bool:
    """True when the error is a daily free-tier (or hard daily) cap, not a short RPM window."""
    msg = str(exc).lower()
    if "resource_exhausted" not in msg and "429" not in msg:
        return False
    if "free_tier_requests" in msg or "generate_content_free_tier" in msg:
        return True
    if "quota exceeded" in msg and ("per day" in msg or "requests per day" in msg):
        return True
    return False


def gemini_retry_delay_seconds(exc: BaseException) -> float:
    """Parse 'Please retry in Ns' from Google error text; default 30s."""
    m = re.search(r"retry in ([\d.]+)s", str(exc), re.I)
    if m:
        return max(5.0, min(float(m.group(1)) + 1.0, 120.0))
    return 30.0


def _gemini_token_usage(resp) -> tuple[int, int]:
    """Read token counts from google-genai GenerateContentResponse.usage_metadata."""
    um = getattr(resp, "usage_metadata", None)
    if um is None:
        return 0, 0

    def _int(name: str) -> int:
        v = getattr(um, name, None)
        if v is None:
            return 0
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0

    prompt = _int("prompt_token_count")
    tool_prompt = _int("tool_use_prompt_token_count")
    thoughts = _int("thoughts_token_count")
    input_tokens = prompt + tool_prompt + thoughts
    output_tokens = _int("candidates_token_count") or _int("response_token_count")
    return input_tokens, output_tokens


def _gemini_rate_limited(exc: BaseException) -> bool:
    """429 / RESOURCE_EXHAUSTED — retry only when not a daily free-tier cap."""
    if is_gemini_quota_exhausted(exc):
        return False
    msg = str(exc).lower()
    return "429" in msg or "resource_exhausted" in msg


def _gemini_retryable(exc: BaseException) -> bool:
    """503 / UNAVAILABLE / 'high demand' are transient on Google's side — safe to retry."""
    try:
        from google.genai import errors as genai_errors

        if isinstance(exc, genai_errors.APIError):
            if getattr(exc, "code", None) == 503:
                return True
            st = (getattr(exc, "status", None) or "").upper()
            if st in ("UNAVAILABLE", "SERVICE_UNAVAILABLE"):
                return True
    except ImportError:
        pass
    msg = str(exc).lower()
    return (
        "503" in msg
        or "unavailable" in msg
        or "high demand" in msg
        or "overloaded" in msg
    )


class GeminiProvider(LLMProvider):
    provider_name = "gemini"
    default_model = "gemini-2.5-flash"

    def __init__(self, model: Optional[str] = None) -> None:
        try:
            from google import genai
            from google.genai import types
        except ImportError:
            raise ImportError("Install google-genai: pip install google-genai")

        api_key = os.environ.get("GEMINI_API_KEY", "")
        self._client = genai.Client(api_key=api_key)
        self._types = types
        # Allow runtime override without editing configs/llm.yaml, e.g.:
        #   GEMINI_MODEL=gemini-2.5-flash python main.py ...
        env_model = os.environ.get("GEMINI_MODEL", "").strip()
        self.model = env_model or model or self.default_model

    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        config_kwargs = {"max_output_tokens": max_tokens}
        if system:
            config_kwargs["system_instruction"] = system

        max_attempts = int(os.environ.get("GEMINI_RETRY_ATTEMPTS", "4"))
        for attempt in range(max_attempts):
            try:
                resp = self._client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=self._types.GenerateContentConfig(**config_kwargs),
                )
                text = getattr(resp, "text", None) or ""
                in_tok, out_tok = _gemini_token_usage(resp)
                if in_tok == 0 and out_tok == 0 and (text or prompt):
                    blob_in = (system or "") + prompt
                    in_tok = approximate_token_count(blob_in)
                    out_tok = approximate_token_count(text)
                return LLMResponse(
                    text=text,
                    provider=self.provider_name,
                    model=self.model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                )
            except BaseException as e:
                if is_gemini_quota_exhausted(e):
                    raise GeminiQuotaExhaustedError(
                        "Gemini free-tier daily request limit reached. "
                        "Wait for quota reset (Pacific midnight), set GEMINI_MODEL=gemini-2.5-flash-lite "
                        "for higher free limits, or run fewer tickets per day."
                    ) from e
                if attempt < max_attempts - 1 and _gemini_retryable(e):
                    delay = min(60.0, 2.0 ** (attempt + 1))
                    time.sleep(delay)
                    continue
                if attempt < max_attempts - 1 and _gemini_rate_limited(e):
                    time.sleep(gemini_retry_delay_seconds(e))
                    continue
                raise
