"""Unit tests for Phase 2 service_code_chunker."""
from qacopilot.retrieval.service_code_chunker import (
    body_checksum,
    build_enriched_content,
    chunk_java_file_service_code,
    make_chunk_id,
    should_index_java_path,
)


_SAMPLE_JAVA = """
package com.example.refund;

import java.util.List;

public class RefundService {
    public String processRefund(String orderId) {
        return orderId.toUpperCase();
    }

    public void validateStatus(String status) {
        if (status == null) {
            throw new IllegalArgumentException("status required");
        }
    }
}
"""


def test_should_index_java_path_main_only():
    assert should_index_java_path("src/main/java/com/example/Foo.java")
    assert not should_index_java_path("src/test/java/com/example/FooTest.java")
    assert not should_index_java_path("pom.xml")


def test_chunk_java_file_service_code_returns_methods():
    chunks = chunk_java_file_service_code(
        _SAMPLE_JAVA,
        file_path="src/main/java/com/example/refund/RefundService.java",
        service="refund-service",
        repo_id="refund-service",
    )
    assert len(chunks) >= 2
    names = {c.method_name for c in chunks}
    assert "processRefund" in names
    assert "validateStatus" in names
    for c in chunks:
        assert c.content
        assert c.body_checksum
        assert c.service == "refund-service"
        assert "package com.example.refund" in c.content


def test_make_chunk_id_stable():
    a = make_chunk_id("refund-service", "src/main/java/Foo.java", "Foo", "bar")
    b = make_chunk_id("refund-service", "src/main/java/Foo.java", "Foo", "bar")
    assert a == b
    assert len(a) == 20


def test_body_checksum_changes_with_body():
    assert body_checksum("a") != body_checksum("b")


def test_build_enriched_content_truncates():
    long_body = "x" * 8000
    text = build_enriched_content(
        "com.foo",
        ["import java.util.List;"],
        "Foo",
        "public class Foo {",
        "public void bar()",
        long_body,
        max_content_chars=500,
    )
    assert len(text) <= 520
    assert "truncated" in text
