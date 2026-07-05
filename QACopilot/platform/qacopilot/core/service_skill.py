"""Loads per-service skill files from skills/services/{service}/."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from .java_api_tier import ApiTier, max_lines_for_tier, resolve_java_api_paths

import yaml

from .config import get_platform_root, get_skill_key_for_service

logger = logging.getLogger(__name__)

SKILLS_ROOT = get_platform_root() / "skills" / "services"

_MAX_LINES_PER_FILE = 300


class ServiceSkill:
    """
    Represents the skill bundle for a single service.

    Loads four files from ``skills/services/{service}/``:
      - ``cookbook.md``         — compile-safe API patterns, forbidden symbols, response shapes
      - ``flows.md``            — business flows in test terms, state machine, edge cases
      - ``java-api-index.yaml`` — which pgp_automation Java files to inject into prompts
      - ``forbidden-tokens.yaml`` — service-specific banned patterns (merged with global list)

    Falls back gracefully when files are missing — callers get empty strings / empty lists,
    never exceptions.
    """

    def __init__(self, service: str) -> None:
        self.service = service
        self._dir = SKILLS_ROOT / service

    # ── existence check ────────────────────────────────────────────────────────

    @classmethod
    def exists(cls, service: str) -> bool:
        """Return True if a skill directory exists for this service."""
        return (SKILLS_ROOT / service).is_dir()

    # ── text content ──────────────────────────────────────────────────────────

    def cookbook(self) -> str:
        """Full cookbook text (untruncated). Empty string if not found."""
        return self._read("cookbook.md", label="cookbook")

    def flows(self) -> str:
        """Full flows text (untruncated). Empty string if not found."""
        return self._read("flows.md", label="flows")

    def paymode_cookbook(self) -> str:
        """Paymode-specific Java code patterns (``paymode-cookbook.md``).

        Contains exact compilable code for NB, CC, DC, Wallet, PostPaid, Hybrid, UPI.
        Empty string when file is absent — callers should concatenate with cookbook()
        rather than replacing it.
        """
        return self._read("paymode-cookbook.md", label="paymode-cookbook")

    def runtime_cheat_sheet(self) -> str:
        """Compact impl-time cheat sheet (``runtime-cheat-sheet.md``). Empty if not present."""
        return self._read("runtime-cheat-sheet.md", label="runtime-cheat-sheet")

    def validation_checklist(self) -> str:
        """Extract the ## VALIDATION CHECKLIST section from cookbook.md."""
        cb = self.cookbook()
        if "## VALIDATION CHECKLIST" not in cb:
            return ""
        return cb.split("## VALIDATION CHECKLIST", 1)[1].strip()

    # ── structured data ───────────────────────────────────────────────────────

    def java_api_index_raw(self) -> dict:
        """Parse java-api-index.yaml (includes optional ``minimal:`` block)."""
        path = self._dir / "java-api-index.yaml"
        if not path.exists():
            logger.debug("[skill:%s] java-api-index.yaml not found — empty index", self.service)
            return {}
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        except Exception as exc:
            logger.warning("[skill:%s] failed to parse java-api-index.yaml: %s", self.service, exc)
            return {}

    def java_api_index(self) -> Dict[str, List[str]]:
        """
        Parse java-api-index.yaml and return a dict with keys:
          api_classes, dto_classes, helper_classes, shared_classes, autumn_classes
        Each value is a list of relative paths (strings). Missing keys → empty list.
        """
        data = self.java_api_index_raw()
        result: Dict[str, List[str]] = {}
        for key in ("api_classes", "dto_classes", "helper_classes", "shared_classes", "autumn_classes"):
            val = data.get(key)
            result[key] = list(val) if val else []
        return result

    def forbidden_tokens(self) -> List[str]:
        """
        Load service-specific forbidden token strings (unconditional-only subset).

        Returns tokens where neither ``apply_if_also_present`` nor ``except_if_also_present``
        is set — those entries are enforced solely via ``forbidden_token_entries()`` /
        ``_scan_forbidden()`` conditional logic.

        Merge result with the global FORBIDDEN_TOKENS list where callers need a flat checklist.
        """
        return [
            e["token"]
            for e in self.forbidden_token_entries()
            if not e.get("apply_if_also_present") and not e.get("except_if_also_present")
        ]

    def forbidden_token_entries(self) -> List[dict]:
        """
        Load full forbidden-token entries.
        Fields: token, reason, apply_if_also_present (optional),
        except_if_also_present (optional), except_if_also_present_any (optional list).

        apply_if_also_present: ban only fires when this token is also in the same file.
        except_if_also_present: ban lifted when this substring is present.
        except_if_also_present_any: ban lifted when any listed substring is present.
        """
        path = self._dir / "forbidden-tokens.yaml"
        if not path.exists():
            return []
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
        except Exception as exc:
            logger.warning("[skill:%s] failed to parse forbidden-tokens.yaml: %s", self.service, exc)
            return []
        return [e for e in (data.get("forbidden") or []) if "token" in e]

    # ── Java source loading ───────────────────────────────────────────────────

    def load_java_api_sources(
        self,
        pgp_java_src: Path,
        autumn_java_src: Optional[Path] = None,
        *,
        tier: ApiTier = "full",
        compile_error: str = "",
        diff_text: str = "",
        changed_files: Optional[List[str]] = None,
        signatures_only: bool = False,
    ) -> str:
        """
        Load and return the Java source files listed in java-api-index.yaml.

        ``pgp_java_src``    — pgp_automation/src/main/java
        ``autumn_java_src`` — autumn/autumn/src/main/java (optional; skip if not found)

        *tier*:
          - ``minimal`` — compact index for first-pass impl (see YAML ``minimal:`` block)
          - ``repair``  — minimal + files referenced in compile output / diff
          - ``full``    — entire index (QA plan / context-test agents)

        *signatures_only*:
          When True, method bodies are stripped — only public/protected signatures,
          class declarations, imports, and constants are kept (~25% of original size).
          Lets the LLM see all API files without truncation.
          Use False for repair passes (LLM needs exact source to fix compile errors).

        Each file is line-capped per tier (150 minimal/repair, 300 full) when
        signatures_only=False.  When signatures_only=True the cap is not applied —
        signatures are already compact.
        """
        index_data = self.java_api_index_raw()
        if not index_data or _all_sections_empty(index_data):
            logger.debug("[skill:%s] empty java-api-index — no sources loaded", self.service)
            return f"(skill '{self.service}' has no java-api-index.yaml — Java sources unavailable)"

        # Merge learned overlay entries (P1) — canonical always wins, overlay appends only
        try:
            from ..skill_learning.skill_overlay_loader import merge_learned_into_index
            index_data = merge_learned_into_index(index_data, self.service, tier=tier)
        except Exception as _ol_exc:
            logger.debug("[skill:%s] overlay merge skipped: %s", self.service, _ol_exc)

        paths = resolve_java_api_paths(
                index_data,
                tier,
                compile_error=compile_error,
                diff_text=diff_text,
                changed_files=changed_files,
            )

        if not paths:
            return f"(skill '{self.service}' — no Java paths for tier={tier})"

        line_cap = max_lines_for_tier(tier)
        autumn_set = set(self.java_api_index().get("autumn_classes") or [])
        parts: List[str] = []
        for rel in paths:
            base = autumn_java_src if rel in autumn_set and autumn_java_src else pgp_java_src
            if rel in autumn_set and (not autumn_java_src or not autumn_java_src.exists()):
                parts.append(f"=== {rel} === (autumn root not found)\n")
                continue
            parts.append(_read_java_file(base, rel, max_lines=line_cap, signatures_only=signatures_only))

        logger.info(
            "[skill:%s] java_api tier=%s files=%d line_cap=%d signatures_only=%s",
            self.service,
            tier,
            len(paths),
            line_cap,
            signatures_only,
        )
        return "\n".join(p for p in parts if p)

    # ── combined prompt block ─────────────────────────────────────────────────

    def prompt_block(self) -> str:
        """
        Return a single formatted string containing cookbook + flows, ready for
        injection into a prompt as a dedicated section.

        Empty if both cookbook and flows are missing (service not yet onboarded).
        """
        cb = self.cookbook()
        fl = self.flows()
        if not cb and not fl:
            return f"(no skill found for service '{self.service}' — generic patterns only)"

        parts: List[str] = []
        if cb:
            parts.append(f"### SERVICE COOKBOOK: {self.service}\n{cb}")
        if fl:
            parts.append(f"### SERVICE FLOWS: {self.service}\n{fl}")
        return "\n\n---\n\n".join(parts)

    # ── private ───────────────────────────────────────────────────────────────

    def _read(self, filename: str, label: str) -> str:
        path = self._dir / filename
        if not path.exists():
            logger.warning("[skill:%s] %s not found at %s", self.service, label, path)
            return ""
        try:
            return path.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            logger.warning("[skill:%s] could not read %s: %s", self.service, filename, exc)
            return ""


# ── module-level helpers ───────────────────────────────────────────────────────

def get_skill(service: str) -> ServiceSkill:
    """Return a ServiceSkill for the given service, resolving skill_key from services.yaml.

    If the service has a ``skill_key`` entry in configs/services.yaml, that key is
    used as the skill directory name.  Falls back to the raw service name so callers
    that pass a skill key directly still work.
    """
    skill_key = get_skill_key_for_service(service)
    return ServiceSkill(skill_key)


def skill_exists(service: str) -> bool:
    """Return True if a skill directory exists for this service, resolving skill_key.

    Use this instead of ``ServiceSkill.exists(service)`` — the classmethod does NOT
    go through the skill_key resolver, so it breaks when the services.yaml slug
    differs from the skill directory name.
    """
    return get_skill(service)._dir.is_dir()


def list_available_services() -> List[str]:
    """Return service names that have a skill directory."""
    if not SKILLS_ROOT.is_dir():
        return []
    return sorted(
        d.name for d in SKILLS_ROOT.iterdir()
        if d.is_dir() and not d.name.startswith("_")
    )


# ── file-level helper (module-private) ────────────────────────────────────────

def _all_sections_empty(index_data: dict) -> bool:
    for key in ("api_classes", "dto_classes", "helper_classes", "shared_classes", "autumn_classes"):
        if index_data.get(key):
            return False
    minimal = index_data.get("minimal")
    if isinstance(minimal, dict):
        for key in ("api_classes", "dto_classes", "helper_classes", "shared_classes", "autumn_classes"):
            if minimal.get(key):
                return False
    return True


def _read_java_file(
    base: Path,
    rel: str,
    max_lines: int = _MAX_LINES_PER_FILE,
    signatures_only: bool = False,
) -> str:
    path = base / rel
    if not path.exists():
        logger.debug("Java source not found: %s/%s", base, rel)
        return f"=== {rel} === (file not found)\n"
    try:
        source = path.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        logger.warning("Could not read %s: %s", path, exc)
        return f"=== {rel} === (read error: {exc})\n"

    if signatures_only:
        from .java_signature_extractor import extract_public_signatures
        content = extract_public_signatures(source)
        return f"=== {rel} ===\n{content}\n"

    lines = source.splitlines()
    cap = max(40, max_lines)
    excerpt = "\n".join(lines[:cap])
    tail = (
        f"\n  ... ({len(lines) - cap} more lines truncated)"
        if len(lines) > cap
        else ""
    )
    return f"=== {rel} ===\n{excerpt}{tail}\n"
