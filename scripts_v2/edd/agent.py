"""Agent invocation wrapper.

All agent calls go through here so prompt/label/profile/continue-session
handling is uniform.  ``run()`` returns the agent's exit code — callers
must check it (unlike v1, where tdd_loop ignored it).
"""


from typing import Optional
from pathlib import Path

from agent_runner import load_agent_config, run_agent  # noqa: F401

from . import log



def run(prompt: str, label: str, root, agent: Optional[str] = None,
        continue_session: bool = False, log_path: Optional[Path] = None) -> int:
    """Run the configured agent with *prompt*. Returns the exit code.

    Screen shows only a start marker and a result marker; the agent's full
    output goes to *log_path* when given (otherwise it streams to screen).
    """
    log.agent(f"{label} ...")
    rc = run_agent(prompt, agent=agent, cwd=root,
                   continue_session=continue_session, log_path=log_path)
    if log_path:
        log.agent(f"{label} → rc={rc}（完整输出已存 {log_path}）")
    else:
        log.agent(f"{label} → rc={rc}")
    return rc


def agent_name(agent: Optional[str] = None) -> str:
    return load_agent_config(agent)["name"]
