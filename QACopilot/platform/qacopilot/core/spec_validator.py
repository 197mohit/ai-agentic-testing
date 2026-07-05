"""
SpecValidator: validates parsed TestCase objects before LLM code generation.
Catches spec-level problems early so we don't waste an LLM call on a broken spec.

Error severity:
  HARD — case is skipped from generation (would produce uncompilable Java anyway).
  WARN — logged but generation proceeds (LLM may still produce something useful).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .config import get_pgp_automation_java_main_root
from .test_parser import TestCase

_JAVA_IDENT_RE = re.compile(r"^[a-zA-Z_$][a-zA-Z0-9_$]*$")

_TRIVIAL_ASSERTION_RE = re.compile(
    r"^\s*(none|n/a|pass|tbd|todo|–|-|\.\.\.)\s*$", re.IGNORECASE
)

# Any *Api token in spec text that the LLM might try to use
_API_REF_RE = re.compile(r"\b([A-Z][A-Za-z0-9]+Api)\b")

HARD = "HARD"
WARN = "WARN"


@dataclass
class SpecError:
    method_name: str
    severity: str  # HARD | WARN
    code: str
    message: str

    def __str__(self) -> str:
        return f"[{self.severity}:{self.code}] {self.method_name}: {self.message}"


@dataclass
class SpecValidationResult:
    errors: List[SpecError] = field(default_factory=list)

    @property
    def hard_errors(self) -> List[SpecError]:
        return [e for e in self.errors if e.severity == HARD]

    @property
    def ok(self) -> bool:
        return len(self.hard_errors) == 0

    def summary(self) -> str:
        if not self.errors:
            return "spec validation: OK"
        lines = [
            f"spec validation: {len(self.hard_errors)} hard error(s), "
            f"{len(self.errors) - len(self.hard_errors)} warning(s)"
        ]
        for e in self.errors:
            lines.append(f"  {e}")
        return "\n".join(lines)


def _api_class_exists(name: str, service: Optional[str] = None) -> bool:
    """Return True if <name>.java exists anywhere under com/paytm/api/ on disk."""
    try:
        api_root = get_pgp_automation_java_main_root(service) / "com" / "paytm" / "api"
    except FileNotFoundError:
        return True  # can't verify without pgp_automation root — don't block
    if not api_root.exists():
        return True
    return any(api_root.rglob(f"{name}.java"))


def _spec_text(tc: TestCase) -> str:
    """All human-readable text from the spec for pattern scanning."""
    parts = [tc.assertion or "", " ".join(tc.steps or []), tc.precondition or "", tc.data_deps or ""]
    return " ".join(parts)


def validate_spec(
    cases: List[TestCase],
    service: Optional[str] = None,
) -> Tuple[List[TestCase], SpecValidationResult]:
    """
    Validate a list of TestCase specs.

    Returns:
      (valid_cases, result)  — valid_cases excludes any case with a HARD error.
    """
    result = SpecValidationResult()
    hard_methods: set = set()

    for tc in cases:
        # 1. Method name must be a valid Java identifier (HARD)
        if not _JAVA_IDENT_RE.match(tc.method_name):
            result.errors.append(SpecError(
                method_name=tc.method_name,
                severity=HARD,
                code="INVALID_JAVA_IDENT",
                message=f"'{tc.method_name}' is not a valid Java identifier — case skipped",
            ))
            hard_methods.add(tc.method_name)

        # 2. Class name must be a valid Java identifier (HARD)
        if not _JAVA_IDENT_RE.match(tc.class_name):
            result.errors.append(SpecError(
                method_name=tc.method_name,
                severity=HARD,
                code="INVALID_CLASS_NAME",
                message=f"class '{tc.class_name}' is not a valid Java identifier — case skipped",
            ))
            hard_methods.add(tc.method_name)

        # 3. Assertion must not be trivial (WARN)
        if not tc.assertion or _TRIVIAL_ASSERTION_RE.match(tc.assertion):
            result.errors.append(SpecError(
                method_name=tc.method_name,
                severity=WARN,
                code="TRIVIAL_ASSERTION",
                message=f"assertion is empty or trivial: '{tc.assertion}' — LLM may produce weak test",
            ))

        # 4. API classes referenced in spec text must exist on disk (WARN)
        for api_ref in set(_API_REF_RE.findall(_spec_text(tc))):
            if not _api_class_exists(api_ref, service=service):
                result.errors.append(SpecError(
                    method_name=tc.method_name,
                    severity=WARN,
                    code="API_NOT_FOUND",
                    message=f"API class '{api_ref}' not found in com/paytm/api/ — LLM may hallucinate it",
                ))

    valid_cases = [tc for tc in cases if tc.method_name not in hard_methods]
    return valid_cases, result
