"""Ollama provider — offline/local/private analysis."""
from __future__ import annotations

from typing import Optional

from .base import LLMProvider, LLMResponse, approximate_token_count


class OllamaProvider(LLMProvider):
    provider_name = "ollama"
    default_model = "llama3"

    def __init__(self, model: Optional[str] = None, host: str = "http://localhost:11434") -> None:
        try:
            import httpx
        except ImportError:
            raise ImportError("Install httpx: pip install httpx")
        import httpx as _httpx
        self._httpx = _httpx
        self.model = model or self.default_model
        self.host = host.rstrip("/")

    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": max_tokens},
        }
        if system:
            payload["system"] = system

        resp = self._httpx.post(
            f"{self.host}/api/generate",
            json=payload,
            timeout=300,
        )
        resp.raise_for_status()
        data = resp.json()
        text = data.get("response", "")

        def _pick(*keys: str) -> int:
            for k in keys:
                if k in data and data[k] is not None:
                    return int(data[k])
            return 0

        in_tok = _pick("prompt_eval_count", "prompt_tokens")
        out_tok = _pick("eval_count", "completion_tokens", "response_token_count")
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
