"""Analyzes test coverage gaps for a service."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..core.config import (
    get_monorepo_root,
    get_pgp_automation_java_test_root,
    get_pgp_automation_root,
    get_service_config,
)
from ..core.context_loader import load_context, load_service_memory
from ..core.git_client import GitClient
from ..llm.phases import DIFF_SUMMARY
from ..llm.router import get_provider_for_phase
from ..utils.output_writer import write_coverage_report


def _automation_root_for_relative_paths() -> Path:
    mono = get_monorepo_root()
    if mono:
        return mono
    return get_pgp_automation_root().parent


def _scan_test_files(service: str) -> str:
    test_root = get_pgp_automation_java_test_root(service)
    if not test_root.exists():
        return "pgp_automation test directory not found."
    root = _automation_root_for_relative_paths()
    files = sorted(test_root.rglob("*.java"))
    lines = []
    for f in files[:200]:
        try:
            lines.append(str(f.relative_to(root)))
        except ValueError:
            lines.append(str(f))
    return "\n".join(lines)


class CoverageAgent:
    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    def analyze(self, service: str) -> Path:
        # Light tier: coverage analysis is summarization → Haiku
        llm = get_provider_for_phase(DIFF_SUMMARY, llm_override=self.llm_override)
        context = load_context()
        service_memory = load_service_memory(service)
        existing_tests = _scan_test_files(service)

        try:
            git = GitClient.for_service(service)
            svc_cfg = get_service_config(service) or {}
            base = svc_cfg.get("base_branch", "master")
            changed_files = git.changed_files(base)
        except (FileNotFoundError, RuntimeError):
            changed_files = []

        prompt = (
            f"You are a QA coverage analyst for Paytm PG.\n\n"
            f"### Global Context\n{context[:5000]}\n\n"
            f"### Service Memory: {service}\n{service_memory}\n\n"
            f"### Existing Test Files\n{existing_tests}\n\n"
            f"### Recently Changed Files in {service}\n" +
            "\n".join(f"- {f}" for f in changed_files) + "\n\n"
            "Analyze coverage gaps and provide:\n"
            "## 1. Currently Covered Flows\n"
            "## 2. Coverage Gaps (not automated)\n"
            "## 3. High Risk Uncovered Scenarios\n"
            "## 4. Recommended New Test Cases (with class name suggestions)\n"
            "## 5. Priority Ranking\n"
        )
        resp = llm.complete(prompt)
        return write_coverage_report(service, resp.text)
