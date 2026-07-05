"""Offline provider used when no API key is configured.

This keeps the CLI usable in environments where LLM credentials are not available.
The output is heuristic and based on the prompt content (diff stat, changed files, etc.).
"""

from __future__ import annotations

import re
from typing import Optional

from .base import LLMProvider, LLMResponse, approximate_token_count


def _section(prompt: str, header: str) -> str:
    # Extract text after "### <header>" up to next "###" or end.
    m = re.search(rf"###\s+{re.escape(header)}\s*\n(.*?)(?=\n###\s+|\Z)", prompt, re.DOTALL)
    return (m.group(1).strip() if m else "").strip()

def _field(prompt: str, label: str) -> str:
    # Extract text after "**<label>:**" up to next blank line or another "**...:**" marker.
    m = re.search(rf"\*\*{re.escape(label)}:\*\*\s*\n(.*?)(?=\n\s*\n|\n\*\*|\Z)", prompt, re.DOTALL)
    return (m.group(1).strip() if m else "").strip()


class OfflineProvider(LLMProvider):
    provider_name = "offline"
    default_model = "heuristic"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        self.model = self.default_model

    def complete(self, prompt: str, system: Optional[str] = None, max_tokens: int = 8192) -> LLMResponse:
        changed_files = _section(prompt, "Changed Files") or _field(prompt, "Changed Files")
        diff_stat = _section(prompt, "Diff Stat") or _field(prompt, "Diff Stat")
        commit_log = _section(prompt, "Commit Log") or _field(prompt, "Commit Log")
        ticket_hint = ""
        m = re.search(r"ticket\s+([A-Z]+-\d+)", prompt)
        if m:
            ticket_hint = m.group(1)

        body = (
            f"LLM output unavailable ({self.reason}). Generated an offline best-effort summary.\n\n"
            "## What changed (best-effort)\n"
            "- Review the changed files and diff stat below; focus QA on the touched areas.\n\n"
            "## Changed files\n"
            f"{changed_files or '(not provided)'}\n\n"
            "## Diff stat\n"
            f"{diff_stat or '(not provided)'}\n\n"
            "## Commit log\n"
            f"{commit_log or '(not provided)'}\n\n"
            "## QA focus (best-effort)\n"
            "- Validate core happy paths for the impacted modules.\n"
            "- Add/verify negative tests around the touched validation/edge cases.\n"
            "- Regression: run impacted service suites and any shared/common modules.\n"
        )

        if ticket_hint:
            body = f"Ticket: {ticket_hint}\n\n" + body

        clipped = body[: max_tokens * 4]  # crude safeguard; tokens≈chars/4
        prompt_blob = (system or "") + "\n" + prompt
        return LLMResponse(
            text=clipped,
            provider=self.provider_name,
            model=self.model,
            input_tokens=approximate_token_count(prompt_blob),
            output_tokens=approximate_token_count(clipped),
        )
