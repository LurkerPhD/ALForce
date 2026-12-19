"""Real-time event persistence and log-rotation helpers (P2b).

Writes normalized harness, agent, build, test, and benchmark events into
``Store.events`` (``events(id, ts, run_id, workflow_id, unit_key, span,
kind, data_json)``).  Intentionally OTel-agnostic (no OpenTelemetry
dependencies; Phoenix tracing is deferred to P10).

Provides:
  * :class:`EventSink` — scoped writer bound to a :class:`edd.store.Store`
  * Active-sink context helpers (:func:`get_active_sink`, :func:`set_active_sink`,
    :func:`use_sink`) so existing callers such as :mod:`edd.agent` can emit
    events automatically when a sink is configured.
  * Callback adapters for P2a hooks:
      - :func:`make_agent_event_cb`   (``agent_runner.on_event``)
      - :func:`make_heartbeat_cb`     (``agent_runner.on_heartbeat``)
      - :func:`make_build_progress_cb` (``flow/run.py`` ninja ``on_progress``)
  * Structured event helpers:
      - :func:`emit_event`
      - :func:`emit_test_result`
      - :func:`emit_bench_case`
      - :func:`emit_unit_start`
      - :func:`emit_unit_finish`
      - :func:`emit_stop_requested`
  * :func:`rotate_log` — per-run log rotation preserving previous runs' logs
    instead of truncating them.
"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from alcorpora.verify import log
from . import store

# Bound payload sizes written into SQLite events so noisy tool outputs never
# bloat state.db.
MAX_TEXT_CHARS = 2000
MAX_INPUT_CHARS = 1000

_ACTIVE_LOCAL = threading.local()


def _truncate_str(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"... [+{len(text) - limit} chars]"


def _json_safe(value: Any, max_chars: int = MAX_INPUT_CHARS) -> Any:
    """Coerce *value* to a bounded, JSON-serializable object."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _truncate_str(value, max_chars)
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return _truncate_str(str(value), max_chars)
    if len(encoded) <= max_chars:
        try:
            return json.loads(encoded)
        except json.JSONDecodeError:
            return _truncate_str(encoded, max_chars)
    return _truncate_str(encoded, max_chars)


@dataclass(frozen=True)
class EventSink:
    """Scoped event emitter backed by ``Store.events``."""

    store: store.Store
    run_id: str = ''
    workflow_id: str = ''
    unit_key: str = ''
    span: str = ''

    def child(
        self,
        *,
        run_id: str | None = None,
        workflow_id: str | None = None,
        unit_key: str | None = None,
        span: str | None = None,
    ) -> 'EventSink':
        """Return a derived sink overriding the specified scope fields."""
        return EventSink(
            store=self.store,
            run_id=self.run_id if run_id is None else run_id,
            workflow_id=self.workflow_id if workflow_id is None else workflow_id,
            unit_key=self.unit_key if unit_key is None else unit_key,
            span=self.span if span is None else span,
        )

    def emit(
        self,
        kind: str,
        data: dict[str, Any] | None = None,
        *,
        run_id: str | None = None,
        workflow_id: str | None = None,
        unit_key: str | None = None,
        span: str | None = None,
        ts: str | None = None,
    ) -> int:
        """Persist one event row into ``Store.events`` and return its id."""
        return self.store.events.emit(
            kind,
            data,
            run_id=self.run_id if run_id is None else run_id,
            workflow_id=self.workflow_id if workflow_id is None else workflow_id,
            unit_key=self.unit_key if unit_key is None else unit_key,
            span=self.span if span is None else span,
            ts=ts,
        )


def get_active_sink() -> EventSink | None:
    """Return the thread-local active :class:`EventSink`, or ``None``."""
    return getattr(_ACTIVE_LOCAL, 'sink', None)


def set_active_sink(sink: EventSink | None) -> EventSink | None:
    """Set the thread-local active :class:`EventSink`, returning the previous one."""
    prev = get_active_sink()
    _ACTIVE_LOCAL.sink = sink
    return prev


@contextmanager
def use_sink(sink: EventSink | None) -> Iterator[EventSink | None]:
    """Temporarily activate *sink* for the current thread."""
    prev = set_active_sink(sink)
    try:
        yield sink
    finally:
        set_active_sink(prev)


def emit_event(
    target: EventSink | store.Store,
    kind: str,
    data: dict[str, Any] | None = None,
    *,
    run_id: str | None = None,
    workflow_id: str | None = None,
    unit_key: str | None = None,
    span: str | None = None,
    ts: str | None = None,
) -> int:
    """Emit an event to either an :class:`EventSink` or a raw :class:`Store`."""
    if isinstance(target, EventSink):
        return target.emit(
            kind,
            data,
            run_id=run_id,
            workflow_id=workflow_id,
            unit_key=unit_key,
            span=span,
            ts=ts,
        )
    return target.events.emit(
        kind,
        data,
        run_id=run_id or '',
        workflow_id=workflow_id or '',
        unit_key=unit_key or '',
        span=span or '',
        ts=ts,
    )


# ── P2a callback adapters ─────────────────────────────────────
_AGENT_KIND_MAP: dict[str, str] = {
    'tool_call': 'agent.tool_call',
    'tool_result': 'agent.tool_result',
    'text': 'agent.text',
    'usage': 'agent.usage',
    'final': 'agent.final',
    'raw': 'agent.raw',
}


def make_agent_event_cb(
    sink: EventSink,
    *,
    span: str = 'agent',
    include_raw: bool = False,
    agent_meta: dict[str, Any] | None = None,
) -> Callable[[Any], None]:
    """Create an ``agent_runner.on_event`` callback that persists to *sink*.

    Maps :class:`stream_parsers.StreamEvent` kinds to ``agent.tool_call``,
    ``agent.tool_result``, ``agent.text``, ``agent.usage``, and ``agent.final``
    (and ``agent.raw`` when *include_raw* is True).
    """
    scoped = sink.child(span=span) if span else sink
    meta_fields = {
        k: str(agent_meta.get(k) or '')
        for k in ('profile', 'client', 'model', 'effort')
        if agent_meta and str(agent_meta.get(k) or '')
    }

    def _on_event(ev: Any) -> None:
        raw_kind = getattr(ev, 'kind', '')
        if raw_kind == 'raw' and not include_raw:
            return
        event_kind = _AGENT_KIND_MAP.get(raw_kind)
        if event_kind is None:
            return

        payload: dict[str, Any] = {
            'backend': str(getattr(ev, 'backend', '') or ''),
        }
        if meta_fields and raw_kind in ('tool_call', 'usage', 'final'):
            payload.update(meta_fields)
        if raw_kind == 'tool_call':
            payload['tool_name'] = str(getattr(ev, 'tool_name', '') or '')
            payload['tool_call_id'] = str(getattr(ev, 'tool_call_id', '') or '')
            tool_input = getattr(ev, 'tool_input', None)
            if tool_input is not None:
                payload['tool_input'] = _json_safe(tool_input, MAX_INPUT_CHARS)
        elif raw_kind == 'tool_result':
            payload['tool_name'] = str(getattr(ev, 'tool_name', '') or '')
            payload['tool_call_id'] = str(getattr(ev, 'tool_call_id', '') or '')
            payload['tool_output'] = _truncate_str(
                str(getattr(ev, 'tool_output', '') or ''), MAX_TEXT_CHARS,
            )
            payload['is_error'] = bool(getattr(ev, 'is_error', False))
        elif raw_kind == 'text':
            payload['text'] = _truncate_str(
                str(getattr(ev, 'text', '') or ''), MAX_TEXT_CHARS,
            )
        elif raw_kind == 'usage':
            payload['usage'] = _json_safe(getattr(ev, 'usage', {}) or {}, MAX_TEXT_CHARS)
        elif raw_kind == 'final':
            payload['status'] = str(getattr(ev, 'status', '') or '')
            payload['is_error'] = bool(getattr(ev, 'is_error', False))
            payload['error'] = _truncate_str(
                str(getattr(ev, 'error', '') or ''), MAX_TEXT_CHARS,
            )
            payload['text'] = _truncate_str(
                str(getattr(ev, 'text', '') or ''), MAX_TEXT_CHARS,
            )
        elif raw_kind == 'raw':
            payload['text'] = _truncate_str(
                str(getattr(ev, 'text', '') or getattr(ev, 'raw_line', '') or ''),
                MAX_TEXT_CHARS,
            )
            payload['is_error'] = bool(getattr(ev, 'is_error', False))

        scoped.emit(event_kind, payload)

    return _on_event


def make_heartbeat_cb(
    sink: EventSink,
    *,
    span: str = 'agent',
) -> Callable[[Any], None]:
    """Create an ``agent_runner.on_heartbeat`` callback emitting ``unit.heartbeat``."""
    scoped = sink.child(span=span) if span else sink

    def _on_heartbeat(hb: Any) -> None:
        scoped.emit('unit.heartbeat', {
            'elapsed_s': round(float(getattr(hb, 'elapsed_s', 0.0)), 3),
            'last_tool_call': getattr(hb, 'last_tool_call', None),
            'output_lines': int(getattr(hb, 'output_lines', 0)),
            'output_bytes': int(getattr(hb, 'output_bytes', 0)),
            'idle_s': round(float(getattr(hb, 'idle_s', 0.0)), 3),
            'in_flight_tool': getattr(hb, 'in_flight_tool', None),
            'tool_calls': int(getattr(hb, 'tool_calls', 0)),
            'state': str(getattr(hb, 'state', 'waiting_model') or 'waiting_model'),
        })

    return _on_heartbeat


def make_build_progress_cb(
    sink: EventSink,
    *,
    span: str = 'build',
    label: str = '',
) -> Callable[[int, int, str], None]:
    """Create a ``flow/run.py`` ninja ``on_progress`` callback emitting ``build.progress``."""
    scoped = sink.child(span=span) if span else sink

    def _on_progress(current: int, total: int, line: str) -> None:
        scoped.emit('build.progress', {
            'current': int(current),
            'total': int(total),
            'line': _truncate_str(str(line), MAX_INPUT_CHARS),
            'label': label,
        })

    return _on_progress


# ── Domain lifecycle & progress event helpers ─────────────────
def emit_test_result(
    sink: EventSink,
    result: Any,
    *,
    span: str = 'test',
) -> int:
    """Emit a ``test.result`` event from a :class:`edd.runner.RunResult` or dict."""
    if isinstance(result, dict):
        status = result.get('status', '')
        data: dict[str, Any] = {
            'test': str(result.get('test', '')),
            'fc': str(result.get('fc', '')),
            'int8': bool(result.get('int8', False)),
            'config': str(result.get('config', '')),
            'status': getattr(status, 'value', str(status)),
            'elapsed_s': round(float(result.get('elapsed', result.get('elapsed_s', 0.0))), 3),
            'detail': _truncate_str(str(result.get('detail', '')), MAX_INPUT_CHARS),
        }
    else:
        status = getattr(result, 'status', '')
        data = {
            'test': str(getattr(result, 'test', '')),
            'fc': str(getattr(result, 'fc', '')),
            'int8': bool(getattr(result, 'int8', False)),
            'config': str(getattr(result, 'config', '')),
            'status': getattr(status, 'value', str(status)),
            'elapsed_s': round(float(getattr(result, 'elapsed', 0.0)), 3),
            'detail': _truncate_str(str(getattr(result, 'detail', '')), MAX_INPUT_CHARS),
        }
    return sink.emit('test.result', data, span=span)


def emit_bench_case(
    sink: EventSink,
    case_id: str,
    status: str,
    *,
    elapsed_s: float = 0.0,
    detail: str = '',
    corpus: str = '',
    stem: str = '',
    span: str = 'bench',
    extra: dict[str, Any] | None = None,
) -> int:
    """Emit a ``bench.case`` event for one completed benchmark case."""
    data: dict[str, Any] = {
        'case_id': str(case_id),
        'status': getattr(status, 'value', str(status)),
        'elapsed_s': round(float(elapsed_s), 3),
        'detail': _truncate_str(str(detail), MAX_INPUT_CHARS),
        'corpus': str(corpus),
        'stem': str(stem),
    }
    if extra:
        data.update(extra)
    return sink.emit('bench.case', data, span=span)


def emit_unit_start(
    sink: EventSink,
    unit_key: str,
    *,
    kind: str = '',
    attempt: int = 1,
    span: str = 'unit',
    extra: dict[str, Any] | None = None,
) -> int:
    """Emit a ``unit.start`` lifecycle event."""
    data: dict[str, Any] = {
        'unit_key': str(unit_key),
        'kind': str(kind),
        'attempt': int(attempt),
    }
    if extra:
        data.update(extra)
    return sink.emit('unit.start', data, unit_key=str(unit_key), span=span)


def emit_unit_finish(
    sink: EventSink,
    unit_key: str,
    *,
    status: str = 'completed',
    git_commit: str = '',
    result: dict[str, Any] | None = None,
    span: str = 'unit',
    extra: dict[str, Any] | None = None,
) -> int:
    """Emit a ``unit.finish`` lifecycle event."""
    data: dict[str, Any] = {
        'unit_key': str(unit_key),
        'status': str(status),
        'git_commit': str(git_commit),
    }
    if result is not None:
        data['result'] = _json_safe(result, MAX_TEXT_CHARS)
    if extra:
        data.update(extra)
    return sink.emit('unit.finish', data, unit_key=str(unit_key), span=span)


def emit_stop_requested(
    sink: EventSink,
    *,
    reason: str = '',
    target: str = '',
    span: str = 'control',
    extra: dict[str, Any] | None = None,
) -> int:
    """Emit a ``stop.requested`` control event."""
    data: dict[str, Any] = {
        'reason': str(reason),
        'target': str(target),
    }
    if extra:
        data.update(extra)
    return sink.emit('stop.requested', data, span=span)


# ── Per-run log rotation ──────────────────────────────────────
def rotate_log(log_path: Path | str, *, ts: str | None = None) -> Path | None:
    """Archive an existing non-empty log file before a new run opens it.

    Renames ``<dir>/<stem><suffix>`` to ``<dir>/<stem>.<ts><suffix>`` (with
    ``.<n>`` disambiguation if that timestamped file already exists).
    Returns the archived :class:`Path` when rotated, or ``None`` if *log_path*
    does not exist or is empty.
    """
    path = Path(log_path)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return None
    except OSError:
        return None

    stamp = ts or log.file_ts()
    suffix = path.suffix
    stem = path.stem
    candidate = path.with_name(f"{stem}.{stamp}{suffix}")
    counter = 1
    while candidate.exists():
        candidate = path.with_name(f"{stem}.{stamp}.{counter}{suffix}")
        counter += 1
    path.rename(candidate)
    return candidate
