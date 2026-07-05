"""Formats and writes structured platform outputs."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from .file_utils import write_output


def write_diff_summary(ticket: str, summary: str, stat: str, files: List[str]) -> Path:
    content = f"# Diff Summary: {ticket}\n\n## Stat\n```\n{stat}\n```\n\n## Changed Files\n"
    content += "\n".join(f"- `{f}`" for f in files)
    content += f"\n\n## AI Summary\n{summary}"
    return write_output(f"diff_{ticket}", content, subdir="diffs")


def write_qa_plan(ticket: str, plan: str) -> Path:
    content = f"# QA Plan: {ticket}\n\n{plan}"
    return write_output(f"qa_plan_{ticket}", content, subdir="qa_plans")


def write_coverage_report(service: str, report: str) -> Path:
    content = f"# Coverage Report: {service}\n\n{report}"
    return write_output(f"coverage_{service}", content, subdir="coverage")


def write_context_test_report(ticket: str, report: str) -> Path:
    content = f"# Context Test Analysis: {ticket}\n\n{report}"
    return write_output(f"context_test_{ticket}", content, subdir="context_test")


def write_test_cases_reviewed(ticket: str, body: str) -> Path:
    """Write a clean point-wise test-cases-reviewed summary file.

    Saved to outputs/context_test/test_cases_reviewed_{ticket}_{ts}.md
    Used as the Jira comment source after Knowledge_Building completes.
    """
    content = f"# Test Cases Reviewed — {ticket}\n\n{body}"
    return write_output(f"test_cases_reviewed_{ticket}", content, subdir="context_test")
