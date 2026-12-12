"""Streaming JSONL parsers for agent CLIs (claude, agy, codex).

Normalizes backend-specific NDJSON lines into backend-agnostic StreamEvent
records.  Zero external dependencies (stdlib only; OTel-agnostic).

Critical invariant:
    parse_line() MUST NEVER raise.  Malformed JSON, non-JSON text, or unknown
    schemas always fall back to a ``raw`` StreamEvent so an agent invocation
    can never fail due to output-parsing issues.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Sequence

EventKind = Literal[
    "tool_call",
    "tool_result",
    "text",
    "usage",
    "final",
    "raw",
]


@dataclass(frozen=True)
class StreamEvent:
    """Normalized event emitted from one line of agent CLI output."""

    kind: EventKind
    backend: str
    tool_name: str = ""
    tool_call_id: str = ""
    tool_input: Any = None
    tool_output: str = ""
    is_error: bool = False
    text: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    status: str = ""
    error: str = ""
    raw_line: str = ""
    raw_data: dict[str, Any] | None = None


def _raw_event(
    backend: str,
    line: str,
    *,
    raw_data: dict[str, Any] | None = None,
    text: str | None = None,
    is_error: bool = False,
    error: str = "",
) -> StreamEvent:
    return StreamEvent(
        kind="raw",
        backend=backend,
        text=line if text is None else text,
        is_error=is_error,
        error=error,
        raw_line=line,
        raw_data=raw_data,
    )


def _stringify(value: Any) -> str:
    """Convert heterogeneous tool output / content payloads into a string."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
            else:
                try:
                    parts.append(json.dumps(item, ensure_ascii=False))
                except TypeError:
                    parts.append(str(item))
        return "\n".join(parts)
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


class StreamParser:
    """Base parser with guaranteed non-raising fallback to ``raw`` events."""

    backend: str = "raw"

    def parse_line(self, line: str) -> list[StreamEvent]:
        """Parse one line of stdout/stderr into zero or more StreamEvents.

        Blank lines return ``[]``.  Any parse error or unexpected structure
        falls back to ``[StreamEvent(kind="raw", ...)]``.
        """
        stripped = line.rstrip("\r\n")
        if not stripped.strip():
            return []
        try:
            data = json.loads(stripped)
        except Exception:
            return [_raw_event(self.backend, stripped)]
        if not isinstance(data, dict):
            return [_raw_event(self.backend, stripped)]
        try:
            events = self._parse_obj(data, stripped)
        except Exception:
            return [_raw_event(self.backend, stripped, raw_data=data)]
        if not events:
            return [_raw_event(self.backend, stripped, raw_data=data)]
        return events

    def _parse_obj(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        return [_raw_event(self.backend, raw_line, raw_data=data)]


class RawStreamParser(StreamParser):
    """Fallback parser for plain-text or unknown backends."""

    def __init__(self, backend: str = "raw") -> None:
        self.backend = backend

    def parse_line(self, line: str) -> list[StreamEvent]:
        stripped = line.rstrip("\r\n")
        if not stripped.strip():
            return []
        return [_raw_event(self.backend, stripped)]


class ClaudeStreamParser(StreamParser):
    """Parser for ``claude -p ... --output-format stream-json --verbose``.

    Grounded in real Claude Code CLI output:
      - ``type="assistant"``: ``message.content`` blocks (``text``, ``tool_use``, ``thinking``)
      - ``type="user"``: ``message.content`` blocks (``tool_result``)
      - ``type="result"``: terminal summary with ``result``, ``usage``, ``total_cost_usd``, ``is_error``
      - ``type="system"``: lifecycle/metadata (``init``, ``thinking_tokens``, etc.) -> ``raw``
    """

    backend = "claude"

    def _parse_obj(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        ev_type = data.get("type")

        if ev_type == "assistant":
            return self._parse_assistant(data, raw_line)

        if ev_type == "user":
            return self._parse_user(data, raw_line)

        if ev_type == "result":
            return self._parse_result(data, raw_line)

        return [_raw_event(self.backend, raw_line, raw_data=data)]

    def _parse_assistant(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        msg = data.get("message")
        if not isinstance(msg, dict):
            return [_raw_event(self.backend, raw_line, raw_data=data)]
        content = msg.get("content")
        if not isinstance(content, list):
            return [_raw_event(self.backend, raw_line, raw_data=data)]

        events: list[StreamEvent] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                text = block.get("text")
                if isinstance(text, str):
                    events.append(StreamEvent(
                        kind="text",
                        backend=self.backend,
                        text=text,
                        raw_line=raw_line,
                        raw_data=data,
                    ))
            elif btype == "tool_use":
                events.append(StreamEvent(
                    kind="tool_call",
                    backend=self.backend,
                    tool_name=str(block.get("name") or ""),
                    tool_call_id=str(block.get("id") or ""),
                    tool_input=block.get("input"),
                    raw_line=raw_line,
                    raw_data=data,
                ))
        return events or [_raw_event(self.backend, raw_line, raw_data=data)]

    def _parse_user(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        msg = data.get("message")
        if not isinstance(msg, dict):
            return [_raw_event(self.backend, raw_line, raw_data=data)]
        content = msg.get("content")
        if not isinstance(content, list):
            return [_raw_event(self.backend, raw_line, raw_data=data)]

        events: list[StreamEvent] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                events.append(StreamEvent(
                    kind="tool_result",
                    backend=self.backend,
                    tool_call_id=str(block.get("tool_use_id") or ""),
                    tool_output=_stringify(block.get("content")),
                    is_error=bool(block.get("is_error", False)),
                    raw_line=raw_line,
                    raw_data=data,
                ))
        return events or [_raw_event(self.backend, raw_line, raw_data=data)]

    def _parse_result(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        events: list[StreamEvent] = []
        usage = data.get("usage")
        if isinstance(usage, dict) and usage:
            usage_copy = dict(usage)
            if "total_cost_usd" in data:
                usage_copy["total_cost_usd"] = data["total_cost_usd"]
            if "duration_ms" in data:
                usage_copy["duration_ms"] = data["duration_ms"]
            events.append(StreamEvent(
                kind="usage",
                backend=self.backend,
                usage=usage_copy,
                raw_line=raw_line,
                raw_data=data,
            ))

        is_error = bool(data.get("is_error", False)) or data.get("subtype") == "error"
        result_text = data.get("result")
        text = result_text if isinstance(result_text, str) else ""
        error_msg = text if is_error else str(data.get("error") or "")
        events.append(StreamEvent(
            kind="final",
            backend=self.backend,
            text=text,
            status="error" if is_error else "success",
            is_error=is_error,
            error=error_msg,
            raw_line=raw_line,
            raw_data=data,
        ))
        return events


class AgyStreamParser(StreamParser):
    """Parser for ``agy -p ... --output-format stream-json``.

    Verified live shapes:
      - ``event="init"`` -> ``raw``
      - ``event="step_update"`` with ``step_update={step_index, state, step_type, ...}``
      - ``event="result"`` with ``result={status, response, error, usage, ...}``
    """

    backend = "agy"

    def _parse_obj(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        ev_type = data.get("event", data.get("type"))

        if ev_type == "result":
            return self._parse_result(data, raw_line)

        if ev_type == "step_update":
            return self._parse_step_update(data, raw_line)

        if ev_type in ("tool_call", "tool_use"):
            payload = data.get(ev_type) if isinstance(data.get(ev_type), dict) else data
            return [StreamEvent(
                kind="tool_call",
                backend=self.backend,
                tool_name=str(payload.get("name") or payload.get("tool") or ""),
                tool_call_id=str(payload.get("id") or payload.get("call_id") or ""),
                tool_input=payload.get("input", payload.get("args")),
                raw_line=raw_line,
                raw_data=data,
            )]

        if ev_type == "tool_result":
            payload = data.get("tool_result") if isinstance(data.get("tool_result"), dict) else data
            return [StreamEvent(
                kind="tool_result",
                backend=self.backend,
                tool_name=str(payload.get("name") or payload.get("tool") or ""),
                tool_call_id=str(payload.get("id") or payload.get("call_id") or payload.get("tool_use_id") or ""),
                tool_output=_stringify(payload.get("output", payload.get("content", payload.get("result")))),
                is_error=bool(payload.get("is_error", False) or payload.get("error")),
                raw_line=raw_line,
                raw_data=data,
            )]

        if ev_type in ("text", "assistant", "message"):
            text = data.get("text") or data.get("content") or data.get("response")
            if isinstance(text, str) and text:
                return [StreamEvent(
                    kind="text",
                    backend=self.backend,
                    text=text,
                    raw_line=raw_line,
                    raw_data=data,
                )]

        if ev_type == "usage" and isinstance(data.get("usage"), dict):
            return [StreamEvent(
                kind="usage",
                backend=self.backend,
                usage=dict(data["usage"]),
                raw_line=raw_line,
                raw_data=data,
            )]

        return [_raw_event(self.backend, raw_line, raw_data=data)]

    def _parse_step_update(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        step = data.get("step_update")
        if not isinstance(step, dict):
            return [_raw_event(self.backend, raw_line, raw_data=data)]

        step_type = str(step.get("step_type") or "")
        tool_name = str(step.get("tool_name") or step.get("tool") or "")
        if tool_name or step_type in ("tool_call", "tool_use", "run_command", "command"):
            state = str(step.get("state") or "").upper()
            call_id = str(step.get("call_id") or step.get("step_index") or "")
            name = tool_name or step_type
            if state == "DONE" and ("output" in step or "result" in step or "error" in step):
                return [StreamEvent(
                    kind="tool_result",
                    backend=self.backend,
                    tool_name=name,
                    tool_call_id=call_id,
                    tool_output=_stringify(step.get("output", step.get("result", step.get("error")))),
                    is_error=bool(step.get("is_error", False) or step.get("error")),
                    raw_line=raw_line,
                    raw_data=data,
                )]
            return [StreamEvent(
                kind="tool_call",
                backend=self.backend,
                tool_name=name,
                tool_call_id=call_id,
                tool_input=step.get("input", step.get("args")),
                raw_line=raw_line,
                raw_data=data,
            )]

        text = step.get("text") or step.get("response")
        if isinstance(text, str) and text and step_type not in ("user_input", "error_message"):
            return [StreamEvent(
                kind="text",
                backend=self.backend,
                text=text,
                raw_line=raw_line,
                raw_data=data,
            )]

        return [_raw_event(self.backend, raw_line, raw_data=data)]

    def _parse_result(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        res = data.get("result") if isinstance(data.get("result"), dict) else data
        events: list[StreamEvent] = []

        usage = res.get("usage")
        if isinstance(usage, dict) and usage:
            usage_copy = dict(usage)
            if "duration_seconds" in res:
                usage_copy["duration_seconds"] = res["duration_seconds"]
            events.append(StreamEvent(
                kind="usage",
                backend=self.backend,
                usage=usage_copy,
                raw_line=raw_line,
                raw_data=data,
            ))

        status_raw = str(res.get("status") or "").upper()
        is_error = status_raw == "ERROR" or bool(res.get("error"))
        response = res.get("response")
        text = response if isinstance(response, str) else ""
        error_msg = str(res.get("error") or "")
        events.append(StreamEvent(
            kind="final",
            backend=self.backend,
            text=text,
            status="error" if is_error else "success",
            is_error=is_error,
            error=error_msg,
            raw_line=raw_line,
            raw_data=data,
        ))
        return events


class CodexStreamParser(StreamParser):
    """Parser for ``codex exec ... --json``.

    Verified live shapes:
      - ``type="thread.started"`` / ``type="turn.started"`` -> ``raw``
      - ``type="error"`` -> ``raw`` (with ``is_error=True``)
      - ``type="turn.failed"`` -> ``final`` (with ``status="error"``)
    Documented success-path shapes:
      - ``type="item.started"`` / ``type="item.completed"``
        (``agent_message``, ``command_execution``, ``mcp_tool_call``, ``file_change``)
      - ``type="turn.completed"`` -> ``usage`` + ``final``
    """

    backend = "codex"

    def _parse_obj(self, data: dict[str, Any], raw_line: str) -> list[StreamEvent]:
        ev_type = data.get("type")

        if ev_type in ("item.started", "item.completed"):
            return self._parse_item(ev_type, data, raw_line)

        if ev_type == "turn.completed":
            events: list[StreamEvent] = []
            usage = data.get("usage")
            if isinstance(usage, dict) and usage:
                events.append(StreamEvent(
                    kind="usage",
                    backend=self.backend,
                    usage=dict(usage),
                    raw_line=raw_line,
                    raw_data=data,
                ))
            events.append(StreamEvent(
                kind="final",
                backend=self.backend,
                status="success",
                is_error=False,
                raw_line=raw_line,
                raw_data=data,
            ))
            return events

        if ev_type == "turn.failed":
            err = data.get("error")
            if isinstance(err, dict):
                err_msg = str(err.get("message") or "")
            else:
                err_msg = str(err or "")
            return [StreamEvent(
                kind="final",
                backend=self.backend,
                status="error",
                is_error=True,
                error=err_msg,
                raw_line=raw_line,
                raw_data=data,
            )]

        if ev_type == "error":
            msg = str(data.get("message") or "")
            return [_raw_event(
                self.backend,
                raw_line,
                raw_data=data,
                text=msg,
                is_error=True,
                error=msg,
            )]

        return [_raw_event(self.backend, raw_line, raw_data=data)]

    def _parse_item(
        self,
        ev_type: str,
        data: dict[str, Any],
        raw_line: str,
    ) -> list[StreamEvent]:
        item = data.get("item")
        if not isinstance(item, dict):
            return [_raw_event(self.backend, raw_line, raw_data=data)]

        item_type = item.get("type")
        item_id = str(item.get("id") or "")

        if item_type == "agent_message":
            text = item.get("text")
            if isinstance(text, str) and text:
                return [StreamEvent(
                    kind="text",
                    backend=self.backend,
                    text=text,
                    raw_line=raw_line,
                    raw_data=data,
                )]
            return [_raw_event(self.backend, raw_line, raw_data=data)]

        if item_type == "command_execution":
            if ev_type == "item.started":
                return [StreamEvent(
                    kind="tool_call",
                    backend=self.backend,
                    tool_name="command_execution",
                    tool_call_id=item_id,
                    tool_input={"command": item.get("command", "")},
                    raw_line=raw_line,
                    raw_data=data,
                )]
            exit_code = item.get("exit_code")
            failed = item.get("status") == "failed" or (exit_code is not None and exit_code != 0)
            return [StreamEvent(
                kind="tool_result",
                backend=self.backend,
                tool_name="command_execution",
                tool_call_id=item_id,
                tool_output=_stringify(item.get("aggregated_output")),
                is_error=failed,
                raw_line=raw_line,
                raw_data=data,
            )]

        if item_type == "mcp_tool_call":
            server = str(item.get("server") or "")
            tool = str(item.get("tool") or "")
            name = f"{server}:{tool}".strip(":") or "mcp_tool_call"
            if ev_type == "item.started":
                return [StreamEvent(
                    kind="tool_call",
                    backend=self.backend,
                    tool_name=name,
                    tool_call_id=item_id,
                    tool_input=item.get("arguments"),
                    raw_line=raw_line,
                    raw_data=data,
                )]
            err = item.get("error")
            failed = bool(err) or item.get("status") == "failed"
            return [StreamEvent(
                kind="tool_result",
                backend=self.backend,
                tool_name=name,
                tool_call_id=item_id,
                tool_output=_stringify(err if err else item.get("result")),
                is_error=failed,
                raw_line=raw_line,
                raw_data=data,
            )]

        if item_type == "file_change":
            if ev_type == "item.started":
                return [StreamEvent(
                    kind="tool_call",
                    backend=self.backend,
                    tool_name="file_change",
                    tool_call_id=item_id,
                    tool_input=item.get("changes"),
                    raw_line=raw_line,
                    raw_data=data,
                )]
            return [StreamEvent(
                kind="tool_result",
                backend=self.backend,
                tool_name="file_change",
                tool_call_id=item_id,
                tool_output=_stringify(item.get("changes")),
                is_error=item.get("status") == "failed",
                raw_line=raw_line,
                raw_data=data,
            )]

        return [_raw_event(self.backend, raw_line, raw_data=data)]


_PARSER_CLASSES: dict[str, type[StreamParser]] = {
    "claude": ClaudeStreamParser,
    "agy": AgyStreamParser,
    "codex": CodexStreamParser,
}


def get_parser(backend: str | None) -> StreamParser:
    """Return a StreamParser for *backend* (executable path or profile name).

    Unknown or missing backends return a :class:`RawStreamParser`.
    """
    if not backend:
        return RawStreamParser("raw")
    key = Path(backend).name.lower()
    cls = _PARSER_CLASSES.get(key)
    if cls is not None:
        return cls()
    return RawStreamParser(key)


def extract_final_text(events: Sequence[StreamEvent]) -> str:
    """Extract the final assistant text from a sequence of StreamEvents.

    Prefers the last ``final`` event's ``text`` when non-empty; otherwise
    concatenates all ``text`` events; falls back to ``raw`` lines only when no
    structured ``final``/``text`` events were observed.
    """
    for ev in reversed(events):
        if ev.kind == "final" and ev.text:
            return ev.text
    texts = [ev.text for ev in events if ev.kind == "text" and ev.text]
    if texts:
        return "".join(texts)
    if any(ev.kind == "final" for ev in events):
        return ""
    return "\n".join(ev.raw_line for ev in events if ev.kind == "raw" and ev.raw_line)
