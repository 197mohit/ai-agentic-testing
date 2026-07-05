"""Tests for cooperative run cancellation."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from qacopilot.core.run_control import (
    RunCancelled,
    assert_run_not_cancelled,
    cancellation_reason,
    is_run_cancelled,
)
from qacopilot.core.run_state import RUNS_DIR


_RUN_ID = "5d9eee1a-71a0-4238-8ee1-a74d1fee5501"


def test_is_run_cancelled_false_without_run_id():
    assert is_run_cancelled(None) is False
    assert is_run_cancelled("not-a-uuid") is False


@patch("qacopilot.core.run_control.db.get_run")
def test_is_run_cancelled_from_sqlite_error(mock_get_run):
    mock_get_run.return_value = {
        "run_id": _RUN_ID,
        "status": "running",
        "error": "cancelled by user",
    }
    assert is_run_cancelled(_RUN_ID) is True
    assert cancellation_reason(_RUN_ID) == "cancelled by user"


@patch("qacopilot.core.run_control.db.get_run")
def test_is_run_cancelled_ignores_non_cancel_failures(mock_get_run):
    mock_get_run.return_value = {
        "run_id": _RUN_ID,
        "status": "failed",
        "error": "scaffold: max retries exceeded",
    }
    assert is_run_cancelled(_RUN_ID) is False


@patch("qacopilot.core.run_control.db.get_run", return_value=None)
def test_is_run_cancelled_from_run_meta(mock_get_run, tmp_path, monkeypatch):
    monkeypatch.setattr("qacopilot.core.run_control.RUNS_DIR", tmp_path)
    run_dir = tmp_path / _RUN_ID
    run_dir.mkdir()
    (run_dir / "run_meta.json").write_text(
        json.dumps({"status": "failed", "error": "cancelled by user"}),
        encoding="utf-8",
    )
    assert is_run_cancelled(_RUN_ID) is True


@patch("qacopilot.core.run_control.db.get_run")
def test_assert_run_not_cancelled_raises(mock_get_run):
    mock_get_run.return_value = {"status": "failed", "error": "cancelled by user"}
    with pytest.raises(RunCancelled, match="cancelled by user"):
        assert_run_not_cancelled(_RUN_ID)
