"""Tests for safety guardrails."""

import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from config import SafetyConfig
from guardrails import Guardrails, GuardrailError


def _make_config(**overrides):
    defaults = {
        "allowed_jobs": [],
        "protected_jobs": [],
        "max_triggers_per_minute": 10,
        "aws_account_id": "",
    }
    defaults.update(overrides)
    return SafetyConfig(**defaults)


class TestJobAllowlist:
    def test_allows_any_job_when_empty(self):
        g = Guardrails(_make_config(allowed_jobs=[]))
        g.check_job_allowed("any-job")

    def test_allows_listed_job(self):
        g = Guardrails(_make_config(allowed_jobs=["job-a", "job-b"]))
        g.check_job_allowed("job-a")

    def test_blocks_unlisted_job(self):
        g = Guardrails(_make_config(allowed_jobs=["job-a"]))
        with pytest.raises(GuardrailError, match="not in the allowed"):
            g.check_job_allowed("job-b")


class TestRateLimit:
    def test_allows_within_limit(self):
        g = Guardrails(_make_config(max_triggers_per_minute=3))
        g.check_rate_limit()
        g.check_rate_limit()
        g.check_rate_limit()

    def test_blocks_over_limit(self):
        g = Guardrails(_make_config(max_triggers_per_minute=2))
        g.check_rate_limit()
        g.check_rate_limit()
        with pytest.raises(GuardrailError, match="Rate limit exceeded"):
            g.check_rate_limit()

    def test_resets_after_window(self):
        g = Guardrails(_make_config(max_triggers_per_minute=1))
        g.check_rate_limit()
        g._trigger_timestamps[0] = time.time() - 61
        g.check_rate_limit()


class TestApproval:
    def test_non_protected_does_not_require_approval(self):
        g = Guardrails(_make_config(protected_jobs=["prod-deploy"]))
        assert not g.requires_approval("staging-deploy")

    def test_protected_requires_approval(self):
        g = Guardrails(_make_config(protected_jobs=["prod-deploy"]))
        assert g.requires_approval("prod-deploy")

    def test_authorize_trigger_denied_raises(self):
        g = Guardrails(_make_config(protected_jobs=["prod-deploy"]))
        with patch.object(g, "request_approval", return_value=False):
            with pytest.raises(GuardrailError, match="denied approval"):
                g.authorize_trigger("prod-deploy", {})

    def test_authorize_trigger_approved_passes(self):
        g = Guardrails(_make_config(protected_jobs=["prod-deploy"]))
        with patch.object(g, "request_approval", return_value=True):
            g.authorize_trigger("prod-deploy", {})


class TestAbortGuardrail:
    def test_abort_unprotected_job_passes(self):
        g = Guardrails(_make_config(protected_jobs=["prod-deploy"]))
        g.authorize_abort("staging-deploy", 42)

    def test_abort_protected_job_denied_raises(self):
        g = Guardrails(_make_config(protected_jobs=["prod-deploy"]))
        with patch.object(g, "request_approval", return_value=False):
            with pytest.raises(GuardrailError, match="denied abort"):
                g.authorize_abort("prod-deploy", 42)

    def test_abort_protected_job_approved_passes(self):
        g = Guardrails(_make_config(protected_jobs=["prod-deploy"]))
        with patch.object(g, "request_approval", return_value=True):
            g.authorize_abort("prod-deploy", 42)

    def test_abort_blocked_by_allowlist(self):
        g = Guardrails(_make_config(allowed_jobs=["job-a"]))
        with pytest.raises(GuardrailError, match="not in the allowed"):
            g.authorize_abort("job-b", 1)
