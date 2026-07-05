"""Reads and writes structured service memory markdown files.

Format (memory/{service}.md):
  ---
  service: <name>
  last_updated: YYYY-MM-DD
  version: 1.0
  ---

  ## Known Good Patterns
  ## Known Bad Patterns
  ## Ticket History        ← append-only, never rewritten by LLM
  ## Open Observations
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

from ..core.context_loader import load_framework_context, load_service_memory
from ..core.git_client import GitClient
from ..core.config import get_service_config
from ..llm.phases import MEMORY_UPDATE
from ..llm.router import get_provider_for_phase
from ..utils.file_utils import write_memory, read_memory

_SECTIONS = ("Known Good Patterns", "Known Bad Patterns", "Ticket History", "Open Observations")

_EMPTY_TEMPLATE = """\
## Known Good Patterns
<!-- Things that work and should be reused -->
(none yet)

## Known Bad Patterns
<!-- Things that fail at compile or runtime -->
(none yet)

## Ticket History
<!-- One line per ticket, most recent first — auto-appended, never edited by LLM -->

## Open Observations
<!-- Things observed but not yet confirmed patterns -->
(none yet)
"""


# ── frontmatter helpers ────────────────────────────────────────────────────────

def _parse_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Split YAML frontmatter from body. Returns (meta_dict, body_text)."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    fm_block = text[3:end].strip()
    body = text[end + 4:].lstrip("\n")
    meta: Dict[str, str] = {}
    for line in fm_block.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
    return meta, body


def _build_frontmatter(service: str, meta: Dict[str, str]) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        version = round(float(meta.get("version", "1.0")) + 0.1, 1)
    except ValueError:
        version = 1.0
    return (
        f"---\n"
        f"service: {service}\n"
        f"last_updated: {today}\n"
        f"version: {version}\n"
        f"---\n\n"
    )


# ── section helpers ────────────────────────────────────────────────────────────

def _parse_sections(body: str) -> Dict[str, str]:
    """Split body into {section_name: content} for the 4 known sections."""
    result: Dict[str, str] = {s: "" for s in _SECTIONS}
    pattern = r"##\s+(" + "|".join(re.escape(s) for s in _SECTIONS) + r")\s*\n"
    parts = re.split(pattern, body)
    # parts: [pre, name1, content1, name2, content2, ...]
    i = 1
    while i + 1 < len(parts):
        name = parts[i].strip()
        content = parts[i + 1]
        # Strip everything from the next ## heading onwards (safety guard)
        content = re.split(r"\n##\s", content)[0]
        if name in result:
            result[name] = content.strip()
        i += 2
    return result


def _build_body(sections: Dict[str, str]) -> str:
    parts = []
    for name in _SECTIONS:
        content = sections.get(name, "").strip() or "(none yet)"
        parts.append(f"## {name}\n{content}")
    return "\n\n".join(parts) + "\n"




# ── ticket history ─────────────────────────────────────────────────────────────

def _append_ticket_entry(history: str, ticket_id: str, note: str = "") -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    note_part = f": {note}" if note else ""
    entry = f"- {ticket_id} ({today}){note_part}"
    lines = [l for l in history.splitlines() if l.strip()]
    # Deduplicate — don't add the same ticket twice on the same day
    if any(ticket_id in l and today in l for l in lines):
        return history
    return entry + ("\n" + "\n".join(lines) if lines else "")


class MemoryAgent:
    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    def read(self, service: str) -> str:
        content = read_memory(service)
        if not content:
            return f"No memory file found for '{service}'. Run `memory update {service}` to create one."
        return content

    def update(
        self,
        service: str,
        ticket_id: Optional[str] = None,
        ticket_note: str = "",
    ) -> Path:
        """Update service memory file.

        Args:
            service:     Service name (maps to memory/{service}.md).
            ticket_id:   Jira ticket ID — appended to Ticket History (programmatic, not LLM).
            ticket_note: Optional short note appended alongside ticket_id.

        Note: compile-repair patterns are intentionally NOT stored here.
        Recurring compile symbols are tracked via skill_feedback.json and surfaced
        in learned_hints (impl prompt) — storing them in memory too was duplication.
        """
        # Light tier: memory update is summarization → Haiku
        llm = get_provider_for_phase(MEMORY_UPDATE, llm_override=self.llm_override)
        # load_framework_context() instead of load_context() — avoids loading the full
        # mega-blob (cookbook + all memory files + docs/*.md) which gets truncated to
        # 4000 chars anyway. Framework context (mdc only) is what the LLM needs to
        # understand naming conventions when writing Known Good/Bad Patterns.
        framework_context = load_framework_context()
        existing_raw = load_service_memory(service)

        # Parse existing structured memory (or start fresh)
        if existing_raw and existing_raw.strip():
            meta, body = _parse_frontmatter(existing_raw)
            sections = _parse_sections(body)
        else:
            meta = {"version": "0.9"}  # will be bumped to 1.0 by _build_frontmatter
            sections = _parse_sections(_EMPTY_TEMPLATE)

        # Preserve ticket history — never passed to LLM
        preserved_history = sections.get("Ticket History", "")

        repo_available = True
        try:
            git = GitClient.for_service(service)
            svc_cfg = get_service_config(service) or {}
            base = svc_cfg.get("base_branch", "master")
            recent_changes = git.log(base, n=10)
            changed_files = git.changed_files(base)
        except (FileNotFoundError, RuntimeError):
            recent_changes = ""
            changed_files = []
            repo_available = False

        if not repo_available:
            # No signal to learn from — skip LLM rewrite to avoid overwriting
            # existing patterns with hallucinated content.
            if ticket_id:
                preserved_history = _append_ticket_entry(preserved_history, ticket_id, ticket_note)
            sections["Ticket History"] = preserved_history
            content = _build_frontmatter(service, meta) + _build_body(sections)
            return write_memory(service, content)

        # LLM only rewrites these three sections — Ticket History stays untouched
        prompt = (
            f"You are maintaining a structured QA memory file for the '{service}' service "
            f"in the Paytm Payment Gateway ecosystem.\n\n"
            f"### Global Context\n{framework_context[:4000]}\n\n"
            f"### Current Known Good Patterns\n{sections.get('Known Good Patterns', '(none yet)')}\n\n"
            f"### Current Known Bad Patterns\n{sections.get('Known Bad Patterns', '(none yet)')}\n\n"
            f"### Current Open Observations\n{sections.get('Open Observations', '(none yet)')}\n\n"
            f"### Recent Git Changes\n{recent_changes}\n\n"
            f"### Recently Changed Files\n"
            + "\n".join(f"- {f}" for f in changed_files)
            + "\n\n"
            "Update ONLY the three sections below. Be specific — reference actual class names, "
            "method signatures, and field names from the git changes. "
            "Do NOT invent ticket IDs or dates.\n\n"
            "## Known Good Patterns\n"
            "<!-- Things that work and should be reused -->\n\n"
            "## Known Bad Patterns\n"
            "<!-- Things that fail at compile or runtime — learned from actual runs -->\n\n"
            "## Open Observations\n"
            "<!-- Things observed but not yet confirmed patterns -->\n"
        )

        resp = llm.complete(prompt)
        llm_sections = _parse_sections(resp.text)

        # Merge: LLM output for 3 sections, preserved history for Ticket History
        sections["Known Good Patterns"] = llm_sections.get("Known Good Patterns") or sections["Known Good Patterns"]
        sections["Known Bad Patterns"] = llm_sections.get("Known Bad Patterns") or sections["Known Bad Patterns"]
        sections["Open Observations"] = llm_sections.get("Open Observations") or sections["Open Observations"]

        # Append ticket entry (programmatically, not by LLM)
        if ticket_id:
            preserved_history = _append_ticket_entry(preserved_history, ticket_id, ticket_note)
        sections["Ticket History"] = preserved_history

        content = _build_frontmatter(service, meta) + _build_body(sections)
        return write_memory(service, content)
