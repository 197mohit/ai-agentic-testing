"""Parse context-test-agent markdown output into structured TestCase objects."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .config import get_platform_root, get_pgp_automation_java_test_root

DEFAULT_PACKAGE = "scripts"


@dataclass
class TestCase:
    class_name: str
    package: str
    method_name: str
    test_type: str
    priority: str
    precondition: str
    steps: List[str]
    assertion: str
    data_deps: str
    ticket_id: str = ""
    api_under_test: str = ""

    @property
    def fqn(self) -> str:
        return f"{self.package}.{self.class_name}"

    @property
    def java_file_path(self) -> Path:
        rel = self.package.replace(".", "/")
        return get_pgp_automation_java_test_root() / rel / f"{self.class_name}.java"


def _strip_markdown_ticks(s: str) -> str:
    """LLMs often wrap Class/Method in backticks — invalid in Java paths."""
    if not s:
        return s
    return s.replace("`", "").strip()


def _field(text: str, *keys: str) -> str:
    for key in keys:
        patterns = [
            rf"\*\*{re.escape(key)}:\*\*\s*(.+)",
            rf"-\s*\*\*{re.escape(key)}:\*\*\s*(.+)",
            rf"{re.escape(key)}:\s*(.+)",
        ]
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                return _strip_markdown_ticks(m.group(1).strip().rstrip("*").strip())
    return ""


def _steps(text: str) -> List[str]:
    steps_block = re.search(
        r"\*\*Steps?:\*\*(.+?)(?=\*\*|$)", text, re.IGNORECASE | re.DOTALL
    )
    if not steps_block:
        return []
    raw = steps_block.group(1)
    return [
        re.sub(r"^\d+[.)]\s*", "", line).strip()
        for line in raw.splitlines()
        if re.match(r"^\s*\d+[.)]", line)
    ]


def _resolve_package_and_class(raw_class: str):
    raw_class = _strip_markdown_ticks(raw_class)
    raw_class = re.sub(r"^com\.paytm\.pgpautomation\.", "scripts.", raw_class)
    parts = raw_class.split(".")
    if len(parts) == 1:
        return DEFAULT_PACKAGE, parts[0]
    return ".".join(parts[:-1]), parts[-1]


def _split_test_blocks(content: str) -> List[str]:
    section_match = re.search(
        r"###\s*(?:5\.?\s*)?NEW TEST CASES.+?(?=###\s*\d|###\s*6|$)",
        content,
        re.IGNORECASE | re.DOTALL,
    )
    body = section_match.group(0) if section_match else content
    blocks = re.split(r"(?=[-\*\s]*\*\*Class:\*\*)", body)
    return [b.strip() for b in blocks if "**Class:**" in b or "Class:" in b]


def parse(source) -> List[TestCase]:
    if isinstance(source, str):
        content = source
        ticket_id = ""
    else:
        source = Path(source)
        content = source.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"context_test_(PG-\d+)", source.name, re.IGNORECASE)
        ticket_id = m.group(1) if m else ""

    blocks = _split_test_blocks(content)
    cases: List[TestCase] = []
    for block in blocks:
        raw_class = _field(block, "Class", "class")
        if not raw_class:
            continue
        package, class_name = _resolve_package_and_class(raw_class)
        method_name = _strip_markdown_ticks(
            _field(block, "Method", "method").rstrip("()").strip()
        )
        if not method_name:
            continue
        cases.append(TestCase(
            class_name=class_name,
            package=package,
            method_name=method_name,
            test_type=_field(block, "Type", "type") or "API",
            priority=_field(block, "Priority", "priority") or "P1",
            precondition=_field(block, "Precondition", "precondition"),
            steps=_steps(block),
            assertion=_field(block, "Assertion", "assertion"),
            data_deps=_field(block, "Data Dependency", "Data", "data"),
            ticket_id=ticket_id,
            api_under_test=_field(block, "API Under Test"),
        ))
    return cases


def find_latest_output(ticket_id: str) -> Optional[Path]:
    outputs_dir = get_platform_root() / "outputs" / "context_test"
    if not outputs_dir.exists():
        return None
    pattern = f"context_test_{ticket_id}_*.md"
    matches = sorted(outputs_dir.glob(pattern), reverse=True)
    return matches[0] if matches else None
