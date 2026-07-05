"""Semantic chunking — converts raw skill files into indexable chunks.

Design principles:
    - Chunk at semantic section boundaries (markdown ## / ### headers)
    - Never embed entire files — chunk at method / pattern / flow level
    - Each chunk carries rich metadata for precise metadata filtering
    - Java API files are chunked at method-contract level, not full-file
    - Forbidden patterns become negative chunks (negative=True)
    - Provider YAML sections become typed behavior chunks

Chunk types produced:
    cookbook_pattern        — a concrete API usage pattern from cookbook.md
    assertion_pattern       — how to assert results for a service/provider
    forbidden_pattern       — patterns that MUST NOT appear in generated code
    flow_step               — a step in a business flow from flows.md
    provider_behavior       — provider-specific behavioral rule
    utility_pattern         — utility/helper usage pattern
    compile_safe_template   — a verified compile-safe code template
    framework_usage         — framework-level usage pattern (cross-service)

    [Knowledge Intelligence Layer — Phase 1]
    compile_trap            — known compile error patterns from knowledge/framework/compile_traps.yaml
    framework_api           — method contract from knowledge/framework/api_surface.yaml (priority classes)
    assertion_pattern       — (extended) standard assertion patterns from knowledge/framework/
    framework_architecture  — test architecture rules from knowledge/framework/test_architecture.yaml
    constant_map            — enum/constant lookup from knowledge/framework/constants_map.yaml
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

# ── Chunk dataclass ────────────────────────────────────────────────────────────

@dataclass
class Chunk:
    chunk_id: str
    service: str
    source_file: str
    chunk_type: str
    section_title: str
    content: str
    provider: str = ""
    java_symbols: List[str] = field(default_factory=list)
    compile_success_weight: float = 1.0
    canonical: bool = True
    negative: bool = False
    tags: List[str] = field(default_factory=list)
    embedding: Optional[List[float]] = None

    def to_doc(self) -> Dict[str, Any]:
        """Serialize to Elasticsearch document body."""
        doc = {
            "chunk_id":               self.chunk_id,
            "service":                self.service,
            "source_file":            self.source_file,
            "chunk_type":             self.chunk_type,
            "section_title":          self.section_title,
            "content":                self.content,
            "provider":               self.provider,
            "java_symbols":           self.java_symbols,
            "compile_success_weight": self.compile_success_weight,
            "canonical":              self.canonical,
            "negative":               self.negative,
            "tags":                   self.tags,
            "usage_count":            0,
        }
        if self.embedding is not None:
            doc["embedding"] = self.embedding
        return doc


@dataclass
class JavaApiChunk:
    chunk_id: str
    service: str
    java_class: str
    method_name: str
    method_signature: str
    return_type: str
    parameters: List[str]
    description: str
    imports_required: List[str]
    source_file_path: str
    api_tier: str = "full"
    compile_success_weight: float = 1.0
    embedding: Optional[List[float]] = None

    def to_doc(self) -> Dict[str, Any]:
        doc = {
            "chunk_id":               self.chunk_id,
            "service":                self.service,
            "java_class":             self.java_class,
            "method_name":            self.method_name,
            "method_signature":       self.method_signature,
            "return_type":            self.return_type,
            "parameters":             self.parameters,
            "description":            self.description,
            "imports_required":       self.imports_required,
            "source_file_path":       self.source_file_path,
            "api_tier":               self.api_tier,
            "compile_success_weight": self.compile_success_weight,
            "usage_count":            0,
        }
        if self.embedding is not None:
            doc["embedding"] = self.embedding
        return doc


@dataclass
class ExampleChunk:
    chunk_id: str
    service: str
    provider: str
    java_class: str
    method_name: str
    test_type: str
    description: str
    method_body: str
    imports_used: List[str]
    utilities_used: List[str]
    assertions_used: List[str]
    compiled_successfully: bool
    compile_success_weight: float
    run_id: str = ""
    jira_id: str = ""
    embedding: Optional[List[float]] = None

    def to_doc(self) -> Dict[str, Any]:
        doc = {
            "chunk_id":               self.chunk_id,
            "service":                self.service,
            "provider":               self.provider,
            "java_class":             self.java_class,
            "method_name":            self.method_name,
            "test_type":              self.test_type,
            "description":            self.description,
            "method_body":            self.method_body,
            "imports_used":           self.imports_used,
            "utilities_used":         self.utilities_used,
            "assertions_used":        self.assertions_used,
            "compiled_successfully":  self.compiled_successfully,
            "compile_success_weight": self.compile_success_weight,
            "run_id":                 self.run_id,
            "jira_id":                self.jira_id,
        }
        if self.embedding is not None:
            doc["embedding"] = self.embedding
        return doc


@dataclass
class RepairPatternChunk:
    chunk_id: str
    service: str
    error_type: str
    error_fingerprint: str
    broken_code_snippet: str
    fixed_code_snippet: str
    repair_attempt_number: int
    resolved: bool
    compile_success_weight: float
    times_reused: int = 0
    embedding: Optional[List[float]] = None

    def to_doc(self) -> Dict[str, Any]:
        doc = {
            "chunk_id":               self.chunk_id,
            "service":                self.service,
            "error_type":             self.error_type,
            "error_fingerprint":      self.error_fingerprint,
            "broken_code_snippet":    self.broken_code_snippet[:500],
            "fixed_code_snippet":     self.fixed_code_snippet[:500],
            "repair_attempt_number":  self.repair_attempt_number,
            "resolved":               self.resolved,
            "compile_success_weight": self.compile_success_weight,
            "times_reused":           self.times_reused,
        }
        if self.embedding is not None:
            doc["embedding"] = self.embedding
        return doc


# ── Helpers ────────────────────────────────────────────────────────────────────

def _chunk_id(*parts: str) -> str:
    raw = "|".join(p for p in parts if p)
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def _extract_java_symbols(text: str) -> List[str]:
    """Extract CamelCase identifiers and method-name patterns from text."""
    candidates = re.findall(r"\b([A-Z][A-Za-z0-9_]{2,}|[a-z][A-Za-z0-9_]{3,})\b", text)
    # Keep only things that look like Java identifiers (not stop words)
    noise = {"test", "assert", "return", "throw", "catch", "class", "static", "public",
             "private", "void", "true", "false", "null", "this", "super", "new", "import"}
    return list(dict.fromkeys(c for c in candidates if c.lower() not in noise))[:20]


_SECTION_HEADER_RE = re.compile(r"^#{1,4}\s+(.+)$", re.MULTILINE)
_FORBIDDEN_RE = re.compile(
    r"(forbidden|do not|must not|never use|avoid|anti.pattern|banned)",
    re.IGNORECASE,
)
_ASSERTION_RE = re.compile(r"(assert|verify|validate|check)\b", re.IGNORECASE)


def _classify_chunk_type(title: str, content: str) -> str:
    """Infer chunk type from section title and content."""
    title_l = title.lower()
    if _FORBIDDEN_RE.search(title_l) or _FORBIDDEN_RE.search(content[:200]):
        return "forbidden_pattern"
    if "assertion" in title_l or _ASSERTION_RE.search(title_l):
        return "assertion_pattern"
    if "template" in title_l or "skeleton" in title_l:
        return "compile_safe_template"
    if "flow" in title_l or "step" in title_l or "scenario" in title_l:
        return "flow_step"
    if "provider" in title_l or "paymode" in title_l:
        return "provider_behavior"
    if "util" in title_l or "helper" in title_l:
        return "utility_pattern"
    return "cookbook_pattern"


# ── Cookbook / flows chunking ──────────────────────────────────────────────────

def chunk_cookbook(
    cookbook_text: str,
    service: str,
    source_file: str = "cookbook.md",
    provider: str = "",
) -> List[Chunk]:
    """Split a cookbook.md into section-level chunks.

    Each ## or ### header starts a new chunk. Sections shorter than
    80 characters are merged into the preceding chunk.
    """
    if not cookbook_text or not cookbook_text.strip():
        return []

    # Split on any markdown heading (##, ###, ####)
    header_positions = [(m.start(), m.group(1)) for m in _SECTION_HEADER_RE.finditer(cookbook_text)]

    if not header_positions:
        # No headers — treat entire file as one chunk
        return [Chunk(
            chunk_id=_chunk_id(service, source_file, "full"),
            service=service,
            source_file=source_file,
            chunk_type="cookbook_pattern",
            section_title=source_file,
            content=cookbook_text[:2000],
            provider=provider,
            java_symbols=_extract_java_symbols(cookbook_text[:2000]),
        )]

    chunks: List[Chunk] = []
    for i, (pos, title) in enumerate(header_positions):
        end = header_positions[i + 1][0] if i + 1 < len(header_positions) else len(cookbook_text)
        section_text = cookbook_text[pos:end].strip()
        if len(section_text) < 80:
            continue  # skip stub / empty sections

        chunk_type = _classify_chunk_type(title, section_text)
        is_negative = chunk_type == "forbidden_pattern"

        tags = [service]
        if provider:
            tags.append(provider)
        if is_negative:
            tags.append("forbidden")

        chunks.append(Chunk(
            chunk_id=_chunk_id(service, source_file, title),
            service=service,
            source_file=source_file,
            chunk_type=chunk_type,
            section_title=title.strip(),
            content=section_text[:1500],
            provider=provider,
            java_symbols=_extract_java_symbols(section_text),
            canonical=True,
            negative=is_negative,
            tags=tags,
        ))
    return chunks


def chunk_flows(
    flows_text: str,
    service: str,
    source_file: str = "flows.md",
) -> List[Chunk]:
    """Split flows.md into flow-step chunks."""
    return chunk_cookbook(flows_text, service=service, source_file=source_file)


# ── Java API chunking ──────────────────────────────────────────────────────────

# Matches: public|protected method declarations
_METHOD_RE = re.compile(
    r"(?:public|protected|private)?\s*(?:static\s+)?(?:final\s+)?"
    r"([\w<>\[\],\s]+?)\s+(\w+)\s*\(([^)]*)\)\s*(?:throws[^{]*)?\s*\{",
    re.MULTILINE,
)

# Matches import statements
_IMPORT_RE = re.compile(r"^import\s+([\w.]+);", re.MULTILINE)

# Matches class declaration
_CLASS_RE = re.compile(r"(?:public\s+)?(?:abstract\s+)?class\s+(\w+)", re.MULTILINE)

# Simple Javadoc extractor
_JAVADOC_RE = re.compile(r"/\*\*(.*?)\*/", re.DOTALL)


def chunk_java_file(
    java_text: str,
    file_path: str,
    service: str,
    api_tier: str = "full",
) -> List[JavaApiChunk]:
    """Extract method-level contracts from a Java source file.

    Does NOT embed the full file body — extracts only method signature +
    first-line Javadoc description. This keeps each chunk small (~80–150 tokens)
    while preserving the information needed for compile-safe generation.
    """
    if not java_text or not java_text.strip():
        return []

    # Resolve class name
    cm = _CLASS_RE.search(java_text)
    java_class = cm.group(1) if cm else Path(file_path).stem

    # All imports (for tracking what a caller would need to import)
    all_imports = _IMPORT_RE.findall(java_text)

    # Extract Javadoc blocks
    javadocs = {m.start(): m.group(1).strip().replace("\n", " ").replace("*", "").strip()
                for m in _JAVADOC_RE.finditer(java_text)}

    chunks: List[JavaApiChunk] = []
    seen_methods = set()

    for m in _METHOD_RE.finditer(java_text):
        return_type = m.group(1).strip()
        method_name = m.group(2).strip()
        params_raw = m.group(3).strip()

        # Skip constructors, getters/setters noise, test methods (not framework API)
        if method_name.startswith("get") or method_name.startswith("set"):
            continue
        if method_name in ("main", "hashCode", "equals", "toString"):
            continue
        if method_name in seen_methods:
            continue
        seen_methods.add(method_name)

        params = [p.strip() for p in params_raw.split(",") if p.strip()]

        # Find nearest preceding javadoc
        description = ""
        for jpos, jtext in sorted(javadocs.items(), key=lambda x: x[0], reverse=True):
            if jpos < m.start():
                description = jtext[:300]
                break

        signature = f"{return_type} {method_name}({params_raw})"

        # Guess relevant imports for this method
        relevant_imports = [
            imp for imp in all_imports
            if any(tok in imp for tok in [java_class, return_type.replace("[]", ""), method_name])
               or any(p.split()[-1] if p.split() else "" in imp for p in params)
        ]

        chunk_id = _chunk_id(service, file_path, method_name)
        chunks.append(JavaApiChunk(
            chunk_id=chunk_id,
            service=service,
            java_class=java_class,
            method_name=method_name,
            method_signature=signature[:300],
            return_type=return_type,
            parameters=params[:10],
            description=description or f"{java_class}.{method_name} — see source",
            imports_required=relevant_imports[:5],
            source_file_path=file_path,
            api_tier=api_tier,
            compile_success_weight=1.0,
        ))

    return chunks


# ── Example test chunking ──────────────────────────────────────────────────────

_TEST_ANNOTATION_RE = re.compile(r"@Test", re.IGNORECASE)
_ASSERT_CALL_RE = re.compile(r"\bassert(?:That|Equals|True|False|Null|NotNull)\b")
_IMPORT_STMT_RE = re.compile(r"^import\s+([\w.]+);", re.MULTILINE)
_UTIL_CALL_RE = re.compile(r"\b([A-Z][A-Za-z0-9]+)\.([\w]+)\(")
_STRING_LITERAL_RE = re.compile(r'"(?:[^"\\]|\\.)*"')


def _brace_delta(line: str) -> int:
    """Count net brace change for a line, ignoring braces inside string literals."""
    cleaned = _STRING_LITERAL_RE.sub('""', line)
    return cleaned.count("{") - cleaned.count("}")


def chunk_test_file(
    java_text: str,
    file_path: str,
    service: str,
    provider: str = "",
    compiled_successfully: bool = True,
    run_id: str = "",
    jira_id: str = "",
) -> List[ExampleChunk]:
    """Extract @Test method bodies as example chunks from a test Java file.

    Each chunk represents one test method — the full body is stored for
    retrieval and structural reference. Weight is 1.0 for first-pass compile,
    0.5 for repaired, 0.0 for never compiled.
    """
    if not java_text or "@Test" not in java_text:
        return []

    java_class = Path(file_path).stem
    all_imports = _IMPORT_STMT_RE.findall(java_text)
    lines = java_text.splitlines()

    compile_weight = 1.0 if compiled_successfully else 0.0
    chunks: List[ExampleChunk] = []

    i = 0
    while i < len(lines):
        line = lines[i]
        if "@Test" not in line and not (
            "@Feature" in line and i + 1 < len(lines) and "@Test" in lines[i + 1]
        ):
            i += 1
            continue

        # Walk back for full annotation block
        start = i
        while start > 0 and lines[start - 1].strip().startswith("@"):
            start -= 1

        # Brace-count forward to find method close (string literals excluded)
        brace_count = 0
        entered = False
        end = i
        while end < len(lines):
            brace_count += _brace_delta(lines[end])
            if brace_count > 0:
                entered = True
            if entered and brace_count <= 0:
                break
            if brace_count < 0:
                break
            end += 1

        body_lines = lines[start: end + 1]
        body = "\n".join(body_lines)

        if "void " not in body or "{" not in body:
            i = end + 1
            continue

        # Extract method name
        mm = re.search(r"void\s+(\w+)\s*\(", body)
        method_name = mm.group(1) if mm else f"test_{len(chunks)}"

        # Classify test type
        body_lower = body.lower()
        if "negative" in body_lower or "failure" in body_lower or "invalid" in body_lower:
            test_type = "negative"
        elif "callback" in body_lower:
            test_type = "callback_validation"
        elif "refund" in body_lower:
            test_type = "refund_flow"
        else:
            test_type = "positive"

        # Extract assertions, utilities, imports actually used
        assertions_used = list(set(_ASSERT_CALL_RE.findall(body)))
        util_classes = list(set(m.group(1) for m in _UTIL_CALL_RE.finditer(body)))
        imports_used = [imp for imp in all_imports if any(cls in imp for cls in util_classes)]

        description = f"{java_class}.{method_name} — {test_type} test"
        chunk_id = _chunk_id(service, file_path, method_name)

        chunks.append(ExampleChunk(
            chunk_id=chunk_id,
            service=service,
            provider=provider,
            java_class=java_class,
            method_name=method_name,
            test_type=test_type,
            description=description,
            method_body=body[:2000],
            imports_used=imports_used[:10],
            utilities_used=util_classes[:10],
            assertions_used=assertions_used[:10],
            compiled_successfully=compiled_successfully,
            compile_success_weight=compile_weight,
            run_id=run_id,
            jira_id=jira_id,
        ))
        i = end + 1

    return chunks


# ── Domain YAML chunking (business_invariants / validation_hierarchy / coverage_ontology) ─────

def chunk_yaml_domain_file(
    yaml_text: str,
    source_file: str,
    service: str,
) -> List[Chunk]:
    """Parse a domain-intelligence YAML file into retrievable chunks.

    Handles three file types (detected from source_file name):
      business_invariants.yaml  → chunk_type = "business_invariant"
      validation_hierarchy.yaml → chunk_type = "validation_rule"
      coverage_ontology.yaml    → chunk_type = "coverage_rule"

    Each top-level entry (invariant / assertion / rule) becomes one chunk.
    The chunk content is a human-readable prose rendering of the YAML entry
    so ES BM25 + kNN can retrieve it naturally.
    """
    import yaml as _yaml

    if not yaml_text or not yaml_text.strip():
        return []

    try:
        data = _yaml.safe_load(yaml_text) or {}
    except Exception:
        return []

    fname = Path(source_file).name
    chunks: List[Chunk] = []

    # ── business_invariants.yaml ──────────────────────────────────────────────
    if "business_invariants" in fname:
        for inv in data.get("invariants", []):
            inv_id    = inv.get("id", "")
            scope     = inv.get("scope", "")
            severity  = inv.get("severity", "P1")
            rule      = inv.get("rule", "")
            why       = inv.get("why", "")
            bad       = inv.get("bad_pattern", "")
            good      = inv.get("good_pattern", "")
            note      = inv.get("note", "")
            applies   = inv.get("applies_to", [])

            parts = [
                f"[{inv_id}] Severity={severity} Scope={scope}",
                f"Rule: {rule}",
            ]
            if why:
                parts.append(f"Why: {why}")
            if bad:
                parts.append(f"BAD (do not write): {bad}")
            if good:
                parts.append(f"GOOD (write this): {good}")
            if note:
                parts.append(f"Note: {note}")
            if applies:
                parts.append(f"Applies to: {', '.join(applies)}")

            content = "\n".join(parts)
            chunks.append(Chunk(
                chunk_id=_chunk_id(service, source_file, inv_id or rule[:40]),
                service=service,
                source_file=source_file,
                chunk_type="business_invariant",
                section_title=f"{inv_id}: {scope} [{severity}]",
                content=content[:1500],
                compile_success_weight=1.0,
                canonical=True,
                negative=False,
                tags=[service, severity.lower(), scope.replace("_", "-")],
                java_symbols=_extract_java_symbols(content),
            ))

    # ── validation_hierarchy.yaml ─────────────────────────────────────────────
    elif "validation_hierarchy" in fname:
        for layer_key in ("P0_mandatory", "P1_standard", "P2_deep"):
            layer = data.get("validation_layers", {}).get(layer_key, {})
            desc = layer.get("description", "")
            for assertion in layer.get("assertions", []):
                a_id     = assertion.get("id", "")
                what     = assertion.get("what", "")
                how      = assertion.get("how", "")
                applies  = assertion.get("applies_to", [])
                note     = assertion.get("note", "")
                skip_if  = assertion.get("skip_if", "")

                # how can be a dict (scenario-specific) or string
                if isinstance(how, dict):
                    how_str = "\n".join(f"  [{k}]: {v}" for k, v in how.items())
                else:
                    how_str = str(how)

                parts = [
                    f"[{a_id}] {layer_key} validation: {what}",
                    f"How to assert:\n{how_str}",
                ]
                if applies:
                    parts.append(f"Applies to: {', '.join(applies)}")
                if note:
                    parts.append(f"Note: {note}")
                if skip_if:
                    parts.append(f"Skip if: {skip_if}")

                content = "\n".join(parts)
                chunks.append(Chunk(
                    chunk_id=_chunk_id(service, source_file, a_id or what[:40]),
                    service=service,
                    source_file=source_file,
                    chunk_type="validation_rule",
                    section_title=f"{a_id}: {what} [{layer_key}]",
                    content=content[:1500],
                    compile_success_weight=1.0,
                    canonical=True,
                    negative=False,
                    tags=[service, layer_key.lower(), "validation"],
                    java_symbols=_extract_java_symbols(content),
                ))

        # Also emit quick_reference as a single chunk if present
        qr = data.get("quick_reference", {})
        if qr:
            qr_content = "\n".join(f"# {k}\n{v}" for k, v in qr.items())
            chunks.append(Chunk(
                chunk_id=_chunk_id(service, source_file, "quick_reference"),
                service=service,
                source_file=source_file,
                chunk_type="validation_rule",
                section_title=f"Validation quick reference — {service}",
                content=qr_content[:1500],
                compile_success_weight=1.0,
                canonical=True,
                tags=[service, "quick_reference", "validation"],
            ))

    # ── coverage_ontology.yaml ────────────────────────────────────────────────
    elif "coverage_ontology" in fname:
        for rule in data.get("coverage_rules", []):
            name    = rule.get("name", "")
            trigger = rule.get("trigger", "")
            minimum = rule.get("minimum_required", [])
            note    = rule.get("note", "")

            parts = [f"Coverage rule: {name}"]
            if trigger:
                parts.append(f"When: {trigger}")
            if minimum:
                parts.append("Minimum required coverage:")
                for m in minimum:
                    parts.append(f"  - {m}")
            if note:
                parts.append(f"Note: {note}")

            content = "\n".join(parts)
            chunks.append(Chunk(
                chunk_id=_chunk_id(service, source_file, name[:40]),
                service=service,
                source_file=source_file,
                chunk_type="coverage_rule",
                section_title=f"Coverage: {name}",
                content=content[:1200],
                compile_success_weight=1.0,
                canonical=True,
                tags=[service, "coverage"],
                java_symbols=[],
            ))

        # Emit dedup rules as one chunk
        dedup = data.get("semantic_dedup_rules", {})
        if dedup:
            desc = dedup.get("description", "")
            examples = dedup.get("examples", [])
            parts = [f"Semantic dedup rules: {desc}"]
            for ex in examples[:3]:
                parts.append(f"Already covered: {ex.get('already_covered', '')}")
                parts.append(f"Do NOT generate: {ex.get('do_not_generate', '')}")
                parts.append(f"Instead generate: {ex.get('instead_generate', '')}")
            chunks.append(Chunk(
                chunk_id=_chunk_id(service, source_file, "dedup_rules"),
                service=service,
                source_file=source_file,
                chunk_type="coverage_rule",
                section_title=f"Coverage deduplication rules — {service}",
                content="\n".join(parts)[:1200],
                compile_success_weight=1.0,
                canonical=True,
                tags=[service, "coverage", "dedup"],
            ))

    return chunks


# ── Repair pattern chunking ────────────────────────────────────────────────────

def make_repair_chunk(
    service: str,
    error_type: str,
    error_fingerprint: str,
    broken_code: str,
    fixed_code: str,
    repair_attempt: int,
    resolved: bool,
) -> RepairPatternChunk:
    """Create a repair pattern chunk from a successful compile-repair cycle."""
    compile_weight = (1.0 / max(repair_attempt, 1)) if resolved else 0.0
    chunk_id = _chunk_id(service, error_type, error_fingerprint)
    return RepairPatternChunk(
        chunk_id=chunk_id,
        service=service,
        error_type=error_type,
        error_fingerprint=error_fingerprint,
        broken_code_snippet=broken_code[:500],
        fixed_code_snippet=fixed_code[:500],
        repair_attempt_number=repair_attempt,
        resolved=resolved,
        compile_success_weight=compile_weight,
    )


# ── Knowledge Intelligence Layer — Framework chunking (Phase 1) ───────────────

def chunk_framework_api_surface(api_surface: dict) -> List[JavaApiChunk]:
    """
    Convert knowledge/framework/api_surface.yaml priority_classes into JavaApiChunks.
    Only priority classes are chunked here (sourced from context_loader._JAVA_API_FILES).
    Secondary classes (api_clients, helpers, etc.) are already handled by chunk_java_file().
    """
    chunks: List[JavaApiChunk] = []
    priority = api_surface.get("priority_classes", {})

    for cls_name, cls_data in priority.items():
        if not isinstance(cls_data, dict):
            continue
        pkg     = cls_data.get("package", "")
        import_ = cls_data.get("import", f"{pkg}.{cls_name}" if pkg else cls_name)
        layer   = cls_data.get("layer", "pgp")
        methods = cls_data.get("methods", [])

        if not methods:
            # Still emit a class-level chunk so retrieval knows the class exists
            chunks.append(JavaApiChunk(
                chunk_id=_chunk_id("framework", cls_name, "class"),
                service="pgp-automation",
                java_class=cls_name,
                method_name="(class)",
                method_signature=f"class {cls_name}",
                return_type="",
                parameters=[],
                description=f"{cls_name} — {cls_data.get('extends', '')}",
                imports_required=[import_],
                source_file_path=cls_data.get("source_file", ""),
                api_tier="priority",
                compile_success_weight=1.0,
            ))
            continue

        for m in methods:
            m_name = m.get("name", "")
            sig    = m.get("signature", f"{m.get('returns','')} {m_name}()")
            ret    = m.get("returns", "")
            params = [p.strip() for p in sig.split("(", 1)[1].rstrip(")").split(",") if p.strip()]
            chunks.append(JavaApiChunk(
                chunk_id=_chunk_id("framework", cls_name, m_name, sig[:60]),
                service="pgp-automation",
                java_class=cls_name,
                method_name=m_name,
                method_signature=sig,
                return_type=ret,
                parameters=params,
                description=f"{cls_name}.{m_name} — {ret}",
                imports_required=[import_],
                source_file_path=cls_data.get("source_file", ""),
                api_tier="priority",
                compile_success_weight=1.0,
            ))

    return chunks


def chunk_compile_traps(traps_data: dict) -> List[Chunk]:
    """
    Convert knowledge/framework/compile_traps.yaml into Chunks.
    Each trap becomes a negative=False chunk with chunk_type='compile_trap'.
    The wrong pattern (if present) becomes an additional negative=True chunk.
    """
    chunks: List[Chunk] = []
    for trap in traps_data.get("traps", []):
        trap_id  = trap.get("id", "")
        symptom  = trap.get("symptom", "")
        cause    = trap.get("cause", "")
        fix      = trap.get("correct", trap.get("fix", ""))
        wrong    = trap.get("wrong", "")
        priority = trap.get("priority", "P1")

        content = f"SYMPTOM: {symptom}\nCAUSE: {cause}\nFIX: {fix}"
        if trap.get("note"):
            content += f"\nNOTE: {trap['note']}"

        chunks.append(Chunk(
            chunk_id=_chunk_id("framework", "compile_trap", trap_id),
            service="pgp-automation",
            source_file="knowledge/framework/compile_traps.yaml",
            chunk_type="compile_trap",
            section_title=f"Compile Trap {trap_id}: {symptom[:60]}",
            content=content,
            java_symbols=_extract_java_symbols(symptom + " " + cause + " " + fix),
            compile_success_weight=1.0,
            canonical=True,
            negative=False,
            tags=["compile_trap", priority, "framework"],
        ))

        # Wrong pattern as a negative chunk — retrieval can use this to warn
        if wrong:
            chunks.append(Chunk(
                chunk_id=_chunk_id("framework", "compile_trap", trap_id, "wrong"),
                service="pgp-automation",
                source_file="knowledge/framework/compile_traps.yaml",
                chunk_type="compile_trap",
                section_title=f"DO NOT USE: {wrong[:60]}",
                content=f"WRONG PATTERN: {wrong}\nCAUSE: {cause}\nUSE INSTEAD: {fix}",
                java_symbols=_extract_java_symbols(wrong),
                compile_success_weight=0.0,
                canonical=True,
                negative=True,
                tags=["compile_trap", priority, "framework", "wrong_pattern"],
            ))

    return chunks


def chunk_assertion_patterns(patterns_data: dict) -> List[Chunk]:
    """
    Convert knowledge/framework/assertion_patterns.yaml into Chunks.
    Each pattern becomes an assertion_pattern chunk.
    """
    chunks: List[Chunk] = []
    for pattern_name, pdata in patterns_data.get("patterns", {}).items():
        if not isinstance(pdata, dict):
            continue
        description = pdata.get("description", pattern_name)
        when        = pdata.get("when", "")
        pattern     = pdata.get("pattern", [])
        note        = pdata.get("note", "")
        priority    = pdata.get("priority", "P1")

        code_lines = pattern if isinstance(pattern, list) else [str(pattern)]
        content = f"DESCRIPTION: {description}\nWHEN TO USE: {when}\n\n"
        content += "\n".join(code_lines)
        if note:
            content += f"\n\nNOTE: {note}"

        chunks.append(Chunk(
            chunk_id=_chunk_id("framework", "assertion_pattern", pattern_name),
            service="pgp-automation",
            source_file="knowledge/framework/assertion_patterns.yaml",
            chunk_type="assertion_pattern",
            section_title=f"Assertion Pattern: {description[:60]}",
            content=content[:1500],
            java_symbols=_extract_java_symbols(content),
            compile_success_weight=1.0,
            canonical=True,
            negative=False,
            tags=["assertion_pattern", priority, "framework"],
        ))

    return chunks


def chunk_test_architecture(arch_data: dict) -> List[Chunk]:
    """
    Convert knowledge/framework/test_architecture.yaml into Chunks.
    Each top-level section becomes a framework_architecture chunk.
    """
    chunks: List[Chunk] = []
    skip_keys = {"_meta"}

    for section_name, section_data in arch_data.items():
        if section_name in skip_keys or not isinstance(section_data, dict):
            continue

        import yaml as _yaml
        content = _yaml.dump(section_data, default_flow_style=False, allow_unicode=True, width=120)
        chunks.append(Chunk(
            chunk_id=_chunk_id("framework", "test_arch", section_name),
            service="pgp-automation",
            source_file="knowledge/framework/test_architecture.yaml",
            chunk_type="framework_architecture",
            section_title=f"Test Architecture: {section_name.replace('_', ' ').title()}",
            content=content[:1200],
            java_symbols=_extract_java_symbols(content),
            compile_success_weight=1.0,
            canonical=True,
            tags=["test_architecture", "framework"],
        ))

    return chunks


def chunk_constants_map(constants_data: dict) -> List[Chunk]:
    """
    Convert knowledge/framework/constants_map.yaml into Chunks.
    Enums + business constants become constant_map chunks used during test generation.
    """
    chunks: List[Chunk] = []

    # Enum chunks — one per enum
    for enum_name, enum_data in constants_data.get("enums", {}).items():
        if not isinstance(enum_data, dict):
            continue
        values = enum_data.get("values", [])
        cls    = enum_data.get("class", enum_name)
        import_= enum_data.get("import", "")
        note   = enum_data.get("note", "")
        desc   = enum_data.get("description", "")

        content = f"ENUM: {cls}\nIMPORT: {import_}\n"
        if desc:
            content += f"PURPOSE: {desc}\n"
        if values:
            content += f"VALUES: {', '.join(str(v) for v in values[:30])}"
        if note:
            content += f"\nNOTE: {note}"

        chunks.append(Chunk(
            chunk_id=_chunk_id("framework", "constant_map", enum_name),
            service="pgp-automation",
            source_file="knowledge/framework/constants_map.yaml",
            chunk_type="constant_map",
            section_title=f"Enum: {cls}",
            content=content[:800],
            java_symbols=[enum_name] + (values[:10] if isinstance(values, list) else []),
            compile_success_weight=1.0,
            canonical=True,
            tags=["constant_map", "enum", "framework"],
        ))

    # Business constants as one consolidated chunk
    biz = constants_data.get("business_constants", {})
    if biz:
        import yaml as _yaml
        content = "KEY BUSINESS CONSTANTS:\n" + _yaml.dump(biz, default_flow_style=False)
        chunks.append(Chunk(
            chunk_id=_chunk_id("framework", "constant_map", "business_constants"),
            service="pgp-automation",
            source_file="knowledge/framework/constants_map.yaml",
            chunk_type="constant_map",
            section_title="Business Constants: TXN_SUCCESS, TXN_FAILURE, PENDING, response codes",
            content=content[:800],
            java_symbols=list(biz.keys()),
            compile_success_weight=1.0,
            canonical=True,
            tags=["constant_map", "business_constant", "framework"],
        ))

    return chunks
