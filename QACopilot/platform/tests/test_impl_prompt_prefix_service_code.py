"""Tests for service_code merge in build_impl_prompt_prefix."""
from unittest.mock import MagicMock, patch

from qacopilot.core.impl_prompt_prefix import build_impl_prompt_prefix
from qacopilot.retrieval.context_assembler import RetrievedContext


def test_service_context_merges_es_and_disk_blocks():
    es_block = "### RETRIEVED SERVICE CODE\nmethod body from ES"
    disk_block = "### CHANGED SERVICE FILES\nsignature from disk"

    mock_ctx = RetrievedContext(
        cookbook_chunks=[{"content": "cb", "section_title": "t", "chunk_type": "cookbook_pattern"}],
        service_code_chunks=[{"class_name": "Foo", "method_name": "bar", "content": "body", "source_file_path": "x.java"}],
        fallback_used=False,
    )
    mock_asm = MagicMock()
    mock_asm.assemble_for_phase.return_value = mock_ctx
    mock_asm.format_cookbook_section.return_value = "cookbook"
    mock_asm.format_service_code_section.return_value = es_block

    with patch("qacopilot.retrieval.config.RetrievalConfig.is_enabled_for", return_value=True), \
         patch("qacopilot.retrieval.context_assembler.RetrievalContextAssembler", return_value=mock_asm), \
         patch("qacopilot.core.impl_prompt_prefix.load_service_context", return_value=disk_block), \
         patch("qacopilot.core.impl_prompt_prefix.load_cookbook_filtered", return_value=""), \
         patch("qacopilot.core.impl_prompt_prefix.load_java_api_sources", return_value=""), \
         patch("qacopilot.core.impl_prompt_prefix.mine_test_examples", return_value=""), \
         patch("qacopilot.core.impl_prompt_prefix.load_business_invariants", return_value=""), \
         patch("qacopilot.core.impl_prompt_prefix.load_service_memory", return_value=""), \
         patch("qacopilot.core.impl_prompt_prefix.scan_api_classes", return_value="none found"):
        prefix = build_impl_prompt_prefix("refund-service", diff_text="refund test")

    assert es_block in prefix.service_context
    assert disk_block in prefix.service_context
    assert "---" in prefix.service_context
