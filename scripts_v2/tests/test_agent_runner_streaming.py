"""Unit tests for streaming callbacks, heartbeats, and log-path announcements."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
_UTIL = _SCRIPTS / "util"
for _p in (str(_SCRIPTS), str(_UTIL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agent_runner as ar  # noqa: E402
from edd import agent as edd_agent  # noqa: E402
from stream_parsers import get_parser  # noqa: E402


def _make_fake_stream_cli(tmp_path: Path, name: str, script: str) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / name
    exe.write_text(f"#!{sys.executable}\n{script}", encoding="utf-8")
    exe.chmod(0o700)
    return exe


def test_heartbeat_fires_on_silent_process() -> None:
    """Heartbeat fires periodically even when the subprocess produces zero output."""
    proc = ar._spawn([sys.executable, "-c", "import time; time.sleep(0.75)"])
    out = io.StringIO()
    beats: list[ar.HeartbeatInfo] = []
    rc = ar._stream_process(
        proc,
        out,
        timeout=5.0,
        on_heartbeat=beats.append,
        heartbeat_interval=0.2,
    )
    assert rc == 0
    assert len(beats) >= 2
    assert beats[0].elapsed_s >= 0.15
    assert beats[-1].elapsed_s > beats[0].elapsed_s
    assert all(b.output_lines == 0 and b.output_bytes == 0 for b in beats)
    assert all(b.last_tool_call is None for b in beats)


def test_heartbeat_tracks_last_tool_call_and_output_counters() -> None:
    """Heartbeat reports the most recent tool_call name and line/byte totals."""
    script = (
        "import json, sys, time\n"
        "print(json.dumps({'type': 'assistant', 'message': {'content': ["
        "{'type': 'tool_use', 'id': 't1', 'name': 'Read', 'input': {'file': 'a.f'}}]}}), flush=True)\n"
        "time.sleep(0.45)\n"
        "print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'done'}), flush=True)\n"
    )
    proc = ar._spawn([sys.executable, "-c", script])
    out = io.StringIO()
    events = []
    beats: list[ar.HeartbeatInfo] = []
    rc = ar._stream_process(
        proc,
        out,
        timeout=5.0,
        parser=get_parser("claude"),
        on_event=events.append,
        on_heartbeat=beats.append,
        heartbeat_interval=0.15,
    )
    assert rc == 0
    assert any(ev.kind == "tool_call" and ev.tool_name == "Read" for ev in events)
    assert any(ev.kind == "final" and ev.text == "done" for ev in events)
    assert len(beats) >= 2
    assert any(b.last_tool_call == "Read" and b.output_lines >= 1 and b.output_bytes > 0 for b in beats)


def test_on_event_exception_never_fails_agent_stream() -> None:
    """An exception inside on_event must be swallowed so the agent run succeeds."""
    script = (
        "import json\n"
        "print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'OK'}))\n"
    )
    proc = ar._spawn([sys.executable, "-c", script])
    out = io.StringIO()

    def boom(_ev):
        raise RuntimeError("observer bug")

    rc = ar._stream_process(
        proc,
        out,
        timeout=5.0,
        parser=get_parser("claude"),
        on_event=boom,
    )
    assert rc == 0


def test_run_agent_claude_stream_json_probe_events_and_log_path_at_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """run_agent parses stream-json probe/task for claude and prints log_path at start."""
    _make_fake_stream_cli(
        tmp_path,
        "claude",
        """
import json, sys
args = sys.argv[1:]
prompt = args[args.index('-p') + 1]
if prompt.startswith('Reply with exactly OK'):
    print(json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'OK'}]}}))
    print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'OK'}))
    sys.exit(0)
print(json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'c1', 'name': 'Bash', 'input': {'command': 'echo hi'}}]}}), flush=True)
print(json.dumps({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'c1', 'content': 'hi', 'is_error': False}]}}), flush=True)
print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'done', 'usage': {'input_tokens': 5, 'output_tokens': 2}}), flush=True)
""",
    )
    log_path = tmp_path / "logs" / "claude.log"
    events = []
    rc = ar.run_agent(
        "do work",
        args=[
            "claude",
            "-p",
            "{prompt}",
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--verbose",
        ],
        env={"PATH": str(tmp_path / "bin")},
        log_path=log_path,
        on_event=events.append,
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert f"[agent_runner] log: {log_path}" in captured.err
    assert [ev.kind for ev in events] == ["tool_call", "tool_result", "usage", "final"]
    assert events[0].tool_name == "Bash"
    assert events[-1].text == "done"


def test_run_agent_codex_json_probe_accepts_ok_and_rejects_error(tmp_path: Path) -> None:
    """codex --json preflight confirms OK via agent_message and fails on turn.failed."""
    _make_fake_stream_cli(
        tmp_path,
        "codex",
        """
import json, os, sys
mode = os.environ.get('CODEX_MODE', 'ok')
print(json.dumps({'type': 'thread.started', 'thread_id': 't1'}))
print(json.dumps({'type': 'turn.started'}))
if mode == 'fail':
    print(json.dumps({'type': 'turn.failed', 'error': {'message': 'quota'}}))
    sys.exit(0)
print(json.dumps({'type': 'item.completed', 'item': {'id': 'i1', 'type': 'agent_message', 'text': 'OK'}}))
print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 1, 'output_tokens': 1}}))
""",
    )
    args = ["codex", "exec", "{prompt}", "--json", "--sandbox", "workspace-write"]
    rc = ar.run_agent("task", args=args, env={"PATH": str(tmp_path / "bin"), "CODEX_MODE": "ok"})
    assert rc == 0

    with pytest.raises(ar.AgentCallFailed, match="preflight"):
        ar.run_agent("task", args=args, env={"PATH": str(tmp_path / "bin"), "CODEX_MODE": "fail"})


def test_edd_agent_run_announces_log_path_before_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """edd.agent.run logs the log_path at the START of the invocation, before run_agent runs."""
    actions: list[str] = []
    seen_before_run: list[str] = []

    monkeypatch.setattr(edd_agent.log, "action", lambda msg, **_k: actions.append(msg))

    def fake_run_agent(*_a, **_k):
        seen_before_run.extend(actions)
        return 0

    monkeypatch.setattr(edd_agent, "run_agent", fake_run_agent)
    log_path = tmp_path / "agent.log"
    rc = edd_agent.run("hello", "TDD fix", tmp_path, log_path=log_path)
    assert rc == 0
    assert len(seen_before_run) == 1
    assert str(log_path) in seen_before_run[0]


def test_config_json_enables_streaming_json_for_all_three_backends() -> None:
    """configs/config.json configures streaming JSON flags for claude, agy, and codex."""
    claude = ar.load_agent_config("claude")
    assert "--output-format" in claude["args"]
    assert "stream-json" in claude["args"]
    assert "--verbose" in claude["args"]

    agy = ar.load_agent_config("agy")
    assert "--output-format" in agy["args"]
    assert "stream-json" in agy["args"]

    codex = ar.load_agent_config("codex")
    assert "--json" in codex["args"]
