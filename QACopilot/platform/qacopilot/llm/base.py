"""Abstract LLM provider interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


def approximate_token_count(text: str) -> int:
    """Rough token estimate when an API does not return usage (~4 chars per token)."""
    if not text:
        return 0
    return max(0, len(text) // 4)


class LLMProvider(ABC):
    provider_name: str = ""
    default_model: str = ""

    @abstractmethod
    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        """Send a prompt and return the response."""

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(model={self.default_model})"
