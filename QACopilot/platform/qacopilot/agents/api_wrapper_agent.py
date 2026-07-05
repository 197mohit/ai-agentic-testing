"""ApiWrapperAgent — Phase 0: detect missing pgp_automation API wrappers and generate them.

Problem:
  Dev service (e.g. instaproxy) adds/changes a REST endpoint.
  pgp_automation has no wrapper class for it yet.
  ScaffoldAgent hallucinates class names or fails to compile.

Solution (this agent):
  1. Inspect changed_files from the diff — find Controller/Resource classes.
  2. For each candidate, check if pgp_automation already has a wrapper.
  3. Batch-send candidates to LLM with existing wrapper examples + BaseApi pattern.
  4. Parse response → write Java wrapper to pgp_automation/src/main/java/ + audit copy.
  5. Append new file paths to skills/services/{service}/java-api-index.yaml.

Integration:
  Called from scaffold_helpers.run_scaffold_stage_from_qa_payload() BEFORE ScaffoldAgent.run().
  Non-critical: any exception is caught and logged; scaffold proceeds without wrappers.

Output locations:
  - pgp_automation/src/main/java/com/paytm/api/{ServiceDir}/{ClassName}.java   (main)
  - QACopilot/outputs/api_wrappers/{service}/{ClassName}.java                  (audit)
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────────

# Controller heuristic: class name suffix or annotation signals an HTTP endpoint.
_CONTROLLER_SUFFIXES = ("Controller", "Resource", "Endpoint", "Handler")
_CONTROLLER_ANNOTATIONS = (
    "@RestController",
    "@Controller",
    "@RequestMapping",
    "@FeignClient",
)

# Max source chars we read from a single service file for the LLM prompt.
_MAX_FILE_SOURCE_CHARS = 3000

# Max total chars for all candidate file sources sent to LLM.
_MAX_TOTAL_SOURCE_CHARS = 12000

# Response block delimiters produced by the LLM.
_WRAPPER_START_RE = re.compile(r"=== WRAPPER:\s*(.+?)\s*===")
_WRAPPER_CODE_RE = re.compile(r"```java\s*(.*?)```", re.DOTALL)
_SKIP_START_RE = re.compile(r"=== SKIP:\s*(.+?)\s*===")
_NO_WRAPPERS_NEEDED = "NO_WRAPPERS_NEEDED"


# ── Data classes ───────────────────────────────────────────────────────────────

@dataclass
class GeneratedWrapper:
    """One successfully generated API wrapper."""
    class_name: str
    relative_path: str          # relative to pgp_automation/src/main/java
    java_code: str
    source_service_file: str    # which service file prompted this
    pgp_path: Optional[Path] = None   # absolute path in pgp_automation (after write)
    audit_path: Optional[Path] = None  # absolute path in outputs/api_wrappers/


@dataclass
class ApiWrapperResult:
    """Result of one ApiWrapperAgent.detect_and_generate() call."""
    generated_wrappers: List[GeneratedWrapper] = field(default_factory=list)
    skipped_files: List[Tuple[str, str]] = field(default_factory=list)  # (file, reason)
    skipped_reason: Optional[str] = None   # why the whole run was skipped
    index_updated: bool = False
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0


# ── Agent ──────────────────────────────────────────────────────────────────────

class ApiWrapperAgent:
    """Generates missing pgp_automation REST API wrapper classes for changed service files."""

    def __init__(self, llm_override: Optional[str] = None) -> None:
        self.llm_override = llm_override

    # ── Public API ─────────────────────────────────────────────────────────────

    def detect_and_generate(
        self,
        service: str,
        changed_files: List[str],
        diff_text: str = "",
        run_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> ApiWrapperResult:
        """Main entry point — detect candidates, call LLM, write wrappers.

        Args:
            service:       Service key (e.g. "insta")
            changed_files: Relative paths of files changed in this diff
                           (relative to service repo root, e.g. instaproxy-core/…)
            diff_text:     Raw git diff text for additional context
            run_id:        Pipeline run ID (for logging)
            dry_run:       If True, generate code but do NOT write files or update index.
        """
        run_tag = f"[{run_id[:8]}] " if run_id else ""
        result = ApiWrapperResult()

        # ── Step 1: filter candidates ──────────────────────────────────────────
        candidates = self._filter_controller_candidates(service, changed_files)
        if not candidates:
            logger.info(
                "%sApiWrapperAgent: no controller/resource candidates in %d changed file(s) — skipping",
                run_tag, len(changed_files),
            )
            result.skipped_reason = "no controller/resource files in diff"
            return result

        logger.info(
            "%sApiWrapperAgent: %d controller candidate(s) found for service=%s",
            run_tag, len(candidates), service,
        )

        # ── Step 2: check which ones already have wrappers ─────────────────────
        uncovered = self._filter_uncovered(service, candidates)
        if not uncovered:
            logger.info(
                "%sApiWrapperAgent: all %d candidate(s) already have pgp_automation wrappers",
                run_tag, len(candidates),
            )
            result.skipped_reason = "all candidates already have wrappers"
            return result

        logger.info(
            "%sApiWrapperAgent: %d uncovered endpoint(s) need wrappers",
            run_tag, len(uncovered),
        )

        # ── Step 3: build prompt ───────────────────────────────────────────────
        prompt = self._build_prompt(service, uncovered)

        # ── Step 4: call LLM ───────────────────────────────────────────────────
        from ..llm.phases import API_WRAPPER_GENERATION
        from ..llm.router import get_provider_for_phase

        llm = get_provider_for_phase(API_WRAPPER_GENERATION, llm_override=self.llm_override)
        logger.info(
            "%sApiWrapperAgent: calling LLM for %d file(s), prompt=%d chars",
            run_tag, len(uncovered), len(prompt),
        )
        try:
            resp = llm.complete(prompt, max_tokens=4096)
        except Exception as exc:
            logger.warning("%sApiWrapperAgent: LLM call failed — %s", run_tag, exc)
            result.skipped_reason = f"LLM error: {exc}"
            return result

        result.llm_input_tokens = resp.input_tokens
        result.llm_output_tokens = resp.output_tokens

        # ── Step 5: parse response ─────────────────────────────────────────────
        generated, skipped = self._parse_response(resp.text, uncovered)
        result.skipped_files = skipped

        if not generated:
            logger.info("%sApiWrapperAgent: LLM returned no wrappers to generate", run_tag)
            result.skipped_reason = "LLM indicated no new wrappers needed"
            return result

        # ── Step 6: write files ────────────────────────────────────────────────
        if not dry_run:
            self._write_wrappers(service, generated, run_tag)
            self._update_index(service, generated, run_tag)
            result.index_updated = True

        result.generated_wrappers = generated
        logger.info(
            "%sApiWrapperAgent done: %d wrapper(s) generated, %d skipped, index_updated=%s",
            run_tag, len(generated), len(skipped), result.index_updated,
        )
        return result

    # ── Step 1: filter controller candidates ───────────────────────────────────

    def _filter_controller_candidates(
        self, service: str, changed_files: List[str]
    ) -> List[str]:
        """Return changed Java files that look like HTTP controllers/endpoints."""
        from ..core.context_loader import get_service_repo_path

        repo_path = get_service_repo_path(service)
        if not repo_path.exists():
            logger.debug("ApiWrapperAgent: repo not found for service=%s", service)
            return []

        candidates: List[str] = []
        for rel_path in changed_files:
            if not rel_path.endswith(".java"):
                continue
            # Skip test files and non-source paths
            if any(skip in rel_path for skip in ("/test/", "Test.java", "Spec.java")):
                continue

            class_name = Path(rel_path).stem

            # Heuristic 1: class name ends with a controller suffix
            if any(class_name.endswith(s) for s in _CONTROLLER_SUFFIXES):
                candidates.append(rel_path)
                continue

            # Heuristic 2: check first 2KB of file for Spring/REST annotations
            full_path = repo_path / rel_path
            if not full_path.exists():
                alt = repo_path / rel_path.lstrip("/")
                full_path = alt if alt.exists() else None  # type: ignore[assignment]
            if full_path and full_path.exists():
                try:
                    header = full_path.read_text(encoding="utf-8", errors="ignore")[:2000]
                    if any(ann in header for ann in _CONTROLLER_ANNOTATIONS):
                        candidates.append(rel_path)
                except OSError:
                    pass

        return candidates

    # ── Step 2: check existing wrapper coverage ────────────────────────────────

    def _filter_uncovered(self, service: str, candidates: List[str]) -> List[str]:
        """Remove candidates that already have pgp_automation wrappers.

        Strategy: compare controller class name stem (case-insensitive) against
        all Java files in pgp_automation/src/main/java/com/paytm/api/.
        Conservative: only skip if names match; if uncertain, include (LLM decides).
        """
        try:
            from ..core.config import get_pgp_automation_java_main_root
            api_root = get_pgp_automation_java_main_root(service) / "com" / "paytm" / "api"
            if not api_root.exists():
                return candidates  # can't tell → include all

            existing_names = {
                java_file.stem.lower()
                for java_file in api_root.rglob("*.java")
            }
        except Exception:
            return candidates  # can't tell → include all

        def _normalize(name: str) -> str:
            """Strip controller/resource/handler suffixes for comparison."""
            for suffix in ("controller", "resource", "endpoint", "handler"):
                name = name.replace(suffix, "")
            # Also strip common wrapper suffixes from pgp_automation side
            for suffix in ("api", "request", "response"):
                name = name.replace(suffix, "")
            return name.strip()

        uncovered: List[str] = []
        for rel_path in candidates:
            stem = Path(rel_path).stem.lower()
            normalized_stem = _normalize(stem)
            # Build normalized set for comparison
            normalized_existing = {_normalize(n) for n in existing_names}
            # Check for exact or partial name match after normalization
            matched = (
                stem in existing_names                                  # exact match
                or normalized_stem in normalized_existing               # normalized match
                or any(stem in existing for existing in existing_names)  # substring
                or any(existing in stem for existing in existing_names)  # reverse substring
            )
            if matched:
                logger.debug(
                    "ApiWrapperAgent: '%s' matched existing wrapper — skip", Path(rel_path).stem
                )
            else:
                uncovered.append(rel_path)

        return uncovered

    # ── Step 3: build LLM prompt ───────────────────────────────────────────────

    def _build_prompt(self, service: str, uncovered_files: List[str]) -> str:
        from ..core.context_loader import get_service_repo_path
        from ..core.java_signature_extractor import extract_public_signatures

        repo_path = get_service_repo_path(service)

        # Load source snippets for each candidate
        source_blocks: List[str] = []
        total_source_chars = 0
        for rel_path in uncovered_files:
            if total_source_chars >= _MAX_TOTAL_SOURCE_CHARS:
                break
            full_path = repo_path / rel_path
            if not full_path.exists():
                alt = repo_path / rel_path.lstrip("/")
                full_path = alt if alt.exists() else None  # type: ignore[assignment]
            if not full_path or not full_path.exists():
                source_blocks.append(f"// {rel_path}\n// (file not found in repo)")
                continue
            try:
                raw = full_path.read_text(encoding="utf-8", errors="ignore")
                # Use raw for small files (preserves annotations); signatures for large
                content = raw if len(raw) <= _MAX_FILE_SOURCE_CHARS else extract_public_signatures(raw)
                content = content[:_MAX_FILE_SOURCE_CHARS]
                source_blocks.append(f"// {rel_path}\n{content}")
                total_source_chars += len(content)
            except OSError:
                source_blocks.append(f"// {rel_path}\n// (read error)")

        # Load existing wrapper examples
        examples_block = self._load_wrapper_examples(service)

        # Load BaseApi key signatures
        base_api_block = self._load_base_api_signatures(service)

        # Load existing java-api-index.yaml so LLM knows what's already covered
        index_block = self._load_index_yaml(service)

        # Service dir convention (PascalCase service name for package)
        svc_dir = self._service_to_dir(service)

        source_section = "\n\n".join(source_blocks) if source_blocks else "(none)"

        return f"""\
You are a Java test framework engineer. Your task is to create REST API wrapper classes for the pgp_automation test framework.

## Context: Framework Patterns

### BaseApi (parent class for all wrappers)
{base_api_block}

### Example wrappers (follow these patterns exactly)
{examples_block}

### Already-covered endpoints (in java-api-index.yaml — DO NOT duplicate these)
{index_block}

---

## Service: {service}
## New/changed service source files (candidate for wrapping)

{source_section}

---

## Task

For each service file above that contains NEW HTTP endpoints NOT already covered by an existing pgp_automation wrapper:
1. Generate a minimal, working Java wrapper class that:
   - Lives in package `com.paytm.api.{svc_dir}`
   - Imports `com.paytm.LocalConfig`, `com.paytm.framework.api.BaseApi` or uses static RestAssured
   - Provides one method per HTTP endpoint: return type `Response`, params for path vars + request body
   - Uses `LocalConfig.PGP_HOST` as base URI (never hardcode host)
   - Follows the BankResponseServiceAPI static-method pattern for callback/webhook endpoints
   - Follows the ReqVal buildRequest() fluent pattern for request-building endpoints
2. Keep the class minimal — no Lombok, no complex logic, just wire up RestAssured

For each service file that should be SKIPPED (not an HTTP endpoint, or already covered), explain briefly.

## Response Format (STRICT — use exactly these delimiters)

For each wrapper to generate:
=== WRAPPER: com/paytm/api/{svc_dir}/ClassName.java ===
```java
[complete Java source]
```
=== END_WRAPPER ===

For each file to skip:
=== SKIP: path/to/ServiceFile.java ===
[one-line reason]
=== END_SKIP ===

If no wrappers are needed at all, respond with exactly: {_NO_WRAPPERS_NEEDED}
"""

    def _load_wrapper_examples(self, service: str) -> str:
        """Load ReqVal and BankResponseServiceAPI as pattern examples."""
        try:
            from ..core.config import get_pgp_automation_java_main_root
            java_main = get_pgp_automation_java_main_root(service)
            examples: List[str] = []
            for rel in [
                "com/paytm/api/Instaproxy/ReqVal.java",
                "com/paytm/api/Instaproxy/BankResponseServiceAPI.java",
            ]:
                p = java_main / rel
                if p.exists():
                    src = p.read_text(encoding="utf-8", errors="ignore")[:2500]
                    examples.append(f"// {rel}\n{src}")
            if examples:
                return "\n\n".join(examples)
        except Exception:
            pass
        return "(wrapper examples not available)"

    def _load_base_api_signatures(self, service: str) -> str:
        """Load key method signatures from BaseApi."""
        try:
            from ..core.config import get_automation_repo_config
            from ..core.java_signature_extractor import extract_public_signatures

            cfg = get_automation_repo_config(service)
            pgp_root = cfg.root
            autumn_base = cfg.autumn_java_root or (pgp_root.parent / "autumn" / "autumn" / "src" / "main" / "java")
            base_api = autumn_base / "com" / "paytm" / "framework" / "api" / "BaseApi.java"
            if base_api.exists():
                raw = base_api.read_text(encoding="utf-8", errors="ignore")
                sigs = extract_public_signatures(raw)
                return sigs[:1500]
        except Exception:
            pass
        return "public abstract class BaseApi { /* execute(), getRequestSpecBuilder(), setContext() */ }"

    def _load_index_yaml(self, service: str) -> str:
        """Return contents of java-api-index.yaml for coverage context."""
        try:
            from ..core.service_skill import skill_exists, get_skill
            if not skill_exists(service):
                return "(java-api-index.yaml not found)"
            skill_dir = get_skill(service)._dir
            index_path = skill_dir / "java-api-index.yaml"
            if index_path.exists():
                return index_path.read_text(encoding="utf-8", errors="ignore")[:2000]
        except Exception:
            pass
        return "(java-api-index.yaml not found)"

    @staticmethod
    def _service_to_dir(service: str) -> str:
        """Convert service key to PascalCase directory name for Java package.

        Examples:
          insta         → Instaproxy
          merchant-status → MerchantStatus
          upi-psp-processor → UpiPspProcessor
        """
        # Special-case known services
        _KNOWN = {
            "insta": "Instaproxy",
            "merchant-status": "MerchantStatus",
            "theia": "Theia",
            "upi-psp-processor": "UpiPspProcessor",
        }
        if service in _KNOWN:
            return _KNOWN[service]
        return "".join(part.capitalize() for part in re.split(r"[-_]", service))

    # ── Step 5: parse LLM response ─────────────────────────────────────────────

    def _parse_response(
        self,
        response_text: str,
        uncovered_files: List[str],
    ) -> Tuple[List[GeneratedWrapper], List[Tuple[str, str]]]:
        """Parse the structured LLM response into GeneratedWrapper objects."""
        generated: List[GeneratedWrapper] = []
        skipped: List[Tuple[str, str]] = []

        if _NO_WRAPPERS_NEEDED in response_text:
            return generated, [(f, "LLM: no wrapper needed") for f in uncovered_files]

        # Extract WRAPPER blocks
        wrapper_positions: List[int] = []
        for m in _WRAPPER_START_RE.finditer(response_text):
            wrapper_positions.append(m.start())

        # Process each WRAPPER block
        segments = response_text.split("=== WRAPPER:")
        for segment in segments[1:]:  # skip text before first WRAPPER
            # Extract relative_path from first line
            first_line_end = segment.find("===")
            if first_line_end == -1:
                continue
            relative_path = segment[:first_line_end].strip()
            rest = segment[first_line_end + 3:]

            # Extract Java code block
            code_match = _WRAPPER_CODE_RE.search(rest)
            if not code_match:
                logger.warning("ApiWrapperAgent: no java code block in WRAPPER: %s", relative_path)
                continue

            java_code = code_match.group(1).strip()
            if not java_code or not java_code.startswith("package "):
                logger.warning(
                    "ApiWrapperAgent: java code in WRAPPER does not start with 'package': %s",
                    relative_path,
                )
                continue

            class_name = Path(relative_path).stem

            # Find which service file triggered this wrapper
            source_file = self._match_source_file(relative_path, uncovered_files)

            generated.append(
                GeneratedWrapper(
                    class_name=class_name,
                    relative_path=relative_path,
                    java_code=java_code,
                    source_service_file=source_file,
                )
            )

        # Extract SKIP blocks
        skip_segments = response_text.split("=== SKIP:")
        for segment in skip_segments[1:]:
            end = segment.find("===")
            if end == -1:
                continue
            file_path = segment[:end].strip()
            rest = segment[end:]
            reason_match = re.search(r"===\s*(.*?)\s*=== END_SKIP ===", rest, re.DOTALL)
            reason = reason_match.group(1).strip()[:200] if reason_match else "no reason given"
            skipped.append((file_path, reason))

        return generated, skipped

    @staticmethod
    def _match_source_file(relative_wrapper_path: str, uncovered_files: List[str]) -> str:
        """Try to find which uncovered service file a wrapper corresponds to."""
        wrapper_stem = Path(relative_wrapper_path).stem.lower()
        for sf in uncovered_files:
            sf_stem = Path(sf).stem.lower()
            if (sf_stem in wrapper_stem
                    or wrapper_stem in sf_stem
                    or sf_stem.replace("controller", "") == wrapper_stem.replace("api", "")):
                return sf
        return uncovered_files[0] if uncovered_files else ""

    # ── Step 6: write wrappers ─────────────────────────────────────────────────

    def _write_wrappers(
        self, service: str, generated: List[GeneratedWrapper], run_tag: str
    ) -> None:
        """Write generated Java wrappers to pgp_automation + audit output dir."""
        try:
            from ..core.config import get_pgp_automation_java_main_root, get_platform_root

            pgp_java_main = get_pgp_automation_java_main_root(service)
            audit_dir = get_platform_root() / "outputs" / "api_wrappers" / service
            audit_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            logger.warning(
                "%sApiWrapperAgent: could not resolve output paths — %s", run_tag, exc
            )
            return

        for wrapper in generated:
            # Write to pgp_automation/src/main/java/...
            pgp_target = pgp_java_main / wrapper.relative_path
            try:
                pgp_target.parent.mkdir(parents=True, exist_ok=True)
                pgp_target.write_text(wrapper.java_code, encoding="utf-8")
                wrapper.pgp_path = pgp_target
                logger.info(
                    "%sApiWrapperAgent: wrote %s → %s",
                    run_tag, wrapper.class_name, pgp_target,
                )
            except OSError as exc:
                logger.warning(
                    "%sApiWrapperAgent: failed to write %s: %s", run_tag, pgp_target, exc
                )

            # Write audit copy to QACopilot/outputs/api_wrappers/{service}/
            audit_target = audit_dir / f"{wrapper.class_name}.java"
            try:
                audit_target.write_text(wrapper.java_code, encoding="utf-8")
                wrapper.audit_path = audit_target
                logger.info(
                    "%sApiWrapperAgent: audit copy → %s", run_tag, audit_target,
                )
            except OSError as exc:
                logger.warning(
                    "%sApiWrapperAgent: audit write failed for %s: %s",
                    run_tag, audit_target, exc,
                )

    # ── Step 7: update java-api-index.yaml ────────────────────────────────────

    def _update_index(
        self, service: str, generated: List[GeneratedWrapper], run_tag: str
    ) -> None:
        """Append new wrapper paths to skills/services/{service}/java-api-index.yaml.

        Uses text-level append into the api_classes: section rather than yaml.dump
        to preserve comments and existing formatting.
        """
        if not generated:
            return

        try:
            from ..core.service_skill import skill_exists, get_skill
            if not skill_exists(service):
                logger.debug(
                    "ApiWrapperAgent: skill not found for service=%s — index not updated", service
                )
                return

            skill_dir = get_skill(service)._dir
            index_path = skill_dir / "java-api-index.yaml"
            if not index_path.exists():
                logger.debug(
                    "ApiWrapperAgent: java-api-index.yaml not found for service=%s", service
                )
                return

            content = index_path.read_text(encoding="utf-8")

            # New entries to add
            new_entries = [
                f"  - {wrapper.relative_path}"
                for wrapper in generated
                if wrapper.pgp_path is not None  # only if write succeeded
                and f"- {wrapper.relative_path}" not in content  # deduplicate
            ]

            if not new_entries:
                return

            # Find the api_classes: section and insert after the last entry in it.
            # Strategy: find "api_classes:" line, then find the end of its list.
            lines = content.splitlines()
            insert_idx: Optional[int] = None
            in_api_classes = False

            for i, line in enumerate(lines):
                stripped = line.strip()
                if stripped == "api_classes:":
                    in_api_classes = True
                    continue
                if in_api_classes:
                    if stripped.startswith("- "):
                        insert_idx = i  # keep updating to find the last list item
                    elif stripped and not stripped.startswith("#") and ":" in stripped:
                        # New section started — insert before it
                        break

            if insert_idx is not None:
                # Insert after the last api_classes entry
                comment = "  # Auto-generated by ApiWrapperAgent"
                for entry in new_entries:
                    insert_idx += 1
                    lines.insert(insert_idx, entry)
                lines.insert(insert_idx + 1, comment)
            else:
                # Fallback: append at end of file
                lines.append("  # Auto-generated by ApiWrapperAgent")
                lines.extend(new_entries)

            index_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            logger.info(
                "%sApiWrapperAgent: java-api-index.yaml updated with %d new entry/entries",
                run_tag, len(new_entries),
            )
        except Exception as exc:
            logger.warning(
                "%sApiWrapperAgent: index update failed — %s", run_tag, exc
            )
