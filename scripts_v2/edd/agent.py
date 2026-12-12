"""Agent invocation wrapper.

All agent calls go through here so prompt/label/profile/continue-session
handling is uniform.  ``run()`` returns the agent's exit code — callers
must check it (unlike v1, where tdd_loop ignored it).
"""


import json
from pathlib import Path
from typing import Callable, Optional

from agent_runner import (  # noqa: F401
    AgentCallFailed,
    HeartbeatInfo,
    StreamEvent,
    load_agent_config,
    run_agent,
)

from alcorpora.verify import log
from . import events
from .config import PROJECT_ROOT, root_config_path
from alcorpora.verify.log import Action


def _compose_cb(primary, secondary):
    if primary is None:
        return secondary
    if secondary is None:
        return primary

    def _both(arg):
        primary(arg)
        secondary(arg)

    return _both


def _agent_timeout_min() -> int:
    """Default agent timeout (minutes) from config.json edd.agent_timeout_min.

    0 / missing → no timeout (unbounded, old behavior).  Defaults to 120.
    """
    try:
        cfg = json.loads(root_config_path(PROJECT_ROOT).read_text('utf-8'))
        v = (cfg.get('edd') or {}).get('agent_timeout_min', 120)
        return int(v) if v else 0
    except (OSError, json.JSONDecodeError, ValueError):
        return 120


def run(prompt: str, label: str, root, agent: Optional[str] = None,
        continue_session: bool = False, log_path: Optional[Path] = None,
        timeout: Optional[float] = None,
        on_event: Optional[Callable[[StreamEvent], None]] = None,
        on_heartbeat: Optional[Callable[[HeartbeatInfo], None]] = None,
        heartbeat_interval: float = 15.0,
        event_sink: Optional[events.EventSink] = None) -> int:
    """Run the configured agent with *prompt*. Returns the exit code.

    Screen shows a start marker (including *log_path* when given) and a
    result marker; the agent's full output goes to *log_path* when given
    (otherwise it streams to screen).

    *timeout* (seconds) bounds the run; default from
    ``config.json edd.agent_timeout_min`` (0 = unbounded).

    When *event_sink* (or an active thread-local sink via
    :func:`edd.events.use_sink`) is present, normalized agent events and
    heartbeats are automatically persisted to ``Store.events``.

    A preflight or invocation failure propagates as
    :class:`agent_runner.AgentCallFailed` — callers must catch it and
    stop the whole flow (not retry), never fold it into an ordinary rc.
    """
    if log_path:
        events.rotate_log(Path(log_path))
        log.action(f"{label} ... (log: {log_path})", action=Action.AGENT)
    else:
        log.action(f"{label} ...", action=Action.AGENT)
    if timeout is None:
        tm = _agent_timeout_min()
        timeout = tm * 60 if tm > 0 else None
    sink = event_sink if event_sink is not None else events.get_active_sink()
    eff_on_event = (
        _compose_cb(on_event, events.make_agent_event_cb(sink))
        if sink is not None else on_event
    )
    eff_on_heartbeat = (
        _compose_cb(on_heartbeat, events.make_heartbeat_cb(sink))
        if sink is not None else on_heartbeat
    )
    otel_cm = None
    try:
        from orch import telemetry as _telemetry
        if _telemetry.is_tracing_enabled():
            unit_key = getattr(sink, 'unit_key', '') if sink is not None else ''
            otel_cm = _telemetry.OtelAgentTracer(
                label=label,
                agent=agent or '',
                unit_key=unit_key,
            )
    except Exception:
        otel_cm = None

    def _invoke(extra_kwargs: dict) -> int:
        try:
            return run_agent(prompt, agent=agent, cwd=root,
                             continue_session=continue_session, log_path=log_path,
                             timeout=timeout, **extra_kwargs)
        except AgentCallFailed:
            if log_path and log_path.is_file():
                log.action(f'{label}: agent output in {log_path}', action=Action.FAIL)
            raise

    if otel_cm is not None:
        with otel_cm as otel_tracer:
            eff_on_event = _compose_cb(eff_on_event, otel_tracer.on_event)
            extra: dict = {}
            if eff_on_event is not None:
                extra['on_event'] = eff_on_event
            if eff_on_heartbeat is not None:
                extra['on_heartbeat'] = eff_on_heartbeat
                extra['heartbeat_interval'] = heartbeat_interval
            rc = _invoke(extra)
    else:
        extra = {}
        if eff_on_event is not None:
            extra['on_event'] = eff_on_event
        if eff_on_heartbeat is not None:
            extra['on_heartbeat'] = eff_on_heartbeat
            extra['heartbeat_interval'] = heartbeat_interval
        rc = _invoke(extra)
    if log_path:
        log.action(f"{label} → rc={rc}（完整输出已存 {log_path}）",
                   action=Action.AGENT)
    else:
        log.action(f"{label} → rc={rc}", action=Action.AGENT)
    return rc


def agent_name(agent: Optional[str] = None) -> str:
    return load_agent_config(agent)["name"]
