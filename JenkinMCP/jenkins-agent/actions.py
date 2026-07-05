"""
Shared write-action logic — single source of truth for guarded Jenkins operations.

Both the Gemini CLI dispatcher and the MCP server use this class so that
cascade-param filling, guardrail checks, and client calls live in one place.
Adding a new safety rule or cascade param only needs to happen here.
"""

from __future__ import annotations

from jenkins_client import JenkinsClient
from guardrails import Guardrails
from cascade_rules import fill_reactive_params


class JenkinsActions:
    def __init__(
        self,
        client: JenkinsClient,
        guardrails: Guardrails,
        cascade_rules: dict,
    ):
        self._client = client
        self._guardrails = guardrails
        self._cascade_rules = cascade_rules

    def trigger_build(self, job_name: str, params: dict) -> dict:
        """Fill cascade params → enforce guardrails → trigger build."""
        params = fill_reactive_params(params, self._cascade_rules)
        self._guardrails.authorize_trigger(job_name, params)
        return self._client.trigger_build(job_name, params)

    def abort_build(self, job_name: str, build_number: int) -> dict:
        """Enforce guardrails → abort build."""
        self._guardrails.authorize_abort(job_name, build_number)
        return self._client.abort_build(job_name, build_number)
