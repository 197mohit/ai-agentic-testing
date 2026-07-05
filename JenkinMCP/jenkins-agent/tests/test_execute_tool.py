"""Tests for the execute_tool dispatcher."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from guardrails import GuardrailError
from dispatcher import execute_tool


class TestExecuteTool:
    def test_unknown_tool_returns_error(self):
        result = execute_tool({}, "nonexistent_tool", {})
        assert "error" in result
        assert "Unknown tool" in result["error"]

    def test_successful_dict_result(self):
        dispatch = {"my_tool": lambda _: {"key": "value"}}
        result = execute_tool(dispatch, "my_tool", {})
        assert result == {"key": "value"}

    def test_string_result_wrapped(self):
        dispatch = {"log_tool": lambda _: "some log text"}
        result = execute_tool(dispatch, "log_tool", {})
        assert result == {"output": "some log text"}

    def test_list_result_wrapped(self):
        dispatch = {"list_tool": lambda _: [{"name": "a"}, {"name": "b"}]}
        result = execute_tool(dispatch, "list_tool", {})
        assert result["count"] == 2
        assert len(result["items"]) == 2

    def test_guardrail_error_caught(self):
        def blocked(_):
            raise GuardrailError("Not allowed")

        dispatch = {"guarded": blocked}
        result = execute_tool(dispatch, "guarded", {})
        assert "Guardrail blocked" in result["error"]

    def test_generic_exception_caught(self):
        def exploding(_):
            raise RuntimeError("boom")

        dispatch = {"broken": exploding}
        result = execute_tool(dispatch, "broken", {})
        assert "RuntimeError" in result["error"]
        assert "boom" in result["error"]

    def test_args_forwarded(self):
        received = {}

        def capture(args):
            received.update(args)
            return {"ok": True}

        dispatch = {"capture": capture}
        execute_tool(dispatch, "capture", {"a": 1, "b": "two"})
        assert received == {"a": 1, "b": "two"}
