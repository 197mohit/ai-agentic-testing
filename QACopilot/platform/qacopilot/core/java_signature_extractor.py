"""
Extracts public API surface from Java source files — strips method bodies.

Keeps:
  - package, imports
  - class / interface / enum declarations
  - @annotations + /** Javadoc */ blocks
  - public / protected field declarations (including constants)
  - public / protected method / constructor signatures → body replaced with { ... }

Drops:
  - private / package-private members and their bodies
  - method implementations

Reduces each file to ~25% of original size, letting the LLM see ALL API
classes within the token budget instead of just the first N files that happen
to fit before truncation.

Phase 5 (QA plan / ContextTestAgent): LLM needs to know *what* APIs exist
and their signatures — not their implementations.  Signature-only mode is
sufficient and saves ~75% of tokens.

Phase 6 (TestImplAgent, repair): needs full source for exact constant values
and parameter types — signatures_only=False is used there.
"""
from __future__ import annotations

import re
from typing import List, Optional


# Detect the start of a public/protected member at any indent level.
_PUBLIC_RE = re.compile(r"^(\s*)(public|protected)\s")

# Detect class/interface/enum/annotation-type declarations (keep these always).
_CLASS_DECL_RE = re.compile(r"\b(class|interface|enum|@interface)\b")


def extract_public_signatures(java_source: str) -> str:
    """
    Return a compact version of *java_source* containing only the public
    API surface — package, imports, class declarations, annotations, Javadoc,
    and public/protected member signatures (bodies replaced with { ... }).

    Never raises — returns the original source unchanged on any error.
    """
    try:
        return _extract(java_source)
    except Exception:
        return java_source  # safe fallback: return full source


def _extract(java_source: str) -> str:
    lines = java_source.splitlines()
    result: List[str] = []

    depth: int = 0          # current { } depth
    body_start: Optional[int] = None   # depth at which a skipped body began
    in_block_comment: bool = False
    sig_buf: List[str] = []  # accumulates multi-line public signature

    def _flush_sig_buf(has_body: bool) -> None:
        """Emit accumulated multi-line signature, replacing body if present."""
        if not sig_buf:
            return
        if has_body:
            joined = " ".join(l.strip() for l in sig_buf)
            compact = re.sub(r"\s*\{[^}]*$", " { ... }", joined)
            # re-indent using the indent of the first line
            indent = len(sig_buf[0]) - len(sig_buf[0].lstrip())
            result.append(" " * indent + compact.strip())
        else:
            result.extend(sig_buf)
        sig_buf.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # ── block comment ─────────────────────────────────────────────────────
        if not in_block_comment and ("/**" in stripped or stripped.startswith("/*")):
            in_block_comment = True
        if in_block_comment:
            if body_start is None:
                result.append(line)
            if "*/" in stripped:
                in_block_comment = False
            i += 1
            continue

        opens = stripped.count("{")
        closes = stripped.count("}")

        # ── inside a skipped body ─────────────────────────────────────────────
        if body_start is not None:
            depth += opens - closes
            if depth <= body_start:
                body_start = None
            i += 1
            continue

        # ── accumulating a multi-line public signature ────────────────────────
        if sig_buf:
            sig_buf.append(line)
            depth += opens - closes
            if opens > closes:
                # Found the opening brace → flush as signature, start skipping body
                _flush_sig_buf(has_body=True)
                body_start = depth - (opens - closes)
            elif ";" in stripped or (opens == 0 and closes == 0 and len(sig_buf) > 8):
                # Abstract/interface method or gave up
                _flush_sig_buf(has_body=False)
            # else: keep collecting
            i += 1
            continue

        # ── blank line ────────────────────────────────────────────────────────
        if stripped == "":
            result.append(line)
            i += 1
            continue

        # ── always-keep lines ─────────────────────────────────────────────────
        if (stripped.startswith("package ")
                or stripped.startswith("import ")
                or stripped.startswith("@")
                or stripped.startswith("//")
                or stripped.startswith("*")):
            result.append(line)
            depth += opens - closes
            i += 1
            continue

        # ── closing braces ────────────────────────────────────────────────────
        if stripped.startswith("}"):
            depth += opens - closes
            result.append(line)
            i += 1
            continue

        # ── class / interface / enum declaration ──────────────────────────────
        if _CLASS_DECL_RE.search(stripped):
            result.append(line)
            depth += opens - closes
            i += 1
            continue

        # ── public / protected member ─────────────────────────────────────────
        if _PUBLIC_RE.match(line):
            if opens > closes:
                # Single-line: has opening brace → body starts here
                sig = re.sub(r"\s*\{[^}]*$", " { ... }", line)
                result.append(sig)
                body_start = depth
                depth += opens - closes
            elif opens == 0 and closes == 0 and ";" not in stripped:
                # Multi-line signature — start accumulating
                sig_buf.append(line)
                depth += opens - closes
            else:
                # Field, abstract method, interface method, single-line body-less
                result.append(line)
                depth += opens - closes
            i += 1
            continue

        # ── private / package-private member ─────────────────────────────────
        if opens > closes:
            # Has body — skip it
            body_start = depth
            depth += opens - closes
        else:
            depth += opens - closes
            # Private field without body — silently drop (not useful for API surface)

        i += 1

    # Flush any dangling buffer (shouldn't happen in well-formed Java)
    _flush_sig_buf(has_body=False)

    # Collapse runs of 3+ blank lines → max 2
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(result))
    return cleaned.strip()
