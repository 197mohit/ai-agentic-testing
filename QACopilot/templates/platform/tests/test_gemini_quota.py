"""Gemini free-tier quota detection — avoid burning retries on daily cap."""
from qacopilot.llm.gemini_provider import (
    gemini_retry_delay_seconds,
    is_gemini_quota_exhausted,
)


def test_daily_free_tier_quota_detected():
    err = (
        "429 RESOURCE_EXHAUSTED: Quota exceeded for metric: "
        "generativelanguage.googleapis.com/generate_content_free_tier_requests, "
        "limit: 20, model: gemini-2.5-flash"
    )
    assert is_gemini_quota_exhausted(Exception(err)) is True


def test_rpm_429_not_daily_quota():
    err = "429 RESOURCE_EXHAUSTED Please retry in 12.5s."
    assert is_gemini_quota_exhausted(Exception(err)) is False


def test_retry_delay_parsed():
    err = "Please retry in 27.124239687s."
    assert 28.0 <= gemini_retry_delay_seconds(Exception(err)) <= 29.0
