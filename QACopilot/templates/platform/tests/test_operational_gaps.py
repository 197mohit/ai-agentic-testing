"""Tests for operational gaps: dedup, compile dirty main, cursor timeout."""
from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Generator
from unittest.mock import patch

import pytest


@contextmanager
def _isolated_state() -> Generator:
    import tempfile
    import pathlib

    with tempfile.TemporaryDirectory() as td:
        tmp_db = pathlib.Path(td) / "test.db"
        with patch("qacopilot.orchestrator.state.DB_PATH", tmp_db):
            from qacopilot.orchestrator import state as _s

            _s.init_db()
            yield _s


def test_find_active_workflow_run_dedup():
    with _isolated_state() as state:
        rid = str(uuid.uuid4())
        state.create_run(rid, "PG-6485", "insta", {})
        state.update_run(rid, status="running", current_stage="scaffold")
        active = state.find_active_workflow_run("pg-6485")
        assert active is not None
        assert active["run_id"] == rid

        state.update_run(rid, status="failed", error="done")
        assert state.find_active_workflow_run("PG-6485") is None


@patch("qacopilot.core.pgp_git_client.collect_all_dirty_java_paths")
def test_find_dirty_main_java_excludes_test_files(mock_collect):
    from qacopilot.core import compile_gate

    root = Path("/repo/pgp_automation")
    test_java = root / "src/test/java/scripts/FooTest.java"
    main_java = root / "src/main/java/com/paytm/pages/Helper.java"
    mock_collect.return_value = [test_java, main_java]

    dirty = compile_gate.find_dirty_main_java(exclude_paths=[test_java])
    assert len(dirty) == 1
    assert dirty[0].name == "Helper.java"


def test_normalize_symbol_list_coerces_string():
    from qacopilot.retrieval.retriever import _normalize_symbol_list

    assert _normalize_symbol_list("InitTxn ProcessTxn") == ["InitTxn", "ProcessTxn"]
    assert _normalize_symbol_list(["Foo", "Foo", ""]) == ["Foo"]


@patch("qacopilot.retrieval.es_client.is_available", return_value=True)
@patch("qacopilot.retrieval.es_client.search", return_value=[{"method_name": "initTxn"}])
@patch("qacopilot.retrieval.embedder.embed", return_value=[0.1] * 384)
def test_java_api_chunks_accepts_string_symbols(_emb, _search, _avail):
    from qacopilot.retrieval.retriever import get_java_api_chunks

    hits = get_java_api_chunks("InitTxn", "insta", limit=3)
    assert len(hits) == 1
    body = _search.call_args[0][1]
    terms = body["query"]["bool"]["should"][0]["constant_score"]["filter"]["terms"]
    assert terms["method_name"] == ["InitTxn"]


@patch.dict(os.environ, {"CURSOR_LLM_TIMEOUT_SECONDS": "1200"}, clear=False)
@patch("qacopilot.llm.cursor_auto_provider.get_platform_root")
@patch("qacopilot.llm.cursor_auto_provider.shutil.which", return_value="/usr/bin/node")
@patch("qacopilot.llm.cursor_auto_provider.load_routing_config")
def test_cursor_timeout_from_env(mock_cfg, _which, mock_root):
    from qacopilot.llm.cursor_auto_provider import CursorAutoProvider

    mock_cfg.return_value = {"cursor_auto": {"timeout_seconds": 300}}
    mock_root.return_value = Path("/tmp/qacopilot")
    script = Path("/tmp/qacopilot/scripts/cursor_llm_prompt.mjs")
    with patch.object(Path, "exists", return_value=True):
        p = CursorAutoProvider()
    assert p._timeout == 1200
