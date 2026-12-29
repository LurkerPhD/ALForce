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

import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Union

try:
    from .check_no_scratch_debris import cleanup_new_root_debris, snapshot_root_debris
except ImportError:
    from check_no_scratch_debris import (  # type: ignore[no-redef]
        cleanup_new_root_debris,
        snapshot_root_debris,
    )

try:
    from .stream_parsers import (
        StreamEvent,
        StreamParser,
        extract_final_text,
        get_parser,
    )
except ImportError:
    from stream_parsers import (  # type: ignore[no-redef]
        StreamEvent,
        StreamParser,
        extract_final_text,
        get_parser,
    )


class AgentCallFailed(RuntimeError):
    """A failed probe or task; a workflow must stop rather than retry it."""


STALL_EXIT_CODE = 125


@dataclass(frozen=True)
class HeartbeatInfo:
    """Periodic liveness snapshot emitted while an agent subprocess runs."""

    elapsed_s: float
    last_tool_call: Optional[str] = None
    output_lines: int = 0
    output_bytes: int = 0
    idle_s: float = 0.0
    in_flight_tool: Optional[str] = None
    tool_calls: int = 0
    state: str = 'waiting_model'


AGENT_ROLES = ("default", "error_to_test", "tdd", "repair_test_case", "codereview")
SUPPORTED_CLIENTS = ('claude', 'agy', 'codex')
_AGY_SUFFIX_EFFORTS = ('low', 'medium', 'high', 'xhigh')
_AGY_MODEL_EFFORT_RE = re.compile(r'^(.+?)-(xhigh|high|medium|low|none)$', re.IGNORECASE)
_PROFILE_DICT_FIELDS = ('orchestrator', 'settings', 'config')

_ROOT = Path(__file__).resolve().parents[2]


def _resolve_root_config(base: Path) -> Path:
    """Locate config with priority: config.json > configs/config.json > configs/default_config.json."""
    for rel in (
        Path('config.json'),
        Path('configs') / 'config.json',
        Path('configs') / 'default_config.json',
    ):
        cand = base / rel
        if cand.is_file():
            return cand
    return base / 'configs' / 'default_config.json'


_CONFIG_PATH = _resolve_root_config(_ROOT)


def _resolve_config_path(config_path: Optional[str] = None,
                         repo_root: Optional[Union[str, Path]] = None) -> Path:
    if config_path:
        return Path(config_path)
    if repo_root is not None:
        return _resolve_root_config(Path(repo_root))
    return _resolve_root_config(_ROOT)


def _merge_agent_profile(base: dict, override: dict) -> dict:
    """Merge a sparse agent profile *override* onto *base* by field."""
    if 'args' in override:
        return dict(override)
    merged = dict(base)
    for k, v in override.items():
        if k in _PROFILE_DICT_FIELDS and isinstance(v, dict) and isinstance(merged.get(k), dict):
            if not v:
                merged[k] = {}
            else:
                merged[k] = _deep_merge_config(merged[k], v)
        elif isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge_config(merged[k], v)
        else:
            merged[k] = v
    if 'client' in override and 'args' in merged:
        merged.pop('args', None)
    if (
        'model' in override
        and 'effort' not in override
        and str(merged.get('client') or '').strip() == 'agy'
    ):
        ov_model = str(override.get('model') or '').strip()
        if ov_model and (
            _AGY_MODEL_EFFORT_RE.match(ov_model)
            or 'orchestrator' in ov_model.lower()
        ):
            merged['effort'] = ''
    return merged


def _deep_merge_config(base: dict, override: dict) -> dict:
    """Deep-merge sparse *override* onto *base* (keeps ``util`` independent of ``edd``)."""
    merged = dict(base)
    for k, v in override.items():
        if k == 'agent' and isinstance(v, list) and isinstance(merged.get(k), list):
            if not v:
                merged[k] = []
                continue
            by_idx: dict[str, int] = {}
            out_agents = [dict(p) if isinstance(p, dict) else p for p in merged[k]]
            for idx, item in enumerate(out_agents):
                if isinstance(item, dict) and item.get('name'):
                    by_idx[str(item['name'])] = idx
            for ov_item in v:
                if isinstance(ov_item, dict) and ov_item.get('name'):
                    nm = str(ov_item['name'])
                    if nm in by_idx:
                        out_agents[by_idx[nm]] = _merge_agent_profile(out_agents[by_idx[nm]], ov_item)
                    else:
                        by_idx[nm] = len(out_agents)
                        out_agents.append(dict(ov_item))
                else:
                    out_agents.append(ov_item)
            merged[k] = out_agents
        elif isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge_config(merged[k], v)
        else:
            merged[k] = v
    return merged


deep_merge_config = _deep_merge_config


def _format_toml_value(value: Any) -> str:
    """Format a Python scalar/list as a TOML literal for ``codex --config``."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return '[' + ', '.join(_format_toml_value(x) for x in value) + ']'
    raise ValueError(f'unsupported codex config value type: {type(value).__name__}')


def resolve_profile_args(profile: dict) -> list[str]:
    """Compile a structured or raw-``args`` agent profile into a CLI argv list."""
    if 'args' in profile and profile['args'] is not None:
        raw_args = profile['args']
        if not isinstance(raw_args, list) or not raw_args:
            raise ValueError('args must be a non-empty list of non-empty strings')
        out: list[str] = []
        for tok in raw_args:
            if not isinstance(tok, str) or not tok:
                raise ValueError('args must be a non-empty list of non-empty strings')
            out.append(tok)
        return out

    client = str(profile.get('client') or '').strip()
    if client not in SUPPORTED_CLIENTS:
        raise ValueError(
            f'unsupported agent client {client!r} '
            f'(expected one of {SUPPORTED_CLIENTS} or explicit args)'
        )

    executable = str(profile.get('executable') or client).strip()
    if not executable:
        raise ValueError('executable must be a non-empty string')

    extra_raw = profile.get('extra_args')
    if extra_raw is None:
        extra_args: list[str] = []
    elif (
        isinstance(extra_raw, list)
        and all(isinstance(tok, str) and bool(tok) for tok in extra_raw)
    ):
        extra_args = list(extra_raw)
    else:
        raise ValueError('extra_args must be a list of non-empty strings')

    model = str(profile.get('model') or '').strip()
    effort = str(profile.get('effort') or '').strip()

    if client == 'claude':
        skip_perm = profile.get('dangerously_skip_permissions', True)
        if not isinstance(skip_perm, bool):
            raise ValueError('dangerously_skip_permissions must be a bool')
        cmd = [executable, '-p', '{prompt}']
        if skip_perm:
            cmd.append('--dangerously-skip-permissions')
        if model:
            cmd.extend(['--model', model])
        if effort:
            cmd.extend(['--effort', effort])
        perm_mode = str(profile.get('permission_mode') or '').strip()
        if perm_mode:
            cmd.extend(['--permission-mode', perm_mode])
        cmd.extend(['--output-format', 'stream-json', '--verbose'])
        cmd.extend(extra_args)
        return cmd

    if client == 'agy':
        skip_perm = profile.get('dangerously_skip_permissions', True)
        if not isinstance(skip_perm, bool):
            raise ValueError('dangerously_skip_permissions must be a bool')
        settings_raw = profile.get('settings')
        if settings_raw is None:
            settings: dict[str, Any] = {}
        elif isinstance(settings_raw, dict):
            settings = dict(settings_raw)
        else:
            raise ValueError('settings must be a JSON object')
        orch_raw = profile.get('orchestrator')
        if orch_raw is None:
            orch_clean: dict[str, str] = {}
        elif isinstance(orch_raw, dict):
            orch_clean = {
                str(k): str(v).strip()
                for k, v in orch_raw.items()
                if v is not None and str(v).strip()
            }
        else:
            raise ValueError('orchestrator must be a JSON object')
        if orch_clean:
            base_orch = (
                dict(settings['orchestrator'])
                if isinstance(settings.get('orchestrator'), dict)
                else {}
            )
            base_orch.update(orch_clean)
            settings['orchestrator'] = base_orch

        cmd = [executable]
        if skip_perm:
            cmd.append('--dangerously-skip-permissions')
        is_orch = bool(settings.get('orchestrator')) or ('orchestrator' in model.lower())
        if is_orch:
            cmd.extend(['--model', model or 'gemini-pro-orchestrator-neon'])
        elif model and effort:
            eff_l = effort.lower()
            m_suf = _AGY_MODEL_EFFORT_RE.match(model)
            base_model = m_suf.group(1) if m_suf else model
            if eff_l in _AGY_SUFFIX_EFFORTS:
                cmd.extend(['--model', f'{base_model}-{eff_l}'])
            else:
                cmd.extend(['--model', base_model, '--effort', effort])
        elif model:
            cmd.extend(['--model', model])
        elif effort:
            cmd.extend(['--effort', effort])
        if settings:
            cmd.extend([
                '--settings',
                json.dumps(settings, separators=(',', ':'), ensure_ascii=False),
            ])
        cmd.extend(['-p', '{prompt}', '--output-format', 'stream-json'])
        cmd.extend(extra_args)
        return cmd

    # client == 'codex'
    cfg_raw = profile.get('config')
    if cfg_raw is None:
        cfg_map: dict[str, Any] = {}
    elif isinstance(cfg_raw, dict):
        cfg_map = cfg_raw
    else:
        raise ValueError('config must be a JSON object')
    sandbox = profile.get('sandbox', 'workspace-write')
    if sandbox is not None and not isinstance(sandbox, str):
        raise ValueError('sandbox must be a string or null')

    cmd = [executable, 'exec']
    if model:
        cmd.extend(['-m', model])
    if effort:
        cmd.extend(['--config', f'model_reasoning_effort="{effort}"'])
    for k, v in cfg_map.items():
        cmd.extend(['--config', f'{k}={_format_toml_value(v)}'])
    cmd.extend(['{prompt}', '--json'])
    if sandbox and sandbox.strip():
        cmd.extend(['--sandbox', sandbox.strip()])
    cmd.extend(extra_args)
    return cmd


def validate_agent_profile(profile: Any) -> Optional[str]:
    """Return an error message if *profile* is invalid, otherwise ``None``."""
    if not isinstance(profile, dict):
        return 'profile must be a JSON object'
    name = profile.get('name')
    if not isinstance(name, str) or not name.strip():
        return 'missing non-empty name'
    try:
        resolve_profile_args(profile)
    except ValueError as exc:
        return str(exc)
    return None


def _materialize_profile(profile: dict) -> dict:
    """Return a copy of *profile* with compiled ``args`` populated."""
    return {**profile, 'args': resolve_profile_args(profile)}


def _read_config_agents(config_path: Optional[str] = None,
                        repo_root: Optional[Union[str, Path]] = None) -> tuple[Path, dict, list[dict]]:
    if config_path:
        path = Path(config_path)
        try:
            cfg = json.loads(path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError) as exc:
            raise RuntimeError(f'Failed to load agent config from {path}: {exc}') from exc
        if not isinstance(cfg, dict):
            raise RuntimeError(f'Failed to load agent config from {path}: root must be a JSON object')
    else:
        base = Path(repo_root) if repo_root is not None else _ROOT
        layers = [
            base / rel
            for rel in (
                Path('configs') / 'default_config.json',
                Path('configs') / 'config.json',
                Path('config.json'),
            )
            if (base / rel).is_file()
        ]
        if not layers:
            path = base / 'configs' / 'default_config.json'
            raise RuntimeError(f'Failed to load agent config from {path}: file not found')
        path = layers[-1]
        cfg = {}
        for layer in layers:
            try:
                raw = json.loads(layer.read_text(encoding='utf-8'))
            except (json.JSONDecodeError, OSError) as exc:
                raise RuntimeError(f'Failed to load agent config from {layer}: {exc}') from exc
            if not isinstance(raw, dict):
                raise RuntimeError(f'Failed to load agent config from {layer}: root must be a JSON object')
            cfg = _deep_merge_config(cfg, raw) if cfg else raw

    agents = cfg.get('agent') or []
    if isinstance(agents, dict):  # tolerate old single-object form
        agents = [agents]
    if not isinstance(agents, list) or not agents:
        raise RuntimeError(f'Failed to load agent config from {path}: empty agent profile list')
    return path, cfg, agents


def load_agent_config(name: Optional[str] = None,
                      config_path: Optional[str] = None,
                      repo_root: Optional[Union[str, Path]] = None,
                      role: Optional[str] = None) -> dict:
    """Load an agent profile from config's `agent` catalog via `agent_roles` or explicit name.

    When *config_path* is None, deep-merges ``configs/default_config.json`` with
    any sparse ``configs/config.json`` / ``config.json`` overrides under *repo_root*.
    """
    path, cfg, agents = _read_config_agents(config_path, repo_root=repo_root)
    by_name: dict[str, dict] = {}
    errors_by_name: dict[str, str] = {}
    for profile in agents:
        if not isinstance(profile, dict) or not isinstance(profile.get('name'), str) or not profile['name'].strip():
            continue
        nm = str(profile['name'])
        if nm in by_name or nm in errors_by_name:
            continue
        err = validate_agent_profile(profile)
        if err is not None:
            errors_by_name[nm] = err
            continue
        by_name[nm] = _materialize_profile(profile)
    if name is not None:
        if name in by_name:
            return by_name[name]
        if name in errors_by_name:
            raise RuntimeError(
                f'Failed to load agent config from {path}: '
                f'invalid agent profile {name!r} ({errors_by_name[name]})'
            )
    if name is None:
        roles = cfg.get('agent_roles')
        if isinstance(roles, dict):
            target = roles.get(role) if (role and role in roles) else roles.get('default')
            if target is not None:
                if not isinstance(target, str):
                    role_label = role if (role and role in roles) else 'default'
                    raise RuntimeError(
                        f'Failed to load agent config from {path}: '
                        f'agent_roles[{role_label!r}] references unknown profile {target!r}'
                    )
                if target in by_name:
                    return by_name[target]
                if target in errors_by_name:
                    raise RuntimeError(
                        f'Failed to load agent config from {path}: '
                        f'invalid agent profile {target!r} ({errors_by_name[target]})'
                    )
                role_label = role if (role and role in roles) else 'default'
                raise RuntimeError(
                    f'Failed to load agent config from {path}: '
                    f'agent_roles[{role_label!r}] references unknown profile {target!r}'
                )
    first = agents[0]
    first_err = validate_agent_profile(first)
    if first_err is not None:
        raise RuntimeError(f'Failed to load agent config from {path}: invalid agent profile entry ({first_err})')
    return _materialize_profile(first)


def list_agent_names(config_path: Optional[str] = None,
                     repo_root: Optional[Union[str, Path]] = None) -> list[str]:
    """Return the names of all agent profiles in the active config's ``agent`` array."""
    path, _, agents = _read_config_agents(config_path, repo_root=repo_root)
    names = [a.get('name') for a in agents if isinstance(a, dict) and a.get('name')]
    if not names:
        raise RuntimeError(f'Failed to load agent config from {path}: no named agent profiles')
    return names


def _read_codex_config_defaults() -> tuple[str, str]:
    """Read top-level ``model`` and ``model_reasoning_effort`` from Codex config.toml."""
    codex_home = Path(os.environ.get('CODEX_HOME') or (Path.home() / '.codex'))
    cfg_path = codex_home / 'config.toml'
    if not cfg_path.is_file():
        return '', ''
    try:
        lines = cfg_path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return '', ''
    model = ''
    effort = ''
    for raw in lines:
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            break
        m_mod = re.match(r'^model\s*=\s*["\']([^"\']+)["\']$', line)
        if m_mod:
            model = m_mod.group(1).strip()
            continue
        m_eff = re.match(r'^model_reasoning_effort\s*=\s*["\']([^"\']+)["\']$', line)
        if m_eff:
            effort = m_eff.group(1).strip()
    return model, effort


def describe_agent_profile(profile: dict) -> dict[str, str]:
    """Extract normalized ``profile``, ``client``, ``model``, and ``effort`` metadata."""
    profile_name = str(profile.get('name') or '')
    raw_args = profile.get('args')
    if not raw_args and profile.get('client'):
        try:
            args = resolve_profile_args(profile)
        except ValueError:
            args = []
    else:
        args = [str(a) for a in (raw_args or [])]
    explicit_client = str(profile.get('client') or '').strip()
    if explicit_client:
        client = explicit_client
    else:
        client = profile_name
        for tok in args:
            if tok == 'env' or ('=' in tok and not tok.startswith('-')):
                continue
            client = Path(tok).name
            break

    model = ''
    effort = ''
    settings_raw = ''
    i = 1
    while i < len(args):
        tok = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ''
        if tok == '--settings' and nxt:
            settings_raw = nxt
            i += 2
            continue
        if tok.startswith('--settings='):
            settings_raw = tok.split('=', 1)[1]
            i += 1
            continue
        if tok in ('--model', '-m') and nxt:
            model = nxt
            i += 2
            continue
        if tok.startswith('--model='):
            model = tok.split('=', 1)[1]
            i += 1
            continue
        if tok.startswith('-m='):
            model = tok.split('=', 1)[1]
            i += 1
            continue
        if tok in ('--effort', '--reasoning-effort', '--model-reasoning-effort') and nxt:
            effort = nxt
            i += 2
            continue
        if tok.startswith(('--effort=', '--reasoning-effort=', '--model-reasoning-effort=')):
            effort = tok.split('=', 1)[1]
            i += 1
            continue
        if tok in ('-c', '--config') and nxt:
            m_eff = re.search(r'model_reasoning_effort\s*=\s*["\']?([^"\'\s,]+)["\']?', nxt)
            if m_eff:
                effort = m_eff.group(1).strip()
            m_mod = re.search(r'(?:^|\.)model\s*=\s*["\']?([^"\'\s,]+)["\']?', nxt)
            if m_mod:
                model = m_mod.group(1).strip()
            i += 2
            continue
        i += 1

    if client == 'agy':
        orch: dict = {}
        if settings_raw:
            try:
                parsed = json.loads(settings_raw)
            except (json.JSONDecodeError, ValueError):
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get('orchestrator'), dict):
                orch = parsed['orchestrator']
        planner = str(orch.get('planner') or '').strip()
        executor = str(orch.get('executor') or '').strip()
        if planner or executor:
            pair = ' + '.join(x for x in (planner, executor) if x)
            model = f'{model} ({pair})' if model else f'orchestrator ({pair})'
            if not effort:
                effs = []
                for label in (planner, executor):
                    m_lvl = re.search(r'\((xhigh|high|medium|low|none)\)\s*$', label, re.IGNORECASE)
                    if m_lvl:
                        effs.append(m_lvl.group(1).lower())
                if effs:
                    effort = effs[0] if len(set(effs)) == 1 else '/'.join(effs)
        elif not effort and model:
            m_agy_eff = re.match(r'^(.+?)-(xhigh|high|medium|low|none)$', model, re.IGNORECASE)
            if m_agy_eff:
                model = m_agy_eff.group(1)
                effort = m_agy_eff.group(2).lower()

    if client == 'codex' and (not model or not effort):
        cfg_model, cfg_effort = _read_codex_config_defaults()
        if not model:
            model = cfg_model
        if not effort:
            effort = cfg_effort

    return {
        'profile': profile_name,
        'client': client,
        'model': model,
        'effort': effort,
    }


def _stream_process(
    process: subprocess.Popen,
    out,
    timeout: Optional[float] = None,
    tail: Optional[list] = None,
    *,
    parser: Optional[StreamParser] = None,
    on_event: Optional[Callable[[StreamEvent], None]] = None,
    on_heartbeat: Optional[Callable[[HeartbeatInfo], None]] = None,
    heartbeat_interval: float = 15.0,
    stall_timeout: Optional[float] = None,
    tool_stall_timeout: Optional[float] = None,
    stall_reason: Optional[list[str]] = None,
    final_eof_grace_s: float = 5.0,
) -> int:
    """Read subprocess output line-by-line into *out* and return the exit code.

    *timeout* (seconds) bounds the whole run: on expiry the process group
    is killed and a non-zero rc is returned so the flow stops
    instead of hanging forever (observed: agent runs up
    to 107 minutes; a stuck agent once wedged the loop indefinitely).
    ``None`` (default) → no timeout (old behavior).

    The read loop is select-based so a SILENT process (no output lines to
    trigger a plain readline) still hits the deadline, still fires
    *on_heartbeat* every *heartbeat_interval* seconds, and enforces
    split stall timeouts (*stall_timeout* while waiting on model/API,
    *tool_stall_timeout* while an agent tool call is in flight).
    """
    import select
    assert process.stdout is not None
    start_time = time.monotonic()
    last_heartbeat = start_time
    last_activity_at = start_time
    last_tool_call: Optional[str] = None
    in_flight_tools: dict[str, str] = {}
    tool_calls = 0
    output_lines = 0
    output_bytes = 0
    final_seen_at: Optional[float] = None
    final_is_error = False
    deadline = None if timeout is None else start_time + timeout
    kept: list[str] = []

    def _state_snapshot(now: float) -> tuple[str, Optional[str], float]:
        active_tool = next(reversed(in_flight_tools.values())) if in_flight_tools else None
        state = 'running_tool' if active_tool else 'waiting_model'
        return state, active_tool, max(0.0, now - last_activity_at)

    def _maybe_heartbeat() -> None:
        nonlocal last_heartbeat
        if on_heartbeat is None or heartbeat_interval <= 0:
            return
        now = time.monotonic()
        if now - last_heartbeat >= heartbeat_interval:
            last_heartbeat = now
            cur_state, active_tool, idle_s = _state_snapshot(now)
            on_heartbeat(HeartbeatInfo(
                elapsed_s=now - start_time,
                last_tool_call=last_tool_call,
                output_lines=output_lines,
                output_bytes=output_bytes,
                idle_s=idle_s,
                in_flight_tool=active_tool,
                tool_calls=tool_calls,
                state=cur_state,
            ))

    try:
        while True:
            now = time.monotonic()
            if deadline is not None:
                remaining = deadline - now
                if remaining <= 0:
                    out.write(f"\n[agent_runner] TIMEOUT after {timeout}s "
                              f"— killing process group\n")
                    out.flush()
                    _kill_group(process)
                    if tail is not None:
                        tail[0] = ''.join(kept[-40:])
                    return 124  # conventional timeout exit code
                wait = min(remaining, 1.0)
            else:
                wait = 1.0
            cur_state, active_tool, idle_s = _state_snapshot(now)
            if final_seen_at is not None:
                post_final_s = now - final_seen_at
                rc_polled = process.poll()
                if rc_polled is not None or post_final_s >= final_eof_grace_s:
                    out.write(
                        f"\n[agent_runner] terminal result received; reaping lingering "
                        f"process group after {post_final_s:.1f}s\n"
                    )
                    out.flush()
                    _kill_group(process)
                    if tail is not None:
                        tail[0] = ''.join(kept[-40:])
                    if rc_polled is not None:
                        return rc_polled
                    return 1 if final_is_error else 0
                wait = min(wait, max(0.01, final_eof_grace_s - post_final_s))
            active_stall_limit = tool_stall_timeout if active_tool else stall_timeout
            if (
                final_seen_at is None
                and active_stall_limit is not None
                and active_stall_limit > 0
            ):
                if idle_s >= active_stall_limit:
                    reason = (
                        f'stalled: {cur_state}({active_tool}) idle={idle_s:.1f}s > {active_stall_limit:.0f}s'
                        if active_tool else
                        f'stalled: {cur_state} idle={idle_s:.1f}s > {active_stall_limit:.0f}s'
                    )
                    out.write(f"\n[agent_runner] {reason} — killing process group\n")
                    out.flush()
                    _kill_group(process)
                    if tail is not None:
                        tail[0] = ''.join(kept[-40:])
                    if stall_reason is not None:
                        stall_reason[0] = reason
                    return STALL_EXIT_CODE
                wait = min(wait, max(0.01, active_stall_limit - idle_s))
            if on_heartbeat is not None and heartbeat_interval > 0:
                until_hb = heartbeat_interval - (now - last_heartbeat)
                wait = min(wait, max(0.01, until_hb))
            ready, _, _ = select.select([process.stdout], [], [], wait)
            if not ready:
                _maybe_heartbeat()
                continue  # no data yet; re-check deadline
            line = process.stdout.readline()
            if not line:
                break  # EOF: child closed stdout
            out.write(line)
            out.flush()
            output_lines += 1
            output_bytes += len(line.encode('utf-8', errors='replace'))
            kept.append(line)
            if len(kept) > 200:
                del kept[:-100]
            if parser is not None:
                parsed = parser.parse_line(line)
                if any(ev.kind != 'raw' or bool(ev.text.strip()) for ev in parsed):
                    last_activity_at = time.monotonic()
                for ev in parsed:
                    if ev.kind == 'tool_call':
                        tool_calls += 1
                        if ev.tool_name:
                            last_tool_call = ev.tool_name
                        cid = ev.tool_call_id or f'_anon_{tool_calls}'
                        in_flight_tools[cid] = ev.tool_name or 'tool'
                    elif ev.kind == 'tool_result':
                        if ev.tool_call_id and ev.tool_call_id in in_flight_tools:
                            in_flight_tools.pop(ev.tool_call_id, None)
                        elif in_flight_tools:
                            in_flight_tools.pop(next(iter(in_flight_tools)), None)
                    elif ev.kind == 'final':
                        in_flight_tools.clear()
                        if final_seen_at is None:
                            final_seen_at = time.monotonic()
                        final_is_error = bool(ev.is_error)
                    if on_event is not None:
                        try:
                            on_event(ev)
                        except Exception as exc:
                            if type(exc).__name__ == 'CancelledError':
                                raise
            elif line.strip():
                last_activity_at = time.monotonic()
            _maybe_heartbeat()
    except (BrokenPipeError, ValueError, OSError):
        pass
    except BaseException:
        _kill_group(process)
        raise
    if tail is not None:
        tail[0] = ''.join(kept[-40:])
    try:
        return process.wait(timeout=None if deadline is None else
                            max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        out.write(f"\n[agent_runner] TIMEOUT after {timeout}s — killing process group\n")
        out.flush()
        _kill_group(process)
        return 124
    except BaseException:
        _kill_group(process)
        raise


def _kill_group(process: subprocess.Popen) -> None:
    """Terminate the process and its whole group (agent CLI + children).

    The agent command may itself spawn children (e.g. test.py builds);
    killing only the direct child would orphan them.  Sends SIGTERM to the
    group, escalates to SIGKILL shortly after if still alive.
    """
    import signal
    try:
        pid = process.pid
    except Exception:
        return
    try:
        pgid = os.getpgid(pid)
    except (ProcessLookupError, PermissionError, OSError):
        pgid = pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    # Wait briefly for lingering group members after parent exit; escalate if needed.
    pg_deadline = time.monotonic() + 1.0
    while time.monotonic() < pg_deadline:
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            return
        time.sleep(0.02)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _spawn(cmd: list, env: Optional[dict] = None,
           cwd: Optional[str] = None, stderr=subprocess.STDOUT) -> subprocess.Popen:
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=stderr,
        stdin=subprocess.DEVNULL,
        text=True,
        errors='replace',
        bufsize=1,
        universal_newlines=True,
        env=env,
        cwd=cwd,
        # New session so the agent process leads its own group: the
        # timeout kill path (killpg) can then reap the agent AND any
        # children (e.g. test.py builds) it spawned, not just the shell.
        start_new_session=True,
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


_PROBE_PROMPT = 'Reply with exactly OK. Do not call any tools.'
_PROBE_PERMISSION_FLAGS = {'--dangerously-skip-permissions', '--allow-all-tools', '--auto'}


def _object(text: str) -> dict:
    try:
        obj = json.loads(text)
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _agy_result(text: str) -> dict:
    result = _object(text)
    if 'status' in result:
        return result
    for line in reversed(text.splitlines()):
        event = _object(line)
        if (event.get('event', event.get('type')) == 'result'
                and isinstance(event.get('result'), dict)):
            return event['result']
    return {}


def _agy_error(text: str) -> str:
    """Report the documented AGY_ERROR record, not a guess based on HTTP 429."""
    for line in reversed(text.splitlines()):
        if line.startswith('AGY_ERROR:'):
            data = _object(line.partition(':')[2])
            status = data.get('status')
            if isinstance(status, str) and status and status.isascii() and status.replace('_', '').isalnum():
                return status
    return ''


def _output_format(cmd: list[str]) -> str:
    for i, arg in enumerate(cmd):
        if arg.startswith('--output-format='):
            return arg.partition('=')[2]
        if arg == '--output-format' and i + 1 < len(cmd):
            return cmd[i + 1]
    return ''


def _is_stream_json_cmd(cmd: list[str]) -> bool:
    if _output_format(cmd) == 'stream-json':
        return True
    return bool(cmd) and Path(cmd[0]).name == 'codex' and '--json' in cmd


def _probe_command(args: list[str]) -> list[str]:
    if sum(arg.count('{prompt}') for arg in args) != 1:
        raise AgentCallFailed('preflight: expected exactly one {prompt} placeholder')
    # Do not inject a probe into a pre-existing conversation. The ordinary
    # {continue} template can still be used by the actual task.
    if any(a.split('=', 1)[0] in ('--continue', '--conversation', '-c', '--resume')
           for a in args[1:]):
        raise AgentCallFailed('preflight: use {continue} rather than explicit session reuse')
    cmd = _build_command([a for a in args if a not in _PROBE_PERMISSION_FLAGS],
                         _PROBE_PROMPT, False)
    if Path(cmd[0]).name == 'agy' and not _output_format(cmd):
        cmd.extend(['--output-format', 'json'])
    return cmd


def _is_preflight_ok(text: str) -> bool:
    """Return True if *text* is a bare OK confirmation (tolerating punctuation/markdown/case)."""
    cleaned = text.strip().strip('`*_"\'').strip().rstrip('.!。！').strip()
    return cleaned.upper() == 'OK'


def _run_probe(cmd: list[str], env: dict, cwd: Optional[str], out) -> None:
    # Let the OS resolve exactly the same exe token, cwd and PATH for both
    # calls. Resolving here in the parent can select a different binary.
    try:
        proc = _spawn(cmd, cwd=cwd, env=env, stderr=subprocess.PIPE)
    except (OSError, ValueError) as exc:
        raise AgentCallFailed(f'preflight: could not start agent: {exc}') from exc
    try:
        stdout, stderr = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        stdout, stderr = proc.communicate()
        out.write(f'# preflight timed out\n{stdout}{stderr}\n')
        out.flush()
        raise AgentCallFailed('preflight: timed out') from None
    except BaseException:
        _kill_group(proc)
        raise
    out.write(f'# preflight rc={proc.returncode}\n{stdout}{stderr}\n')
    out.flush()
    is_agy = Path(cmd[0]).name == 'agy'
    backend_error = _agy_error(stderr) if is_agy else ''
    if proc.returncode or backend_error:
        detail = f' ({backend_error})' if backend_error else ''
        raise AgentCallFailed(f'preflight: agent failed rc={proc.returncode}{detail}')
    if is_agy and _output_format(cmd) in ('json', 'stream-json'):
        result = _agy_result(stdout)
        confirmed = (result.get('status') == 'SUCCESS' and
                     isinstance(result.get('response'), str) and _is_preflight_ok(result['response']))
    elif _is_stream_json_cmd(cmd):
        parser = get_parser(Path(cmd[0]).name)
        events = [ev for ln in stdout.splitlines() for ev in parser.parse_line(ln)]
        has_error = any(ev.kind == 'final' and ev.is_error for ev in events)
        confirmed = (not has_error) and _is_preflight_ok(extract_final_text(events))
    else:
        confirmed = _is_preflight_ok(stdout)
    if not confirmed:
        raise AgentCallFailed('preflight: agent did not return OK')


def _run_task(
    cmd: list[str],
    env: dict,
    cwd: Optional[str],
    timeout: Optional[float],
    out,
    *,
    on_event: Optional[Callable[[StreamEvent], None]] = None,
    on_heartbeat: Optional[Callable[[HeartbeatInfo], None]] = None,
    heartbeat_interval: float = 15.0,
    stall_timeout: Optional[float] = None,
    tool_stall_timeout: Optional[float] = None,
    on_spawn: Optional[Callable[[int], None]] = None,
) -> None:
    is_agy = Path(cmd[0]).name == 'agy'
    track_stream = (
        on_event is not None
        or on_heartbeat is not None
        or (stall_timeout is not None and stall_timeout > 0)
        or (tool_stall_timeout is not None and tool_stall_timeout > 0)
    )
    parser = get_parser(Path(cmd[0]).name) if track_stream else None
    # The CLI error record belongs to stderr. Do not mistake model text on
    # stdout for a backend error. A file lets stderr drain without a pipe.
    with tempfile.TemporaryFile(mode='w+t', encoding='utf-8', errors='replace') as agy_stderr:
        try:
            proc = _spawn(cmd, env=env, cwd=cwd,
                          stderr=agy_stderr if is_agy else subprocess.STDOUT)
        except (OSError, ValueError) as exc:
            raise AgentCallFailed(f'task: could not start agent: {exc}') from exc
        try:
            if on_spawn is not None:
                try:
                    pgid = os.getpgid(proc.pid)
                except OSError:
                    pgid = proc.pid
                on_spawn(pgid)
            tail: list = ['']
            stall_reason = ['']
            rc = _stream_process(
                proc,
                out,
                timeout=timeout,
                tail=tail,
                parser=parser,
                on_event=on_event,
                on_heartbeat=on_heartbeat,
                heartbeat_interval=heartbeat_interval,
                stall_timeout=stall_timeout,
                tool_stall_timeout=tool_stall_timeout,
                stall_reason=stall_reason,
            )
        except BaseException:
            if proc.poll() is None:
                _kill_group(proc)
            raise
        agy_stderr.seek(0)
        stderr = agy_stderr.read()
    if stderr:
        out.write(stderr)
    out.write(f'\n# end: {time.strftime("%Y-%m-%d %H:%M:%S")} (rc={rc})\n')
    out.flush()
    backend_error = _agy_error(stderr) if is_agy else ''
    if is_agy and not backend_error and _output_format(cmd) in ('json', 'stream-json'):
        if _agy_result(tail[0]).get('status') == 'ERROR':
            backend_error = 'AGY reported ERROR'
    if rc or backend_error:
        detail_parts = [p for p in (backend_error, stall_reason[0]) if p]
        detail = f" ({'; '.join(detail_parts)})" if detail_parts else ''
        raise AgentCallFailed(f'task: agent failed rc={rc}{detail}')


def run_agent(
    prompt: str,
    *,
    agent: Optional[str] = None,
    role: Optional[str] = None,
    args: Optional[list] = None,
    env: Optional[dict] = None,
    cwd: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
    continue_session: bool = False,
    log_path: Optional[Union[str, Path]] = None,
    timeout: Optional[float] = None,
    on_event: Optional[Callable[[StreamEvent], None]] = None,
    on_heartbeat: Optional[Callable[[HeartbeatInfo], None]] = None,
    heartbeat_interval: float = 15.0,
    stall_timeout: Optional[float] = None,
    tool_stall_timeout: Optional[float] = None,
    on_spawn: Optional[Callable[[int], None]] = None,
    **kwargs,
) -> int:
    """Run a one-turn OK probe and then the task, or raise AgentCallFailed.

    Both calls use the selected profile/environment/route. A successful
    probe only demonstrates availability at that moment, not remaining quota.
    """
    eff_root: Optional[Union[str, Path]] = repo_root
    if eff_root is None and cwd is not None:
        cwd_p = Path(cwd)
        if (
            (cwd_p / 'config.json').is_file()
            or (cwd_p / 'configs' / 'config.json').is_file()
            or (cwd_p / 'configs' / 'default_config.json').is_file()
        ):
            eff_root = cwd_p
    load_sig = inspect.signature(load_agent_config).parameters
    load_kwargs: dict[str, Any] = {}
    if eff_root is not None and 'repo_root' in load_sig:
        load_kwargs['repo_root'] = eff_root
    if role is not None and 'role' in load_sig:
        load_kwargs['role'] = role
    profile = load_agent_config(agent, **load_kwargs)
    if agent is not None and profile['name'] != agent:
        raise AgentCallFailed(f'preflight: unknown agent profile {agent!r}')
    if args is None:
        args = profile['args']
    effective_env = dict(os.environ)
    effective_env.update(env or {})
    probe = _probe_command(args)
    cmd = _build_command(args, prompt, continue_session)
    watch_roots: list[Path] = []
    primary_root = Path(cwd) if cwd else (Path(eff_root) if eff_root is not None else _ROOT)
    watch_roots.append(primary_root)
    if eff_root is not None and Path(eff_root) != primary_root:
        watch_roots.append(Path(eff_root))
    debris_snapshots = [(r, snapshot_root_debris(r)) for r in watch_roots]
    try:
        if log_path:
            path = Path(log_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('w', encoding='utf-8', buffering=1) as out:
                print(f'[agent_runner] log: {path}', file=sys.stderr, flush=True)
                if role:
                    out.write(f'# role: {role}\n')
                out.write(f'# profile: {profile["name"]}\n')
                _run_probe(probe, effective_env, cwd, out)
                out.write(f'# task start: {time.strftime("%Y-%m-%d %H:%M:%S")}\n')
                out.flush()
                _run_task(
                    cmd,
                    effective_env,
                    cwd,
                    timeout,
                    out,
                    on_event=on_event,
                    on_heartbeat=on_heartbeat,
                    heartbeat_interval=heartbeat_interval,
                    stall_timeout=stall_timeout,
                    tool_stall_timeout=tool_stall_timeout,
                    on_spawn=on_spawn,
                )
        else:
            _run_probe(probe, effective_env, cwd, sys.stderr)
            _run_task(
                cmd,
                effective_env,
                cwd,
                timeout,
                sys.stdout,
                on_event=on_event,
                on_heartbeat=on_heartbeat,
                heartbeat_interval=heartbeat_interval,
                stall_timeout=stall_timeout,
                tool_stall_timeout=tool_stall_timeout,
                on_spawn=on_spawn,
            )
    finally:
        for root_dir, before in debris_snapshots:
            cleanup_new_root_debris(root_dir, before)
    return 0


if __name__ == "__main__":
    # Direct CLI invocation: python3 agent_runner.py <prompt> (uses agent_roles in config)
    import argparse
    ap = argparse.ArgumentParser(description="通用 Agent 接口")
    ap.add_argument("prompt", help="发送给 agent 的提示文本")
    args = ap.parse_args()
    try:
        sys.exit(run_agent(args.prompt))
    except AgentCallFailed as exc:
        sys.exit(str(exc))
