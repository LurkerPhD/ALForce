"""Agent invocation wrapper.

All agent calls go through here so prompt/label/profile/continue-session
handling is uniform.  ``run()`` returns the agent's exit code — callers
must check it (unlike v1, where tdd_loop ignored it).
"""


import inspect
from pathlib import Path
from typing import Callable, Optional, Union

from agent_runner import (  # noqa: F401
    AgentCallFailed,
    HeartbeatInfo,
    StreamEvent,
    describe_agent_profile,
    load_agent_config,
    run_agent,
)

from alcorpora.verify import log
from . import events
from .config import PROJECT_ROOT, load_root_config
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
        cfg = load_root_config(PROJECT_ROOT, missing_ok=True)
        v = (cfg.get('edd') or {}).get('agent_timeout_min', 120)
        return int(v) if v else 0
    except (OSError, RuntimeError, ValueError):
        return 120


def _agent_stall_timeouts() -> tuple[Optional[float], Optional[float]]:
    """Return (waiting_model_s, running_tool_s) stall limits from config.json."""
    default_wait = 300.0
    default_tool = 900.0
    try:
        cfg = load_root_config(PROJECT_ROOT, missing_ok=True)
        edd_cfg = cfg.get('edd') or {}
        raw_wait = edd_cfg.get('agent_stall_timeout_s', default_wait)
        raw_tool = edd_cfg.get('agent_tool_stall_timeout_s', default_tool)
        wait_v = float(raw_wait)
        tool_v = float(raw_tool)
        return (wait_v if wait_v > 0 else None), (tool_v if tool_v > 0 else None)
    except (OSError, RuntimeError, TypeError, ValueError):
        return default_wait, default_tool


def run(prompt: str, label: str, root, agent: Optional[str] = None,
        role: Optional[str] = None,
        continue_session: bool = False, log_path: Optional[Path] = None,
        timeout: Optional[float] = None,
        on_event: Optional[Callable[[StreamEvent], None]] = None,
        on_heartbeat: Optional[Callable[[HeartbeatInfo], None]] = None,
        heartbeat_interval: float = 15.0,
        stall_timeout: Optional[float] = None,
        tool_stall_timeout: Optional[float] = None,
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
    cfg_stall, cfg_tool_stall = _agent_stall_timeouts()
    eff_stall_timeout = stall_timeout if stall_timeout is not None else cfg_stall
    eff_tool_stall_timeout = (
        tool_stall_timeout if tool_stall_timeout is not None else cfg_tool_stall
    )
    sink = event_sink if event_sink is not None else events.get_active_sink()
    agent_meta: dict[str, str] = {}
    try:
        prof = load_agent_config(agent, repo_root=root, role=role)
        agent_meta = describe_agent_profile(prof)
        if role:
            agent_meta['role'] = str(role)
    except Exception:
        agent_meta = {}
    if sink is not None and agent_meta:
        try:
            sink.emit('agent.meta', dict(agent_meta))
        except Exception:
            pass
    eff_on_event = (
        _compose_cb(on_event, events.make_agent_event_cb(sink, agent_meta=agent_meta or None))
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
            eff_agent_name = agent or ''
            if not eff_agent_name:
                try:
                    eff_agent_name = agent_name(role=role, repo_root=root)
                except Exception:
                    eff_agent_name = ''
            otel_cm = _telemetry.OtelAgentTracer(
                label=label,
                agent=eff_agent_name,
                unit_key=unit_key,
            )
    except Exception:
        otel_cm = None

    def _invoke(extra_kwargs: dict) -> int:
        try:
            call_kwargs = dict(extra_kwargs)
            if role is not None and 'role' in inspect.signature(run_agent).parameters:
                call_kwargs['role'] = role
            return run_agent(prompt, agent=agent, cwd=root,
                             continue_session=continue_session, log_path=log_path,
                             timeout=timeout, **call_kwargs)
        except AgentCallFailed:
            if log_path and log_path.is_file():
                log.action(f'{label}: agent output in {log_path}', action=Action.FAIL)
            raise

    def _build_extra(event_cb) -> dict:
        extra: dict = {}
        if event_cb is not None:
            extra['on_event'] = event_cb
        if eff_on_heartbeat is not None:
            extra['on_heartbeat'] = eff_on_heartbeat
            extra['heartbeat_interval'] = heartbeat_interval
        if eff_stall_timeout is not None:
            extra['stall_timeout'] = eff_stall_timeout
        if eff_tool_stall_timeout is not None:
            extra['tool_stall_timeout'] = eff_tool_stall_timeout
        return extra

    if otel_cm is not None:
        with otel_cm as otel_tracer:
            eff_on_event = _compose_cb(eff_on_event, otel_tracer.on_event)
            rc = _invoke(_build_extra(eff_on_event))
    else:
        rc = _invoke(_build_extra(eff_on_event))
    if log_path:
        log.action(f"{label} → rc={rc}（完整输出已存 {log_path}）",
                   action=Action.AGENT)
    else:
        log.action(f"{label} → rc={rc}", action=Action.AGENT)
    return rc


def agent_name(agent: Optional[str] = None, *, role: Optional[str] = None,
               repo_root: Optional[Union[str, Path]] = None) -> str:
    return load_agent_config(agent, repo_root=repo_root, role=role)["name"]
