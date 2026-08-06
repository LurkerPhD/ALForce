"""Agent invocation wrapper.

All agent calls go through here so prompt/label/profile/continue-session
handling is uniform.  ``run()`` returns the agent's exit code — callers
must check it (unlike v1, where tdd_loop ignored it).
"""


from typing import Optional

from agent_runner import load_agent_config, run_agent  # noqa: F401

from . import log



def run(prompt: str, label: str, root, agent: Optional[str] = None,
        continue_session: bool = False) -> int:
    """Run the configured agent with *prompt*. Returns the exit code."""
    log.agent(f"{label} ...")
    return run_agent(prompt, agent=agent, cwd=root,
                     continue_session=continue_session)


def agent_name(agent: Optional[str] = None) -> str:
    return load_agent_config(agent)["name"]
