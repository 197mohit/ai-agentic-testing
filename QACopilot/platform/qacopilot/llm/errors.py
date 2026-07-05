"""Normalized LLM provider errors for chain fallback."""
from __future__ import annotations


class ProviderError(Exception):
    """Base class for provider failures."""

    def __init__(self, message: str, provider: str = "") -> None:
        super().__init__(message)
        self.provider = provider


class ProviderQuotaExhausted(ProviderError):
    """Daily or hard quota cap — try next provider in chain."""


class ProviderRateLimited(ProviderError):
    """Transient rate limit — try next provider (or retry upstream)."""


class ProviderTimeout(ProviderError):
    """Request timed out."""


class ProviderUnavailable(ProviderError):
    """Provider not configured (missing key, CI disabled, SDK missing)."""


class ProviderChainExhausted(ProviderError):
    """All providers in the chain failed."""

    def __init__(self, message: str, attempts: list | None = None) -> None:
        super().__init__(message)
        self.attempts = attempts or []


def classify_exception(exc: BaseException, provider: str) -> ProviderError:
    """Map arbitrary exceptions to ProviderError subclasses."""
    msg = str(exc).lower()
    if "timeout" in msg or "timed out" in msg:
        return ProviderTimeout(str(exc), provider=provider)
    if any(
        x in msg
        for x in (
            "quota",
            "usage limit",
            "resource_exhausted",
            "free_tier",
            "hit your limit",
        )
    ):
        return ProviderQuotaExhausted(str(exc), provider=provider)
    if any(x in msg for x in ("rate limit", "too many requests", "429")):
        return ProviderRateLimited(str(exc), provider=provider)
    return ProviderError(str(exc), provider=provider)


def is_fallback_eligible(err: ProviderError) -> bool:
    """Whether chain should try the next provider."""
    return isinstance(
        err,
        (ProviderQuotaExhausted, ProviderRateLimited, ProviderTimeout, ProviderUnavailable),
    )
