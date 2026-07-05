"""
Safety guardrails for the Jenkins agent.

Prevents the agent from performing dangerous or unauthorized actions
by enforcing allowlists, rate limits, and human-in-the-loop approval
for protected jobs.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Callable

from config import SafetyConfig

logger = logging.getLogger(__name__)


class GuardrailError(Exception):
    """Raised when an action is blocked by a guardrail."""


ApprovalFn = Callable[[str, dict | None], bool]


def _terminal_approval(job_name: str, params: dict | None) -> bool:
    """Default approval via stdin — used when no custom callback is given."""
    print(f"\n{'='*60}")
    print(f"  APPROVAL REQUIRED — protected job")
    print(f"  Job:    {job_name}")
    print(f"  Params: {params or '{}'}")
    print(f"{'='*60}")
    answer = input("  Type 'yes' to approve, anything else to deny: ").strip().lower()
    return answer == "yes"


class Guardrails:
    def __init__(self, cfg: SafetyConfig, approval_fn: ApprovalFn | None = None):
        self.allowed_jobs = set(cfg.allowed_jobs)
        self.protected_jobs = set(cfg.protected_jobs)
        self.max_triggers_per_minute = cfg.max_triggers_per_minute
        self._trigger_timestamps: deque[float] = deque()
        self._approve = approval_fn or _terminal_approval

    def check_job_allowed(self, job_name: str) -> None:
        """Raise if the job is not in the allowlist (when an allowlist is configured)."""
        if self.allowed_jobs and job_name not in self.allowed_jobs:
            logger.warning("Blocked job '%s' — not in allowlist", job_name)
            raise GuardrailError(
                f"Job '{job_name}' is not in the allowed jobs list. "
                f"Allowed: {sorted(self.allowed_jobs)}"
            )

    def check_rate_limit(self) -> None:
        """Raise if trigger rate exceeds the configured limit."""
        now = time.time()
        cutoff = now - 60
        while self._trigger_timestamps and self._trigger_timestamps[0] < cutoff:
            self._trigger_timestamps.popleft()

        if len(self._trigger_timestamps) >= self.max_triggers_per_minute:
            logger.warning("Rate limit exceeded: %d triggers/minute", self.max_triggers_per_minute)
            raise GuardrailError(
                f"Rate limit exceeded: {self.max_triggers_per_minute} triggers/minute. "
                "Wait before triggering more builds."
            )
        self._trigger_timestamps.append(now)

    def requires_approval(self, job_name: str) -> bool:
        """Return True if the job needs human confirmation before triggering."""
        return job_name in self.protected_jobs

    def request_approval(self, job_name: str, params: dict | None) -> bool:
        """Delegate to the configured approval callback."""
        return self._approve(job_name, params)

    def authorize_trigger(self, job_name: str, params: dict | None = None) -> None:
        """
        Run all pre-trigger checks. Raises GuardrailError or blocks
        for approval as needed.
        """
        self.check_job_allowed(job_name)
        self.check_rate_limit()
        if self.requires_approval(job_name):
            if not self.request_approval(job_name, params):
                raise GuardrailError(f"Human denied approval for '{job_name}'")

    def authorize_abort(self, job_name: str, build_number: int) -> None:
        """
        Run pre-abort checks. Protected jobs require human approval
        before aborting builds.
        """
        self.check_job_allowed(job_name)
        if self.requires_approval(job_name):
            if not self.request_approval(
                job_name, {"action": "abort", "build_number": build_number}
            ):
                raise GuardrailError(
                    f"Human denied abort approval for '{job_name}' #{build_number}"
                )
