"""
CodeValidator: validates LLM-generated Java method bodies before writing to disk.
Catches generated code that would fail compile or produce a useless/trivial test.

All errors are HARD — a method that fails any check falls back to stub.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from ..skills.validation_rules import applicable_rules, check_declarative_rules

_MIN_BODY_CHARS = 200

_STRONG_ASSERTION_PATTERNS = [
    re.compile(r"\bsoftly\.assertThat\b"),
    re.compile(r"\bSoftAssertions\b"),
    re.compile(r"\bassertThat\b"),
    re.compile(r"\bassertEquals\b"),
    re.compile(r"\bassertTrue\b"),
    re.compile(r"\bassertFalse\b"),
    re.compile(r"\bassertNotNull\b"),
    re.compile(r"\.validateStatus\("),
    re.compile(r"\.validateRespCode\("),
    re.compile(r"\.validateGatewayName\("),
    re.compile(r"\.validatePaymentMode\("),
    re.compile(r"\.AssertAll\("),
    re.compile(r"\.assertAll\("),
    re.compile(r"\.jsonPath\(\)\.getString\("),
    re.compile(r"\.getStatusCode\(\)"),
]

# SoftAssertions declared but only TxnStatus/ResponsePage fluent validators used (no softly.assertThat).
_TXN_OR_PAGE_ASSERT_RE = re.compile(
    r"(txnStatus\.(validate|executeUntilNotPending)|responsePage\.validate|\.AssertAll\(|assertThat\(resp)",
    re.IGNORECASE,
)

_TRIVIAL_BODY_PATTERNS = [
    (re.compile(r"\bthrow\s+new\s+UnsupportedOperationException\b"), "UnsupportedOperationException stub"),
    # A3: catch fully-qualified variants e.g. org.testng.SkipException
    (re.compile(r"\bthrow\s+new\s+(?:\w+\.)*SkipException\b"), "SkipException stub"),
    (re.compile(r"//\s*TODO[:\s]"), "TODO comment — method not implemented"),
]

_TEST_ANNOTATION_RE = re.compile(r"@Test\b")
_SOFT_ASSERTION_RE = re.compile(r"\bsoftly\.assertThat\b")
_ASSERT_ALL_RE = re.compile(r"\bsoftly\.assertAll\s*\(")
# A2: detect SoftAssertions instantiation without any assertThat usage
_SOFT_ASSERTIONS_NEW_RE = re.compile(r"\bnew\s+SoftAssertions\s*\(")


def _check_soft_assertion_linkage(body: str) -> Optional[str]:
    """A1: Verify softly.assertThat() and softly.assertAll() are correctly paired.

    Three failure modes:
    - assertThat present, assertAll missing  → assertions queued but never flushed.
    - assertAll present, assertThat missing  → assertAll flushes nothing.
    - Both present but assertAll precedes the last assertThat → final assertions are dropped.
    """
    has_assert_that = bool(_SOFT_ASSERTION_RE.search(body))
    has_assert_all = bool(_ASSERT_ALL_RE.search(body))

    if has_assert_that and not has_assert_all:
        return "softly.assertThat() present but softly.assertAll() is missing — assertions never execute"

    if has_assert_all and not has_assert_that:
        return "softly.assertAll() called but no softly.assertThat() found — assertAll() has nothing to flush"

    if has_assert_that and has_assert_all:
        last_assert_that_pos = max(m.start() for m in _SOFT_ASSERTION_RE.finditer(body))
        if not _ASSERT_ALL_RE.search(body, last_assert_that_pos):
            return (
                "softly.assertAll() appears before all softly.assertThat() calls — "
                "assertions queued after assertAll() are silently dropped"
            )

    return None


@dataclass
class CodeError:
    method_name: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"[{self.code}] {self.method_name}: {self.message}"


@dataclass
class CodeValidationResult:
    errors: List[CodeError] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def summary(self) -> str:
        if self.ok:
            return "code validation: OK"
        lines = [f"code validation: {len(self.errors)} error(s)"]
        for e in self.errors:
            lines.append(f"  {e}")
        return "\n".join(lines)


def validate_code(
    method_name: str,
    java_source: str,
    *,
    service: str = "",
    providers: Optional[List[str]] = None,
) -> CodeValidationResult:
    """
    Validate a single LLM-generated Java method body.
    Returns CodeValidationResult; .ok == False means the method should fall back to stub.
    """
    result = CodeValidationResult()

    body = java_source.strip() if java_source else ""

    # 1. Non-empty body
    if len(body) < _MIN_BODY_CHARS:
        result.errors.append(CodeError(
            method_name=method_name,
            code="EMPTY_BODY",
            message=f"body is {len(body)} chars — minimum is {_MIN_BODY_CHARS}",
        ))
        return result  # further checks meaningless on an empty body

    # 2. Trivial body patterns (stub not replaced, TODO left in)
    for pattern, label in _TRIVIAL_BODY_PATTERNS:
        if pattern.search(body):
            result.errors.append(CodeError(
                method_name=method_name,
                code="TRIVIAL_BODY",
                message=f"contains {label}",
            ))

    # 3. Must have at least one strong assertion
    has_assertion = any(p.search(body) for p in _STRONG_ASSERTION_PATTERNS)
    if not has_assertion:
        result.errors.append(CodeError(
            method_name=method_name,
            code="NO_ASSERTION",
            message=(
                "no strong assertion found — expected one of: "
                "SoftAssertions, assertThat, assertEquals, validateStatus, AssertAll, etc."
            ),
        ))

    # 4. Must have @Test annotation — without it, TestNG silently ignores the method
    if not _TEST_ANNOTATION_RE.search(body):
        result.errors.append(CodeError(
            method_name=method_name,
            code="MISSING_TEST_ANNOTATION",
            message="@Test annotation missing — TestNG will not execute this method",
        ))

    # 5. A2: SoftAssertions created but softly.assertThat() never called (allow TxnStatus/resp asserts)
    if (
        _SOFT_ASSERTIONS_NEW_RE.search(body)
        and not _SOFT_ASSERTION_RE.search(body)
        and not _TXN_OR_PAGE_ASSERT_RE.search(body)
    ):
        result.errors.append(CodeError(
            method_name=method_name,
            code="SOFT_ASSERTIONS_NO_USAGE",
            message="SoftAssertions object created but softly.assertThat() never called — no assertions were made",
        ))

    # 6. A1: softly.assertThat / softly.assertAll linkage (ordering + presence)
    linkage_error = _check_soft_assertion_linkage(body)
    if linkage_error:
        result.errors.append(CodeError(
            method_name=method_name,
            code="MISSING_ASSERT_ALL",
            message=linkage_error,
        ))

    rules = applicable_rules(service=service, providers=providers, java_source=body)
    for rid, msg in check_declarative_rules(body, rules):
        result.errors.append(CodeError(
            method_name=method_name,
            code=f"SKILL_RULE:{rid}",
            message=msg,
        ))

    return result
