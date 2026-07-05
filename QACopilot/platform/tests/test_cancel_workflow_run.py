"""Tests for cancel_workflow_run API helper."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from qacopilot.core.run_control import cancel_workflow_run, is_run_cancelled

_RUN_ID = "5d9eee1a-71a0-4238-8ee1-a74d1fee5501"


@patch("qacopilot.core.run_control.db.update_run")
@patch("qacopilot.core.run_state.fail_run")
@patch("qacopilot.core.run_control.db.get_run")
def test_cancel_running_run(mock_get_run, mock_fail_run, mock_update_run):
    mock_get_run.return_value = {
        "run_id": _RUN_ID,
        "status": "running",
        "current_stage": "scaffold",
        "error": None,
    }
    result = cancel_workflow_run(_RUN_ID)
    assert result["cancelled"] is True
    assert result["status"] == "failed"
    mock_update_run.assert_called_once_with(
        _RUN_ID,
        status="failed",
        error="cancelled by user",
        current_stage="scaffold",
    )
    mock_fail_run.assert_called_once_with(_RUN_ID, "scaffold", "cancelled by user")


@patch("qacopilot.core.run_control.db.get_run")
def test_cancel_idempotent_when_already_cancelled(mock_get_run):
    mock_get_run.return_value = {
        "run_id": _RUN_ID,
        "status": "running",
        "error": "cancelled by user",
    }
    result = cancel_workflow_run(_RUN_ID)
    assert result["cancelled"] is True
    assert result.get("already_cancelled") is True


@patch("qacopilot.core.run_control.db.get_run")
def test_cancel_rejects_completed(mock_get_run):
    mock_get_run.return_value = {
        "run_id": _RUN_ID,
        "status": "completed",
        "error": None,
    }
    result = cancel_workflow_run(_RUN_ID)
    assert result["cancelled"] is False
    assert "completed" in result["message"]


@patch("qacopilot.core.run_control.db.get_run", return_value=None)
def test_cancel_not_found(mock_get_run):
    with pytest.raises(LookupError):
        cancel_workflow_run(_RUN_ID)


@patch("qacopilot.core.run_control.db.update_run")
@patch("qacopilot.core.run_state.fail_run", side_effect=FileNotFoundError("no dir"))
@patch("qacopilot.core.run_control.db.get_run")
def test_cancel_without_run_directory(mock_get_run, mock_fail_run, mock_update_run):
    mock_get_run.return_value = {
        "run_id": _RUN_ID,
        "status": "queued",
        "current_stage": None,
        "error": None,
    }
    result = cancel_workflow_run(_RUN_ID)
    assert result["cancelled"] is True
    mock_update_run.assert_called_once()
    mock_fail_run.assert_called_once()
