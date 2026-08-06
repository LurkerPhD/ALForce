"""Agent invocation wrapper.

All agent calls go through here so prompt/label/profile/continue-session
handling is uniform.  ``run()`` returns the agent's exit code — callers
must check it (unlike v1, where tdd_loop ignored it).
"""
from __future__ import annotations

from typing import Optional

from agent_runner import load_agent_config, run_agent  # noqa: F401

from .log import C, ts


def run(prompt: str, label: str, root, agent: Optional[str] = None,
        continue_session: bool = True) -> int:
    """Run the configured agent with *prompt*. Returns the exit code."""
    print(f"    [{C['cyan']}agent{C['reset']}] {label} ...")
    return run_agent(prompt, agent=agent, cwd=root,
                     continue_session=continue_session)


def agent_name(agent: Optional[str] = None) -> str:
    return load_agent_config(agent)["name"]
