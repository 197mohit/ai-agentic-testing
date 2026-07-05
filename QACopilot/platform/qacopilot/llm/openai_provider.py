"""OpenAI provider — balanced coding and reasoning."""
from __future__ import annotations

import os
from typing import Optional

from .base import LLMProvider, LLMResponse, approximate_token_count


class OpenAIProvider(LLMProvider):
    provider_name = "openai"
    default_model = "gpt-4o"

    def __init__(self, model: Optional[str] = None) -> None:
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError("Install openai: pip install openai")

        self._client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY", ""))
        self.model = model or self.default_model

    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        resp = self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            max_tokens=max_tokens,
        )
        text = resp.choices[0].message.content or ""
        usage = getattr(resp, "usage", None)
        in_tok = out_tok = 0
        if usage is not None:
            def _u(*names: str) -> int:
                for n in names:
                    v = getattr(usage, n, None)
                    if v is not None:
                        return int(v)
                return 0

            in_tok = _u("prompt_tokens", "input_tokens")
            out_tok = _u("completion_tokens", "output_tokens")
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
