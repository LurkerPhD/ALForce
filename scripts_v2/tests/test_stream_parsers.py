"""Unit tests for scripts_v2/util/stream_parsers.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_UTIL = Path(__file__).resolve().parents[1] / "util"
if str(_UTIL) not in sys.path:
    sys.path.insert(0, str(_UTIL))

from stream_parsers import (  # noqa: E402
    AgyStreamParser,
    ClaudeStreamParser,
    CodexStreamParser,
    RawStreamParser,
    extract_final_text,
    get_parser,
)


def test_get_parser_resolves_names_and_paths() -> None:
    assert isinstance(get_parser("claude"), ClaudeStreamParser)
    assert isinstance(get_parser("/usr/local/bin/claude"), ClaudeStreamParser)
    assert isinstance(get_parser("agy"), AgyStreamParser)
    assert isinstance(get_parser("/home/user/.local/bin/agy"), AgyStreamParser)
    assert isinstance(get_parser("codex"), CodexStreamParser)
    assert isinstance(get_parser("/opt/bin/codex"), CodexStreamParser)
    assert isinstance(get_parser("unknown-cli"), RawStreamParser)
    assert isinstance(get_parser(None), RawStreamParser)


def test_claude_parser_realistic_stream() -> None:
    parser = get_parser("claude")
    lines = [
        json.dumps({"type": "system", "subtype": "init", "cwd": "/tmp/lane-d", "tools": ["Bash"]}),
        json.dumps({"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 5}),
        json.dumps({
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "Check files first."},
                    {"type": "text", "text": "Running ls."},
                    {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}},
                ],
            },
        }),
        json.dumps({
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": "a.txt\n", "is_error": False},
                ],
            },
        }),
        json.dumps({
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "OK"}]},
        }),
        json.dumps({
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "OK",
            "duration_ms": 1235,
            "total_cost_usd": 0.05,
            "usage": {"input_tokens": 12348, "output_tokens": 73, "cache_read_input_tokens": 640},
        }),
    ]

    events = [ev for ln in lines for ev in parser.parse_line(ln)]
    kinds = [ev.kind for ev in events]
    assert kinds == ["raw", "raw", "text", "tool_call", "tool_result", "text", "usage", "final"]

    tool_call = next(ev for ev in events if ev.kind == "tool_call")
    assert tool_call.tool_name == "Bash"
    assert tool_call.tool_call_id == "toolu_1"
    assert tool_call.tool_input == {"command": "ls"}

    tool_result = next(ev for ev in events if ev.kind == "tool_result")
    assert tool_result.tool_call_id == "toolu_1"
    assert tool_result.tool_output == "a.txt\n"
    assert tool_result.is_error is False

    usage = next(ev for ev in events if ev.kind == "usage")
    assert usage.usage["input_tokens"] == 12348
    assert usage.usage["output_tokens"] == 73
    assert usage.usage["total_cost_usd"] == 0.05

    final = next(ev for ev in events if ev.kind == "final")
    assert final.status == "success"
    assert final.is_error is False
    assert final.text == "OK"
    assert extract_final_text(events) == "OK"


def test_agy_parser_real_error_and_success_shapes() -> None:
    parser = get_parser("agy")
    error_lines = [
        json.dumps({"event": "init", "conversation_id": "c1", "init": {"cwd": "/tmp/lane-d"}}),
        json.dumps({"event": "step_update", "step_update": {"step_index": 0, "state": "DONE", "step_type": "user_input"}}),
        json.dumps({"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "error_message"}}),
        json.dumps({
            "event": "result",
            "result": {
                "conversation_id": "c1",
                "status": "ERROR",
                "response": "",
                "error": "Third-party quota reached.",
                "duration_seconds": 0,
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            },
        }),
    ]
    events = [ev for ln in error_lines for ev in parser.parse_line(ln)]
    assert [ev.kind for ev in events] == ["raw", "raw", "raw", "usage", "final"]
    final = events[-1]
    assert final.status == "error"
    assert final.is_error is True
    assert "quota" in final.error

    success_lines = [
        json.dumps({
            "event": "step_update",
            "step_update": {"step_index": 1, "state": "RUNNING", "step_type": "tool_call", "tool_name": "view_file", "input": {"path": "a.py"}},
        }),
        json.dumps({
            "event": "step_update",
            "step_update": {"step_index": 1, "state": "DONE", "step_type": "tool_call", "tool_name": "view_file", "output": "file contents"},
        }),
        json.dumps({
            "event": "result",
            "result": {"status": "SUCCESS", "response": "OK", "usage": {"input_tokens": 10, "output_tokens": 2}},
        }),
    ]
    ok_events = [ev for ln in success_lines for ev in parser.parse_line(ln)]
    assert [ev.kind for ev in ok_events] == ["tool_call", "tool_result", "usage", "final"]
    assert ok_events[0].tool_name == "view_file"
    assert ok_events[1].tool_output == "file contents"
    assert extract_final_text(ok_events) == "OK"


def test_codex_parser_real_failure_and_success_shapes() -> None:
    parser = get_parser("codex")
    fail_lines = [
        json.dumps({"type": "thread.started", "thread_id": "t-1"}),
        json.dumps({"type": "turn.started"}),
        json.dumps({"type": "error", "message": "You've hit your usage limit."}),
        json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit."}}),
    ]
    fail_events = [ev for ln in fail_lines for ev in parser.parse_line(ln)]
    assert [ev.kind for ev in fail_events] == ["raw", "raw", "raw", "final"]
    assert fail_events[2].is_error is True
    assert fail_events[3].status == "error"
    assert fail_events[3].is_error is True
    assert "usage limit" in fail_events[3].error

    ok_lines = [
        json.dumps({"type": "thread.started", "thread_id": "t-2"}),
        json.dumps({"type": "turn.started"}),
        json.dumps({
            "type": "item.started",
            "item": {"id": "item_1", "type": "command_execution", "command": "pytest -q", "status": "in_progress"},
        }),
        json.dumps({
            "type": "item.completed",
            "item": {"id": "item_1", "type": "command_execution", "command": "pytest -q", "aggregated_output": "1 passed", "exit_code": 0, "status": "completed"},
        }),
        json.dumps({
            "type": "item.completed",
            "item": {"id": "item_2", "type": "agent_message", "text": "OK"},
        }),
        json.dumps({
            "type": "turn.completed",
            "usage": {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 5},
        }),
    ]
    ok_events = [ev for ln in ok_lines for ev in parser.parse_line(ln)]
    assert [ev.kind for ev in ok_events] == ["raw", "raw", "tool_call", "tool_result", "text", "usage", "final"]
    assert ok_events[2].tool_name == "command_execution"
    assert ok_events[3].tool_output == "1 passed"
    assert ok_events[3].is_error is False
    assert ok_events[5].usage["output_tokens"] == 5
    assert ok_events[6].status == "success"
    assert extract_final_text(ok_events) == "OK"


@pytest.mark.parametrize("backend", ["claude", "agy", "codex", "unknown"])
@pytest.mark.parametrize(
    "bad_line",
    [
        "{not valid json",
        "plain text log line",
        "[1, 2, 3]",
        "42",
        "null",
        '{"unknown_key": 123}',
        '{"type": "assistant", "message": "not-a-dict"}',
        '{"type": "assistant", "message": {"content": "not-a-list"}}',
        '{"type": "user", "message": {"content": [123, null]}}',
        '{"type": "result", "usage": "bad", "result": 999}',
        '{"event": "step_update", "step_update": 123}',
        '{"event": "result", "result": "bad"}',
        '{"type": "item.completed", "item": "bad"}',
        '{"type": "turn.failed", "error": 123}',
    ],
)
def test_parsers_never_raise_on_malformed_or_unknown_input(backend: str, bad_line: str) -> None:
    parser = get_parser(backend)
    events = parser.parse_line(bad_line)
    assert isinstance(events, list)
    assert len(events) >= 1
    assert all(ev.backend == (backend if backend != "unknown" else "unknown") for ev in events)


def test_blank_lines_produce_no_events() -> None:
    for backend in ("claude", "agy", "codex", "raw"):
        parser = get_parser(backend)
        assert parser.parse_line("") == []
        assert parser.parse_line("   \n") == []
