"""Anthropic Claude provider — preferred for deep reasoning and architecture."""
from __future__ import annotations

import os
from typing import Optional

from .base import LLMProvider, LLMResponse, approximate_token_count


class ClaudeProvider(LLMProvider):
    provider_name = "claude"
    default_model = "claude-sonnet-4-6"

    def __init__(self, model: Optional[str] = None) -> None:
        try:
            import anthropic
        except ImportError:
            raise ImportError("Install anthropic: pip install anthropic")

        self._client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY", ""))
        self.model = model or self.default_model

    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        kwargs = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            kwargs["system"] = system

        msg = self._client.messages.create(**kwargs)
        text = msg.content[0].text if msg.content else ""
        usage = getattr(msg, "usage", None)
        in_tok = int(getattr(usage, "input_tokens", 0) or 0) if usage else 0
        out_tok = int(getattr(usage, "output_tokens", 0) or 0) if usage else 0
        if in_tok == 0 and out_tok == 0 and (text or prompt):
            in_tok = approximate_token_count((system or "") + prompt)
            out_tok = approximate_token_count(text)
        return LLMResponse(
            text=text,
            provider=self.provider_name,
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
        )
