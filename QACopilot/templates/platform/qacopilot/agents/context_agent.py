"""Loads and synthesizes all project context files."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from ..core.context_loader import load_context, load_service_memory
from ..llm.phases import QA_PLAN_BASIC
from ..llm.router import get_provider_for_phase


class ContextAgent:
    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    def load(self, extra_files: Optional[List[Path]] = None) -> str:
        return load_context(extra_files=extra_files)

    def synthesize(self, question: str, service: Optional[str] = None) -> str:
        # Light tier: context Q&A → Haiku
        llm = get_provider_for_phase(QA_PLAN_BASIC, llm_override=self.llm_override)
        context = load_context()
        service_memory = load_service_memory(service) if service else ""

        prompt = (
            f"You have full access to the PG Automation project context.\n\n"
            f"### Project Context\n{context[:10000]}\n\n"
            f"### Service Memory\n{service_memory}\n\n"
            f"### Question\n{question}\n"
        )
        resp = llm.complete(prompt)
        return resp.text
