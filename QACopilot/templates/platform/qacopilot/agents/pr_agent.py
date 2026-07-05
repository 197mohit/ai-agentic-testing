"""Generates PR diffs and LLM-powered diff summaries."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from ..core.config import get_service_config
from ..core.context_loader import load_framework_context
from ..core.diff_summary_prompt import build_diff_summary_prompt
from ..core.git_client import GitClient
from ..llm.phases import DIFF_SUMMARY
from ..llm.router import get_provider_for_phase
from ..utils.output_writer import write_diff_summary


class PRAgent:
    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    def generate_diff(self, service: str, base_branch: Optional[str] = None, run_id: Optional[str] = None) -> dict:
        git = GitClient.for_service(service, run_id=run_id)
        svc_cfg = get_service_config(service) or {}
        base = base_branch or svc_cfg.get("base_branch", "master")
        base_ref = git.resolve_diff_base(base)

        stat = git.diff(base_ref)
        full = git.diff_full(base_ref)
        files = git.changed_files(base_ref)
        log = git.log(base_ref)

        return {
            "service": service,
            "base_branch": base,
            "diff_base_ref": base_ref,
            "stat": stat,
            "full_diff": full,
            "changed_files": files,
            "commit_log": log,
        }

    def summarize(self, ticket: str, service: str, base_branch: Optional[str] = None) -> Path:
        diff_data = self.generate_diff(service, base_branch)
        llm = get_provider_for_phase(DIFF_SUMMARY, llm_override=self.llm_override)

        context = load_framework_context()
        prompt = build_diff_summary_prompt(
            ticket,
            framework_context=context,
            changed_files=diff_data["changed_files"],
            diff_stat=diff_data["stat"],
            full_diff=diff_data["full_diff"],
            commit_log=diff_data.get("commit_log", ""),
            extended=True,
        )
        resp = llm.complete(prompt)
        return write_diff_summary(ticket, resp.text, diff_data["stat"], diff_data["changed_files"])
