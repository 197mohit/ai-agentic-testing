"""Unit tests for token-reduction helpers."""
from __future__ import annotations

from qacopilot.core.compile_repair import (
    REPAIR_COMPILE_ERROR_TAIL_CHARS,
    REPAIR_PRIOR_METHOD_MAX_CHARS,
    filter_cases_for_repair,
    failing_method_names,
)
from qacopilot.core.diff_summary_prompt import (
    DIFF_BODY_CHARS,
    FRAMEWORK_CONTEXT_CHARS,
    build_diff_summary_prompt,
)
from qacopilot.core.test_parser import TestCase


def _case(name: str) -> TestCase:
    return TestCase(
        class_name="FooTest",
        package="scripts.foo",
        method_name=name,
        test_type="API",
        priority="P1",
        precondition="",
        steps=[],
        assertion="ok",
        data_deps="",
        ticket_id="PG-1",
    )


def test_failing_method_names_subset():
    err = "FooTest.java:10: error: cannot find symbol\n  symbol: method testAlpha()"
    known = ["testAlpha", "testBeta"]
    assert failing_method_names(err, known) == {"testAlpha"}


def test_filter_cases_for_repair_narrows():
    cases = [_case("testAlpha"), _case("testBeta")]
    err = "symbol: method testAlpha"
    subset = filter_cases_for_repair(cases, err)
    assert len(subset) == 1
    assert subset[0].method_name == "testAlpha"


def test_filter_cases_fallback_when_no_match():
    cases = [_case("testAlpha")]
    assert filter_cases_for_repair(cases, "generic compile error") == cases


def test_diff_summary_prompt_slices():
    prompt = build_diff_summary_prompt(
        "PG-99",
        framework_context="x" * 10000,
        changed_files=["a.java"],
        diff_stat="1 file",
        full_diff="d" * 10000,
    )
    assert "PG-99" in prompt
    assert "x" * FRAMEWORK_CONTEXT_CHARS in prompt
    assert "d" * DIFF_BODY_CHARS in prompt
    assert "d" * (DIFF_BODY_CHARS + 50) not in prompt


def test_repair_caps_are_sane():
    assert REPAIR_PRIOR_METHOD_MAX_CHARS <= 5000
    assert REPAIR_COMPILE_ERROR_TAIL_CHARS <= 3000


def test_java_api_minimal_smaller_than_full():
    from qacopilot.core.java_api_tier import resolve_java_api_paths
    from qacopilot.core.service_skill import get_skill

    raw = get_skill("insta").java_api_index_raw()
    full = resolve_java_api_paths(raw, "full")
    minimal = resolve_java_api_paths(raw, "minimal")
    assert len(minimal) < len(full)
    assert any("BankResponseServiceAPI" in p for p in minimal)


def test_java_api_repair_adds_error_class():
    from qacopilot.core.java_api_tier import resolve_java_api_paths
    from qacopilot.core.service_skill import get_skill

    raw = get_skill("insta").java_api_index_raw()
    minimal = resolve_java_api_paths(raw, "minimal")
    repair = resolve_java_api_paths(
        raw,
        "repair",
        compile_error="symbol: class withdrawRequest",
    )
    assert len(repair) >= len(minimal)
    assert any("withdrawRequest" in p for p in repair)


def test_impl_prefix_insta_uses_minimal_tier():
    from qacopilot.core.impl_prompt_prefix import build_impl_prompt_prefix

    p = build_impl_prompt_prefix("insta", api_tier="minimal")
    assert p.java_api_tier == "minimal"
    assert p.java_api_file_count <= 8
    assert p.char_count < 80_000
