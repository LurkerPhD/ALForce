#!/usr/bin/env python3
"""
通用 Agent 接口 — 支持任意后端，命令完全由 config.json 控制。

agent 配置是 config.json 下的一个数组（`agent` 键），每个条目是一个
profile，包含 name 和 args。args 完整描述要执行的命令：第一个元素是
可执行文件，`{prompt}` 占位符会被替换为实际提示文本，`{continue}` 会被
替换为 `--continue`（接续会话时）或被丢弃。

config.json 结构:
  {
    "prompt": { "tdd": [...], "error_to_test": [...] },
    "agent": [
      {"name": "opencode1", "args": ["opencode", "run", "{prompt}", "--model", "...", "--auto", "{continue}"]},
      {"name": "codex",     "args": ["codex", "exec", "{prompt}", "--sandbox", "workspace-write"]}
    ]
  }

用法:
  from agent_runner import run_agent
  rc = run_agent("your prompt")                              # 用第一个 profile
  rc = run_agent("your prompt", agent="opencode1")           # 按名字选 profile
  rc = run_agent("your prompt", args=["...", "{prompt}"])    # 显式覆盖命令
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Union

# ── Per-agent environment loaded from .vscode/agent.json ──────────
_AGENT_CONFIG_PATH = Path(__file__).resolve().parents[1] / '.vscode' / 'agent.json'
_CONFIG_PATH = Path(__file__).resolve().parents[2] / 'config.json'


def load_agent_config(name: Optional[str] = None,
                      config_path: Optional[str] = None) -> dict:
    """Load an agent profile from config.json's `agent` array.

    Args:
        name: profile name to select. None → first profile.
        config_path: config.json path (default: project root config.json).

    Returns:
        The matching profile dict {"name": str, "args": list}. Falls back to
        {"name": "default", "args": ["opencode", "run", "{prompt}"]} if the
        config is missing/invalid or the name is not found.
    """
    path = Path(config_path) if config_path else _CONFIG_PATH
    default = {"name": "default",
               "args": ["opencode", "run", "{prompt}"]}
    try:
        cfg = json.loads(path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return default
    agents = cfg.get('agent') or []
    if isinstance(agents, dict):  # tolerate old single-object form
        agents = [agents]
    if not agents:
        return default
    if name is not None:
        for profile in agents:
            if profile.get('name') == name:
                return profile
    return agents[0]


def list_agent_names(config_path: Optional[str] = None) -> list[str]:
    """Return the names of all agent profiles in config.json's ``agent`` array.

    Args:
        config_path: config.json path (default: project root config.json).

    Returns:
        Profile names, e.g. ['opencode', 'copilot', 'claude', 'codex']. Falls
        back to ``['opencode']`` when the config is missing/invalid or has no
        named profiles.
    """
    path = Path(config_path) if config_path else _CONFIG_PATH
    try:
        cfg = json.loads(path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return ['opencode']
    agents = cfg.get('agent') or []
    if isinstance(agents, dict):  # tolerate old single-object form
        agents = [agents]
    names = [a.get('name') for a in agents if isinstance(a, dict) and a.get('name')]
    return names or ['opencode']


def _load_agent_env(agent: str) -> Optional[dict]:
    """Load environment overrides for `agent` profile from .vscode/agent.json.

    Keys in the config: {profile_name}_env (e.g. opencode1_env).
    Returns None if the config file is missing or the key is absent.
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


def _stream_process(process: subprocess.Popen, out) -> int:
    """逐行读取子进程输出写入 *out*，返回退出码。"""
    assert process.stdout is not None
    for line in process.stdout:
        out.write(line)
        out.flush()
    return process.wait()


def _spawn(cmd: list, env: Optional[dict] = None,
           cwd: Optional[str] = None) -> subprocess.Popen:
    proc_env = None
    if env:
        base = dict(os.environ)
        base.update(env)
        proc_env = base
    return subprocess.Popen(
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


def _build_command(args: list, prompt: str, continue_session: bool) -> list:
    """Substitute {prompt}/{continue} placeholders in the profile args."""
    cmd = []
    for a in args:
        a = a.replace('{prompt}', prompt)
        if '{continue}' in a:
            a = a.replace('{continue}', '--continue' if continue_session else '')
            if not a.strip():
                continue  # drop the empty placeholder arg
        cmd.append(a)
    return cmd


def run_agent(prompt: str, *, agent: Optional[str] = None,
              args: Optional[list] = None,
              env: Optional[dict] = None,
              cwd: Optional[str] = None,
              continue_session: bool = False,
              log_path: Optional[Union[str, Path]] = None,
              **kwargs) -> int:
    """运行 agent 执行指定提示。

    profile 与运行参数默认从 config.json 的 `agent` 数组读取；显式传入
    agent / args 时覆盖 config.json 中的值。

    自动从 .vscode/agent.json 加载对应 profile 的环境变量，
    与调用者传入的 env 合并（调用者 env 优先级更高）。

    Args:
        prompt: 发送给 agent 的提示文本。
        agent: profile 名称（如 "opencode1"）。None = 第一个 profile。
        args: 完整命令列表（首元素为可执行文件，可含 {prompt} 占位符）。
              None = 从选中的 profile 读取。
        env: 额外环境变量（与当前进程环境 + profile 默认环境合并）。
        cwd: 工作目录（None = 当前目录）。
        continue_session: True 时 {continue} → `--continue`；False 时丢弃。
        log_path: 非 None 时 agent 的完整输出写入该文件（屏幕不显示），
              调用命令写入文件头；None = 保持旧行为，逐行实时打印到屏幕。
        **kwargs: 保留，供扩展（不参与命令构造）。

    Returns:
        子进程退出码。
    """
    profile = load_agent_config(agent)
    if args is None:
        args = profile['args']

    cmd = _build_command(args, prompt, continue_session)

    # Merge: agent default env < caller override env
    merged_env = _load_agent_env(profile['name'])
    if env:
        if merged_env is None:
            merged_env = {}
        merged_env.update(env)

    proc = _spawn(cmd, env=merged_env, cwd=cwd)
    if log_path:
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', encoding='utf-8', buffering=1) as lf:
            lf.write(f"# start: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                     f"# profile: {profile['name']}\n"
                     f"# cmd: {' '.join(cmd)}\n\n")
            lf.flush()
            rc = _stream_process(proc, lf)
            lf.write(f"\n# end: {time.strftime('%Y-%m-%d %H:%M:%S')} "
                     f"(rc={rc})\n")
            lf.flush()
            return rc
    print(f"Running {profile['name']} with cmd: {' '.join(cmd)}")
    return _stream_process(proc, sys.stdout)


if __name__ == "__main__":
    # 命令行直接调用: python3 agent_runner.py <prompt> [--agent opencode1]
    import argparse
    ap = argparse.ArgumentParser(description="通用 Agent 接口")
    ap.add_argument("prompt", help="发送给 agent 的提示文本")
    ap.add_argument("--agent", default=None,
                    help="agent profile 名称（默认: config.json 第一个 profile）")
    args = ap.parse_args()
    sys.exit(run_agent(args.prompt, agent=args.agent))
