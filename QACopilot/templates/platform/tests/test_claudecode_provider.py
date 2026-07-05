"""Tests for Claude Code CLI error parsing."""
from qacopilot.llm.claudecode_provider import (
    _cli_error_message,
    _is_rate_limit_message,
    _parse_cli_json,
)


def test_parse_rate_limit_json():
    stdout = (
        '{"type":"result","is_error":true,'
        '"result":"You\'ve hit your limit · resets 2:10pm (Asia/Calcutta)"}'
    )
    data = _parse_cli_json(stdout)
    assert data is not None
    assert data["is_error"] is True


def test_cli_error_message_from_stdout_json_not_stderr():
    stdout = (
        '{"type":"result","is_error":true,'
        '"result":"You\'ve hit your limit · resets 2:10pm (Asia/Calcutta)"}'
    )
    msg = _cli_error_message(1, stdout, "")
    assert "hit your limit" in msg
    assert _is_rate_limit_message(msg)


def test_cli_error_message_prefers_stderr_when_present():
    msg = _cli_error_message(1, "", "permission denied")
    assert msg == "permission denied"
