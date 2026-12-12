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
from .config import PROJECT_ROOT, root_config_path
from alcorpora.verify.log import Action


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
        heartbeat_interval: float = 15.0) -> int:
    """Run the configured agent with *prompt*. Returns the exit code.

    Screen shows a start marker (including *log_path* when given) and a
    result marker; the agent's full output goes to *log_path* when given
    (otherwise it streams to screen).

    *timeout* (seconds) bounds the run; default from
    ``config.json edd.agent_timeout_min`` (0 = unbounded).

    A preflight or invocation failure propagates as
    :class:`agent_runner.AgentCallFailed` — callers must catch it and
    stop the whole flow (not retry), never fold it into an ordinary rc.
    """
    if log_path:
        log.action(f"{label} ... (log: {log_path})", action=Action.AGENT)
    else:
        log.action(f"{label} ...", action=Action.AGENT)
    if timeout is None:
        tm = _agent_timeout_min()
        timeout = tm * 60 if tm > 0 else None
    extra: dict = {}
    if on_event is not None:
        extra['on_event'] = on_event
    if on_heartbeat is not None:
        extra['on_heartbeat'] = on_heartbeat
        extra['heartbeat_interval'] = heartbeat_interval
    try:
        rc = run_agent(prompt, agent=agent, cwd=root,
                       continue_session=continue_session, log_path=log_path,
                       timeout=timeout, **extra)
    except AgentCallFailed:
        if log_path and log_path.is_file():
            log.action(f'{label}: agent output in {log_path}', action=Action.FAIL)
        raise
    if log_path:
        log.action(f"{label} → rc={rc}（完整输出已存 {log_path}）",
                   action=Action.AGENT)
    else:
        log.action(f"{label} → rc={rc}", action=Action.AGENT)
    return rc


def agent_name(agent: Optional[str] = None) -> str:
    return load_agent_config(agent)["name"]
