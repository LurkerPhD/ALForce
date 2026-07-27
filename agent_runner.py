#!/usr/bin/env python3
"""
通用 Agent 接口 — 支持 copilot、codex 和 claude 三种后端。

提供统一的非交互式调用方式，实时输出流。tdd_loop.py 等脚本通过此模块
调用后端 AI agent，不再直接拼命令。

用法:
  from agent_runner import run_agent
  rc = run_agent("your prompt", agent="copilot")
  rc = run_agent("your prompt", agent="codex")
  rc = run_agent("your prompt", agent="claude")
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

# ── Per-agent environment loaded from .vscode/agent.json ──────────
_AGENT_CONFIG_PATH = Path(__file__).resolve().parent / '.vscode' / 'agent.json'


def _load_agent_env(agent: str) -> Optional[dict]:
    """Load environment overrides for `agent` from .vscode/agent.json.

    Keys in the config: copilot_env, codex_env, claude_env.
    Returns None if the config file is missing or the agent key is absent.
    """
    if not _AGENT_CONFIG_PATH.is_file():
        return None
    try:
        cfg = json.loads(_AGENT_CONFIG_PATH.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        return None
    key = f'{agent}_env'
    env = cfg.get(key)
    return dict(env) if env else None


def _stream_process(process: subprocess.Popen) -> int:
    """逐行读取子进程输出并实时打印，返回退出码。"""
    assert process.stdout is not None
    for line in process.stdout:
        print(line, end='')
        sys.stdout.flush()
    return process.wait()


def _run_copilot(prompt: str, env: Optional[dict] = None,
                 cwd: Optional[str] = None,
                 continue_session: bool = True) -> int:
    """调用 copilot -p 非交互模式。"""
    cmd = ["copilot", "-p", prompt, "--allow-all-tools"]
    if continue_session:
        cmd.append("--continue")
    print(f"Running copilot with cmd: {' '.join(cmd)}")
    proc_env = None
    if env:
        base = dict(__import__('os').environ)
        base.update(env)
        proc_env = base
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        universal_newlines=True,
        env=proc_env,
        cwd=cwd,
    )
    return _stream_process(proc)


def _run_claude(prompt: str, env: Optional[dict] = None,
                cwd: Optional[str] = None,
                continue_session: bool = True) -> int:
    """调用 claude -p 非交互模式（直接输出到终端）。"""
    cmd = ["claude", "-p", prompt, "--permission-mode", "auto"]
    if continue_session:
        cmd.append("--continue")
    print(f"Running claude with cmd: {' '.join(cmd)}")
    proc_env = None
    if env:
        base = dict(__import__('os').environ)
        base.update(env)
        proc_env = base
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        universal_newlines=True,
        env=proc_env,
        cwd=cwd,
    )
    return _stream_process(proc)


def _run_opencode(prompt: str, env: Optional[dict] = None,
                  cwd: Optional[str] = None,
                  continue_session: bool = True) -> int:
    """调用 opencode run 非交互模式。"""
    opencode_path = os.path.expanduser("~/.opencode/bin/opencode")
    if not os.path.isfile(opencode_path):
        opencode_path = "opencode"
    cmd = [opencode_path, "run", prompt, "--format", "default", "--auto"]
    if continue_session:
        cmd.append("--continue")
    print(f"Running opencode with cmd: {' '.join(cmd)}")
    proc_env = None
    if env:
        base = dict(__import__('os').environ)
        base.update(env)
        proc_env = base
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        universal_newlines=True,
        env=proc_env,
        cwd=cwd,
    )
    return _stream_process(proc)


def _run_codex(prompt: str, env: Optional[dict] = None,
               cwd: Optional[str] = None,
               continue_session: bool = True,
               sandbox: str = "workspace-write") -> int:
    """调用 codex exec 非交互模式。

    Args:
        prompt: 提示文本
        env: 额外环境变量（与当前环境合并）
        cwd: 工作目录
        continue_session: 是否接续最近一次 session（默认 True）。
                          True  → codex exec resume --last <prompt>
                          False → codex exec <prompt>
        sandbox: sandbox 策略，默认 workspace-write。
                 自动化场景可选 "read-only" 或 "danger-full-access"。
    """
    if continue_session:
        cmd = ["codex", "exec", "resume", "--last", prompt]
    else:
        cmd = ["codex", "exec", prompt, "--sandbox", sandbox]
    print(f"Running codex with cmd: {' '.join(cmd)}")
    proc_env = None
    if env:
        base = dict(__import__('os').environ)
        base.update(env)
        proc_env = base
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        universal_newlines=True,
        env=proc_env,
        cwd=cwd,
    )
    return _stream_process(proc)


def run_agent(prompt: str, *, agent: str = "codex",
              env: Optional[dict] = None,
              cwd: Optional[str] = None,
              **kwargs) -> int:
    """运行 agent 执行指定提示。

    自动从 .vscode/agent.json 加载对应 agent 的环境变量，
    与调用者传入的 env 合并（调用者 env 优先级更高）。

    Args:
        prompt: 发送给 agent 的提示文本。
        agent: 后端名称 — "copilot"、"codex" 或 "claude"。
        env: 额外环境变量（与当前进程环境 + agent 默认环境合并）。
        cwd: 工作目录（None = 当前目录）。
        **kwargs: 传递给后端特定函数的额外参数
                  （如 codex 的 sandbox 参数）。

    Returns:
        子进程退出码。

    Raises:
        ValueError: 未知的 agent 名称。
    """
    # Merge: agent default env < caller override env
    merged_env = _load_agent_env(agent)
    # if merged_env is None:
    #     print(f"[agent_runner] ERROR: {_AGENT_CONFIG_PATH} missing or has no '{agent}_env' key. "
    #           f"Please configure it before running agent '{agent}'.", file=sys.stderr)
    #     sys.exit(1)
    if env:
        merged_env.update(env)

    if agent == "copilot":
        return _run_copilot(prompt, env=merged_env if merged_env else None, cwd=cwd, **kwargs)
    elif agent == "codex":
        return _run_codex(prompt, env=merged_env if merged_env else None, cwd=cwd, **kwargs)
    elif agent == "claude":
        return _run_claude(prompt, env=merged_env if merged_env else None, cwd=cwd, **kwargs)
    elif agent == "opencode":
        return _run_opencode(prompt, env=merged_env if merged_env else None, cwd=cwd, **kwargs)
    else:
        raise ValueError(
            f"Unknown agent: {agent!r}. Expected 'copilot', 'codex', 'claude', or 'opencode'."
        )


if __name__ == "__main__":
    # 命令行直接调用: python3 agent_runner.py <prompt> [--agent copilot|codex|claude]
    import argparse
    ap = argparse.ArgumentParser(description="通用 Agent 接口")
    ap.add_argument("prompt", help="发送给 agent 的提示文本")
    ap.add_argument("--agent", default="codex",
                    choices=("copilot", "codex", "claude", "opencode"),
                    help="后端 agent (默认: copilot)")
    ap.add_argument("--sandbox", default="workspace-write",
                    help="codex sandbox 策略 (默认: workspace-write)")
    args = ap.parse_args()
    sys.exit(run_agent(args.prompt, agent=args.agent,
                       sandbox=args.sandbox))
