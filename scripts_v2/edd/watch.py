"""Presentation layer (Rich Live watch dashboard & status text) for ``state.db``.

Strictly presentation only — all SQL queries and tree grouping live in
:mod:`edd.projection`.
"""

from __future__ import annotations

import io
import re
import select
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from rich import box
from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from alcorpora.verify import log
from .projection import (
    build_workflow_tree_data,
    collect_snapshot,
    format_snapshot_json,
)


def _fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return '-'
    total = int(seconds)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f'{hrs}h {mins:02d}m {secs:02d}s'
    if mins > 0:
        return f'{mins}m {secs:02d}s'
    return f'{seconds:.1f}s'


def _usage_text(report: dict[str, Any], lang: str) -> str:
    def tokens(key: str) -> str:
        value = report.get(key)
        return f'{value:,}' if value is not None else '—'

    cost = report.get('total_cost_usd')
    amount = f'${cost:.2f}' if cost is not None else '—'
    elapsed = _fmt_duration(report.get('duration_s'))
    source = f"{report['ts']}  {report.get('backend') or '—'}  {elapsed}"
    inputs, outputs = tokens('input_tokens'), tokens('output_tokens')
    read, write = tokens('cache_read_input_tokens'), tokens('cache_creation_input_tokens')
    if lang == 'zh':
        header = f"最近上报  {source}  估算费用 {amount}"
        counts = f"Token  输入 {inputs}  输出 {outputs}  缓存读 {read}  缓存写 {write}"
    else:
        header = f"Latest usage  {source}  Est. cost {amount}"
        counts = f"Tokens  In {inputs}  Out {outputs}  Cache read {read}  Write {write}"
    return f"{header}\n{report['unit_key'] or '—'}\n{counts}"


def render_status_text(snapshot: dict[str, Any]) -> str:
    """Format a concise plain-text one-shot status summary."""
    lines: list[str] = [
        f"ALForce status  ({snapshot['collected_at']})",
        f"DB: {snapshot['db_path']}"
        + ('' if snapshot['db_exists'] else '  [not found]'),
    ]

    stop = snapshot.get('stop_requested')
    if stop:
        reason = f" ({stop['reason']})" if stop.get('reason') else ''
        lines.append(f"STOP REQUESTED at {stop['ts']}{reason}")

    active = snapshot.get('active_units') or []
    lines.append(f"\nActive units ({len(active)}):")
    if active:
        for u in active:
            wf = f"{u['workflow_id']}/" if u.get('workflow_id') else ''
            elapsed = _fmt_duration(u.get('elapsed_s'))
            lines.append(
                f"  - {wf}{u['unit_key']} [{u['kind'] or 'unit'}]"
                f" attempt={u['attempt']} elapsed={elapsed}"
            )
    else:
        lines.append("  (none)")

    recent_u = snapshot.get('recent_units') or []
    if recent_u:
        lines.append(f"\nRecent units ({len(recent_u)}):")
        for u in recent_u[:5]:
            commit = f" commit={u['git_commit'][:8]}" if u.get('git_commit') else ''
            lines.append(
                f"  - {u['unit_key']} status={u['status']}"
                f" started={u['started'] or '-'} finished={u['finished'] or '-'}{commit}"
            )

    hb = snapshot.get('latest_heartbeat')
    if hb:
        tool = hb.get('last_tool_call') or '-'
        state_str = ''
        if hb.get('state'):
            in_flight = hb.get('in_flight_tool')
            st_lbl = f"{hb['state']}({in_flight})" if in_flight else str(hb['state'])
            state_str = (
                f" state={st_lbl} idle={_fmt_duration(hb.get('idle_s'))}"
                f" tools={hb.get('tool_calls', 0)}"
            )
        lines.append(
            f"\nLatest heartbeat: {hb['ts']} unit={hb['unit_key'] or '-'}"
            f" elapsed={_fmt_duration(hb.get('elapsed_s'))}{state_str}"
            f" last_tool={tool} lines={hb.get('output_lines', 0)}"
            f" bytes={hb.get('output_bytes', 0)}"
        )

    if usage := snapshot.get('latest_agent_usage'):
        lines.append('\n' + _usage_text(usage, 'en'))

    bp = snapshot.get('build_progress')
    if bp:
        lbl = f" ({bp['label']})" if bp.get('label') else ''
        lines.append(
            f"\nBuild progress{lbl}: [{bp['current']}/{bp['total']}]"
            f" ({bp['pct']:.1f}%) {bp['line']}"
        )

    tp = snapshot.get('test_progress') or {}
    if tp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(tp['counts'].items()))
        lat = tp.get('latest') or {}
        lines.append(
            f"\nTest progress: total={tp['total']} ({parts})"
            f" latest={lat.get('test', '-')} [{lat.get('status', '-')}]"
        )

    bnp = snapshot.get('bench_progress') or {}
    if bnp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(bnp['counts'].items()))
        lat = bnp.get('latest') or {}
        lines.append(
            f"\nBench progress: total={bnp['total']} ({parts})"
            f" latest={lat.get('case_id', '-')} [{lat.get('status', '-')}]"
        )

    tools = snapshot.get('recent_tool_calls') or []
    if tools:
        lines.append(f"\nRecent tool calls ({len(tools)}):")
        for tc in tools:
            summary = f" — {tc['summary']}" if tc.get('summary') else ''
            lines.append(f"  - [{tc['ts']}] {tc['tool_name']}{summary}")

    corpora = snapshot.get('corpora') or {}
    if corpora:
        lines.append("\nCorpora:")
        for cname, info in sorted(corpora.items()):
            parts = ', '.join(
                f"{k}={v}" for k, v in sorted(info['counts'].items())
            )
            lb = info.get('latest_bench')
            bench_txt = ''
            if lb:
                sec = lb.get('case_sum_seconds') or lb.get('cpu_seconds') or lb.get('wall_seconds')
                sec_s = f'{float(sec):.1f}s' if sec is not None else '-'
                ratio_s = f' ({float(lb["ratio"]):.2f}x)' if lb.get('ratio') is not None else ''
                verdict = 'PASS' if lb.get('ok') else 'FAIL'
                bench_txt = (
                    f" | bench[{lb.get('stage', '')}]="
                    f"{lb.get('passed', 0)}/{lb.get('total', 0)} {verdict} "
                    f"{sec_s}{ratio_s}"
                )
            lines.append(f"  - {cname}: total={info['total']} ({parts or 'empty'}){bench_txt}")

    todo = snapshot.get('todo') or {}
    lines.append(
        f"\nTodo: total={todo.get('total', 0)} open={todo.get('open', 0)}"
        f" pending={todo.get('pending', 0)} done={todo.get('done', 0)} skip={todo.get('skip', 0)}"
    )
    for item in (todo.get('open_items') or [])[:5]:
        lines.append(
            f"  - {item['id']} ({item['kind']} {item['fail_type']})"
            f" stem={item['stem'] or '-'} test={item['test'] or '-'}"
        )

    return '\n'.join(lines) + '\n'


@dataclass
class WatchState:
    """Interactive state for the Rich Live watch dashboard."""

    lang: str = 'zh'
    focus: str = 'page'  # 'page' (whole overview) | 'units' | 'tools'
    page_offset: int = 0
    page_total_lines: int = 0
    tree_total_lines: int = 0
    viewport_height: int = 24
    unit_offset: int = 0
    unit_limit: int = 12
    tool_offset: int = 0
    tool_limit: int = 12
    unit_cursor: int = 0
    tool_cursor: int = 0
    tool_rows_total: int = 0
    tree_line_start: int = 0
    show_detail: bool = True


def _clamp_offset(offset: int, total: int, limit: int) -> int:
    if total <= limit:
        return 0
    return max(0, min(offset, total - limit))


def apply_watch_key(
    state: WatchState,
    key: str,
    *,
    units_total: int,
    tools_total: int,
    page_total: int | None = None,
    viewport_height: int | None = None,
) -> bool:
    """Apply one keystroke to *state*. Returns True if the user requested quit."""
    if key in ('q', 'Q', '\x03'):
        return True
    if key in ('l', 'L'):
        state.lang = 'en' if state.lang == 'zh' else 'zh'
        return False
    if key in ('i', 'I'):
        state.show_detail = not state.show_detail
        return False
    if key == '\t':
        order = ('page', 'units', 'tools')
        idx = order.index(state.focus) if state.focus in order else 0
        state.focus = order[(idx + 1) % len(order)]
        return False
    if key == '0':
        state.focus = 'page'
        return False
    if key == '1':
        state.focus = 'units'
        return False
    if key == '2':
        state.focus = 'tools'
        return False

    p_tot = state.page_total_lines if page_total is None else page_total
    p_lim = max(1, state.viewport_height if viewport_height is None else viewport_height)

    def _nav_action(limit_val: int) -> tuple[str, int] | None:
        if key in ('j', '\x1b[B', '\x1bOB'):
            return ('rel', 1)
        if key in ('k', '\x1b[A', '\x1bOA'):
            return ('rel', -1)
        if key in ('d', ' ', '\x1b[6~'):
            return ('page', max(1, limit_val // 2))
        if key in ('u', 'b', '\x1b[5~'):
            return ('page', -max(1, limit_val // 2))
        if key in ('g', '\x1b[H', '\x1bOH', '\x1b[1~'):
            return ('top', 0)
        if key in ('G', '\x1b[F', '\x1bOF', '\x1b[4~'):
            return ('end', 0)
        return None

    if state.focus == 'units':
        has_tree = state.tree_total_lines > 0
        total = state.tree_total_lines if has_tree else units_total
        limit = p_lim if has_tree else max(1, state.unit_limit)
        act = _nav_action(limit)
        if act is None:
            return False
        kind, delta = act
        if total <= 0:
            state.unit_cursor = 0
            state.unit_offset = 0
            return False
        cur = max(0, min(total - 1, state.unit_cursor))
        if kind in ('rel', 'page'):
            cur = max(0, min(total - 1, cur + delta))
        elif kind == 'top':
            cur = 0
        else:
            cur = total - 1
        state.unit_cursor = cur
        off = _clamp_offset(state.unit_offset, total, limit)
        if cur < off:
            off = cur
        elif cur >= off + limit:
            off = cur - limit + 1
        state.unit_offset = _clamp_offset(off, total, limit)
        return False

    if state.focus == 'tools':
        limit = max(1, state.tool_limit)
        act = _nav_action(limit)
        if act is None:
            return False
        kind, delta = act
        vis_rows = state.tool_rows_total if state.tool_rows_total > 0 else min(tools_total, limit)
        if tools_total <= 0 or vis_rows <= 0:
            state.tool_cursor = 0
            state.tool_offset = 0
            return False
        cur = max(0, min(vis_rows - 1, state.tool_cursor))
        off = _clamp_offset(state.tool_offset, tools_total, limit)
        if kind == 'rel':
            nxt = cur + delta
            if 0 <= nxt < vis_rows:
                cur = nxt
            elif nxt >= vis_rows and off + vis_rows < tools_total:
                off = _clamp_offset(off + delta, tools_total, limit)
                cur = vis_rows - 1
            elif nxt < 0 and off > 0:
                off = _clamp_offset(off + delta, tools_total, limit)
                cur = 0
        elif kind == 'page':
            off = _clamp_offset(off + delta, tools_total, limit)
            cur = max(0, min(vis_rows - 1, cur))
        elif kind == 'top':
            off = 0
            cur = 0
        else:
            off = _clamp_offset(tools_total, tools_total, limit)
            cur = vis_rows - 1
        state.tool_cursor = cur
        state.tool_offset = off
        return False

    # focus == 'page' (Overview)
    act = _nav_action(p_lim)
    if act is None:
        return False
    kind, delta = act
    if kind == 'rel' and state.tree_total_lines > 0:
        t_tot = state.tree_total_lines
        t_start = max(0, state.tree_line_start)
        t_end = t_start + t_tot - 1
        cur = max(0, min(t_tot - 1, state.unit_cursor))
        off = _clamp_offset(state.page_offset, p_tot, p_lim)
        if delta > 0:
            if cur < t_tot - 1:
                cur += 1
                line_idx = t_start + cur
                if line_idx < off:
                    off = line_idx
                elif line_idx >= off + p_lim:
                    off = line_idx - p_lim + 1
            else:
                off += 1
        else:
            if off > t_end:
                off -= 1
            elif cur > 0:
                cur -= 1
                line_idx = t_start + cur
                if line_idx < off:
                    off = line_idx
                elif line_idx >= off + p_lim:
                    off = line_idx - p_lim + 1
            else:
                off = max(0, off - 1)
        state.unit_cursor = cur
        state.page_offset = _clamp_offset(off, p_tot, p_lim)
        return False

    off = state.page_offset
    if kind in ('rel', 'page'):
        off += delta
    elif kind == 'top':
        off = 0
        state.unit_cursor = 0
    else:
        off = max(0, p_tot - p_lim)
    state.page_offset = _clamp_offset(off, p_tot, p_lim)
    return False


_WF_TOKENS_ZH_TO_EN = (
    ('EDD↳提取↳TDD-', 'EDD-Fix-TDD-'),
    ('EDD↳提取-', 'EDD-Fix-'),
    ('提取并修复-', 'EDD-Fix-'),
    ('修复转译器-', 'EDD-Fix-TDD-'),
    ('EDD验证并修复-', 'EDD-verify-fix-'),
    ('EDD验证-', 'EDD-verify-'),
    ('EDD主流程-', 'EDD-'),
    ('EDD推进-', 'EDD-advance-'),
    ('EDD二分修复-', 'EDD-bisect-fix-'),
    ('EDD二分-', 'EDD-bisect-'),
    ('TDD主流程-清空待修队列-', 'TDD-drain-queue-'),
    ('清空待修队列-', 'TDD-drain-queue-'),
    ('TDD单测-', 'TDD-fix-'),
    ('修复用例-', 'TDD-fix-'),
    ('自动修复-', 'EDD-'),
    ('全C++验证并修复-', 'EDD-verify-fix-'),
    ('全C++验证-', 'EDD-verify-'),
    ('-续跑-', '-resume-'),
    ('-重跑-', '-reset-'),
    ('-重试-', '-retry-'),
    ('-全C++-', '-allcpp-'),
    ('-转换失败-', '-convert-'),
    ('-编译失败-', '-build-'),
    ('-基线失败-', '-baseline-'),
    ('-运行失败-', '-runtime-'),
    ('-二分定位-', '-bisect-'),
)

_WF_TOKENS_EN_TO_ZH = (
    ('EDD-Fix-TDD-', 'EDD↳提取↳TDD-'),
    ('EDD-Fix-', 'EDD↳提取-'),
    ('EDD-verify-fix-', 'EDD验证并修复-'),
    ('EDD-verify-', 'EDD验证-'),
    ('EDD-advance-', 'EDD推进-'),
    ('EDD-bisect-fix-', 'EDD二分修复-'),
    ('EDD-bisect-', 'EDD二分-'),
    ('TDD-drain-queue-', 'TDD主流程-清空待修队列-'),
    ('TDD-fix-', 'TDD单测-'),
    ('EDD-', 'EDD主流程-'),
    ('-resume-', '-续跑-'),
    ('-reset-', '-重跑-'),
    ('-retry-', '-重试-'),
    ('-allcpp-', '-全C++-'),
    ('-convert-', '-转换失败-'),
    ('-build-', '-编译失败-'),
    ('-baseline-', '-基线失败-'),
    ('-runtime-', '-运行失败-'),
    ('-bisect-', '-二分定位-'),
)

_ROUND_ZH_RE = re.compile(r'-第(\d+)轮(?=-|$)')
_CYCLE_ZH_RE = re.compile(r'-第(\d+)次(?=-|$)')
_ROUND_EN_RE = re.compile(r'-try(\d+)(?=-|$)')
_CYCLE_EN_RE = re.compile(r'-c(\d+)(?=-|$)')


def _translate_wf_label(wf_id: str, lang: str) -> str:
    if not wf_id:
        return '-'
    out = wf_id
    pairs = _WF_TOKENS_ZH_TO_EN if lang == 'en' else _WF_TOKENS_EN_TO_ZH
    for src, dst in pairs:
        out = out.replace(src, dst)
    if lang == 'en':
        out = _ROUND_ZH_RE.sub(r'-try\1', out)
        out = _CYCLE_ZH_RE.sub(r'-c\1', out)
    else:
        out = _ROUND_EN_RE.sub(r'-第\1轮', out)
        out = _CYCLE_EN_RE.sub(r'-第\1次', out)
    return out


_STATUS_ZH = {
    'running': '运行中',
    'completed': '已完成',
    'failed': '失败',
    'aborted': '已中止',
    'crashed': '异常退出',
    'paused': '已暂停',
}


def _wf_layer_style(lvl: int) -> str:
    """Return distinct Rich style for each workflow hierarchy layer."""
    if lvl == 1:
        return 'bold bright_cyan'
    if lvl == 2:
        return 'bold bright_yellow'
    if lvl == 3:
        return 'bold bright_green'
    return 'bold green'


def _unit_category_meta(unit_key: str, kind: str, lang: str = 'zh') -> tuple[str, str]:
    """Return (badge_label, Rich style) by unit operation type."""
    k = kind.lower()
    uk = unit_key.lower()
    if k == 'stage_gate' or uk.startswith('edd:stage_pass:'):
        return ('阶段通过' if lang == 'zh' else 'Stage Pass', 'bold bright_green')
    if 'commit' in k or ':commit:' in uk or ':et_commit:' in uk:
        return ('Git提交' if lang == 'zh' else 'Commit', 'bold bright_green')
    if 'tdd_agent_fix' in k or 'tdd_repair' in k or 'tdd_fix' in k or uk.startswith(
        ('tdd:fix:', 'tdd:repair:')
    ):
        return ('Agent修复' if lang == 'zh' else 'Agent-Fix', 'bold deep_pink2')
    if 'agent' in k or uk.startswith('fix:et_agent:'):
        return ('Agent提取' if lang == 'zh' else 'Agent-Extract', 'bold medium_purple1')
    if 'full_regression' in k or uk.startswith('tdd:fullreg:'):
        return ('全量回归' if lang == 'zh' else 'Full-Reg', 'bold orange1')
    if (
        'targeted' in k
        or 'bench' in k
        or 'verify_fails' in k
        or 'verify_tdd' in k
        or 'final_probe' in k
        or k == 'u_bisect_baseline'
        or uk.startswith(
            (
                'tdd:targeted:',
                'fix:et_fails:',
                'fix:et_verify_tdd:',
                'edd:stem_bench:',
                'edd:sweep_bench:',
                'edd:baseline_bench:',
                'bisect:baseline:',
                'bisect:final_probe:',
            )
        )
    ):
        return ('测试验证' if lang == 'zh' else 'Verify', 'bright_yellow')
    if 'convert' in k or uk.startswith(('edd:convert:', 'fix:reconvert:')):
        return ('F2C转译' if lang == 'zh' else 'Convert', 'bright_cyan')
    if (
        'build' in k
        or 'origin' in k
        or uk.startswith(
            ('edd:stem_build:', 'edd:sweep_build:', 'edd:origin:', 'bisect:batch_build:', 'bisect:origin:')
        )
    ):
        return ('C++构建' if lang == 'zh' else 'Build', 'bright_blue')
    if (
        'guard' in k
        or 'structure' in k
        or 'fortran_safe' in k
        or 'begin' in k
        or 'finalize' in k
        or 'check_extracted' in k
        or uk.startswith(
            ('tdd:gitguard:', 'fix:et_struct:', 'fix:et_fsafe:', 'fix:begin:', 'fix:finalize:', 'fix:et_exhausted:')
        )
    ):
        return ('守门检查' if lang == 'zh' else 'Guard', 'grey62')
    if k in ('wf_enter', 'wf_exit') or uk.startswith(('wf:enter:', 'wf:exit:')):
        return ('流程' if lang == 'zh' else 'Flow', 'bold white')
    if k == 'control_signal' or uk.startswith('control:'):
        style = 'bold bright_red' if ':abort:' in uk else 'bold bright_yellow'
        return ('控制指令' if lang == 'zh' else 'Control', style)
    return (kind or 'unit', 'white')


def _unit_category_style(unit_key: str, kind: str) -> str:
    """Return distinct Rich style by unit operation type."""
    return _unit_category_meta(unit_key, kind)[1]


def _status_style(status: str, *, is_active: bool) -> str:
    """Return distinct Rich style for unit execution status."""
    if is_active or status == 'running':
        return 'bold bright_green'
    if status == 'completed':
        return 'green'
    if status in ('failed', 'crashed'):
        return 'bold red'
    if status == 'aborted':
        return 'magenta'
    return 'yellow'


def _tool_name_style(tool_name: str) -> str:
    """Return distinct Rich style for agent tool call categories."""
    low = tool_name.lower()
    if low in ('command_execution', 'bash', 'run_command', 'shell'):
        return 'bold bright_yellow'
    if low.startswith(('kb_rag', 'mcp_')) or low == 'call_mcp_tool':
        return 'bold deep_sky_blue1'
    if low in ('edit', 'write', 'edit_file', 'write_file', 'multiedit', 'file_change'):
        return 'bold magenta'
    if low in ('read', 'grep', 'glob', 'read_file', 'find_by_name', 'grep_search'):
        return 'bright_cyan'
    if low in ('manage_task', 'schedule', 'exit_plan_mode', 'invoke_subagent', 'send_message', 'agent'):
        return 'bold spring_green2'
    return 'bold white'


_LONG_HEX_RE = re.compile(r'^[0-9a-fA-F]{16,}$')


def _format_unit_key_display(unit_key: str) -> str:
    """Strip long hex content/commit hash segments from *unit_key* for compact display."""
    if not unit_key or ':' not in unit_key:
        return unit_key
    kept = [seg for seg in unit_key.split(':') if not _LONG_HEX_RE.fullmatch(seg)]
    return ':'.join(kept) if kept else unit_key


def _format_unit_action(
    unit_key: str,
    kind: str,
    res_data: dict[str, Any],
    lang: str = 'zh',
) -> str:
    """Format a human-readable bilingual action summary for *unit_key* / *kind*."""
    k = kind.lower()
    parts = unit_key.split(':')
    zh = lang == 'zh'

    def _stem_short(raw: str) -> str:
        return raw.rsplit('/', 1)[-1] if '/' in raw else raw

    if k == 'wf_enter' or unit_key.startswith('wf:enter:'):
        wf_type = str(res_data.get('workflow_type') or '').upper()
        act = str(res_data.get('action') or '').strip()
        ag = str(res_data.get('agent') or '').strip()
        extras = [x for x in (wf_type, act, ag) if x]
        sfx = f" ({', '.join(extras)})" if extras else ''
        verb = ('重入' if zh else 'Re-enter') if res_data.get('reentry') else ('启动' if zh else 'Start')
        return f'{verb}{sfx}'

    if k == 'wf_exit' or unit_key.startswith('wf:exit:'):
        wf_type = str(res_data.get('workflow_type') or '').upper()
        reason = str(res_data.get('reason') or '').strip()
        parts_txt = [x for x in (wf_type, reason) if x]
        sfx = f" ({': '.join(parts_txt)})" if parts_txt else ''
        return ('退出' if zh else 'Exit') + sfx

    if k == 'control_signal' or unit_key.startswith('control:'):
        action = str(res_data.get('action') or (parts[1] if len(parts) > 1 else 'stop')).lower()
        reason = str(res_data.get('reason') or '').strip()
        sfx = f' ({reason})' if reason else ''
        if action == 'abort':
            return f'发送中止指令{sfx}' if zh else f'Send abort signal{sfx}'
        return f'发送暂停指令{sfx}' if zh else f'Send stop signal{sfx}'

    if k == 'stage_gate' or unit_key.startswith('edd:stage_pass:'):
        stage_val = str(res_data.get('stage') or (parts[-1] if parts else '')).lower()
        n_pass = res_data.get('n_pass', 0)
        n_total = res_data.get('n_total', 0)
        counts = f' ({n_pass}/{n_total})' if n_total else ''
        if stage_val == 'convert':
            return f'✓ 转译阶段全部通过{counts}' if zh else f'✓ Convert stage passed{counts}'
        if stage_val == 'build':
            return f'✓ 全 C++ 编译全部通过{counts}' if zh else f'✓ All-C++ build stage passed{counts}'
        if stage_val == 'runtime':
            r_counts = f' ({n_pass}/{n_total} PASS)' if n_total else ''
            return f'✓ 运行验证全部通过{r_counts}' if zh else f'✓ Runtime verification passed{r_counts}'
        return f'✓ 阶段通过{counts}' if zh else f'✓ Stage passed{counts}'
    if k == 'u_convert_candidates' or unit_key.startswith('edd:convert:'):
        return '全量转译候选文件' if zh else 'Convert candidates'
    if k in ('u_edd_ensure_origin', 'u_bisect_ensure_origin') or unit_key.startswith(
        ('edd:origin:', 'bisect:origin:')
    ):
        return '构建原版 Fortran 基线' if zh else 'Build Fortran origin'
    if k == 'u_sweep_build_all_cpp' or unit_key.startswith('edd:sweep_build:'):
        rnd = next((p for p in reversed(parts) if p.isdigit()), '')
        sfx = f' #{rnd}' if rnd else ''
        return f'全 C++ 编译扫描{sfx}' if zh else f'All-C++ build sweep{sfx}'
    if k == 'u_sweep_bench_all_cpp' or unit_key.startswith('edd:sweep_bench:'):
        rnd = next((p for p in reversed(parts) if p.isdigit()), '')
        sfx = f' #{rnd}' if rnd else ''
        return f'全 C++ 运行基准扫描{sfx}' if zh else f'All-C++ bench sweep{sfx}'
    if k == 'u_baseline_build' or unit_key.startswith('edd:baseline_build:'):
        return '基线构建' if zh else 'Baseline build'
    if k == 'u_baseline_bench_apply' or unit_key.startswith('edd:baseline_bench:'):
        return '基线运行验证' if zh else 'Baseline benchmark'
    if k == 'u_stem_build' or unit_key.startswith('edd:stem_build:'):
        base = '逐文件构建' if zh else 'Stem build'
        if res_data.get('n_total') is not None and res_data.get('latest_key'):
            return f"{base} ({res_data.get('n_pass', 0)}/{res_data['n_total']} {_stem_short(str(res_data['latest_key']))})"
        if len(parts) >= 4:
            return f'{base} {_stem_short(parts[3])}'
        return base
    if k == 'u_stem_bench_classify' or unit_key.startswith('edd:stem_bench:'):
        base = '逐文件运行验证' if zh else 'Stem benchmark'
        if res_data.get('n_total') is not None and res_data.get('latest_key'):
            return f"{base} ({res_data.get('n_pass', 0)}/{res_data['n_total']} {_stem_short(str(res_data['latest_key']))})"
        if len(parts) >= 4:
            return f'{base} {_stem_short(parts[3])}'
        return base
    if k == 'u_bisect_all_cpp_probe_build' or unit_key.startswith('bisect:allcpp_build:'):
        return '全 C++ 探测构建' if zh else 'All-C++ probe build'
    if k == 'u_bisect_all_cpp_probe_bench' or unit_key.startswith('bisect:allcpp_bench:'):
        return '全 C++ 探测运行' if zh else 'All-C++ probe bench'
    if k == 'u_bisect_baseline' or unit_key.startswith('bisect:baseline:'):
        return '二分干净集基线验证' if zh else 'Bisect clean-set baseline'
    if k == 'u_bisect_batch_build' or unit_key.startswith('bisect:batch_build:'):
        seq = parts[3] if len(parts) >= 4 else ''
        return f'二分批次构建 #{seq}' if zh else f'Bisect batch build #{seq}'
    if k == 'u_bisect_batch_bench_classify' or unit_key.startswith('bisect:batch_bench:'):
        seq = parts[3] if len(parts) >= 4 else ''
        return f'二分批次运行判别 #{seq}' if zh else f'Bisect batch bench #{seq}'
    if k == 'u_bisect_final_probe' or unit_key.startswith('bisect:final_probe:'):
        return '二分终验探测' if zh else 'Bisect final probe'

    if k == 'fix_begin' or unit_key.startswith('fix:begin:'):
        return '初始化修复' if zh else 'Init fix'
    if k == 'et_agent' or unit_key.startswith('fix:et_agent:'):
        att = parts[-1] if len(parts) >= 6 and parts[-1].isdigit() else ''
        sfx = (f' (第{att}次)' if zh else f' (#{att})') if att else ''
        return ('提炼最小复现' if zh else 'Extract repro') + sfx
    if k == 'et_verify_fortran_safe' or unit_key.startswith('fix:et_fsafe:'):
        return 'Fortran 安全校验' if zh else 'Fortran safety check'
    if k == 'et_verify_structure' or unit_key.startswith('fix:et_struct:'):
        return '用例结构校验' if zh else 'Structure check'
    if k == 'et_verify_fails' or unit_key.startswith('fix:et_fails:'):
        return '确认可复现失败' if zh else 'Verify repro fails'
    if k == 'et_commit_gap' or unit_key.startswith('fix:et_commit:'):
        return '提交 gap 用例' if zh else 'Commit gap test'
    if k == 'et_check_extracted' or unit_key.startswith('fix:et_exhausted:'):
        return '提取重试耗尽' if zh else 'Extract retries exhausted'
    if k == 'et_verify_tdd' or unit_key.startswith('fix:et_verify_tdd:'):
        eid = parts[-1] if len(parts) >= 6 else ''
        return (f'确认 TDD 已关闭 {eid}' if zh else f'Verify TDD closed {eid}').strip()
    if k == 'reconvert_candidates' or unit_key.startswith('fix:reconvert:'):
        return '修复后重转换' if zh else 'Reconvert candidates'
    if k == 'fix_finalize_stem' or unit_key.startswith('fix:finalize:'):
        return '本轮修复收尾' if zh else 'Finalize fix round'

    eid = parts[2] if len(parts) >= 3 else ''
    if k in ('tdd_agent_fix', 'tdd_fix') or unit_key.startswith('tdd:fix:'):
        return (f'修改 src/ 修复 {eid}' if zh else f'Fix src/: {eid}').strip()
    if k == 'tdd_repair_test' or unit_key.startswith('tdd:repair:'):
        return (f'修复测试基建 {eid}' if zh else f'Repair test: {eid}').strip()
    if k == 'tdd_git_guard' or unit_key.startswith('tdd:gitguard:'):
        return 'Git 变更边界检查' if zh else 'Git diff guard'
    if k == 'tdd_targeted_verify' or unit_key.startswith('tdd:targeted:'):
        return (f'定向回归验证 {eid}' if zh else f'Targeted verify: {eid}').strip()
    if k == 'tdd_full_regression' or unit_key.startswith('tdd:fullreg:'):
        return (f'全量回归测试 {eid}' if zh else f'Full regression: {eid}').strip()
    if k == 'tdd_commit_src' or unit_key.startswith('tdd:commit:'):
        return (f'提交 src/ 修复 {eid}' if zh else f'Commit src/ fix: {eid}').strip()

    return _format_unit_key_display(unit_key)


def _format_unit_leaf(u: dict[str, Any], *, is_active: bool, lang: str = 'zh') -> str:
    st = u.get('status') or ('running' if is_active else '-')
    res_data = u.get('result') if isinstance(u.get('result'), dict) else {}
    if not is_active and u.get('outcome') == 'not_passed':
        st_disp = '未通过' if lang == 'zh' else 'not passed'
        s_style = 'bold red'
    else:
        st_disp = _STATUS_ZH.get(st, st) if lang == 'zh' else st
        s_style = _status_style(st, is_active=is_active)
    st_s = f'[{s_style}]{st_disp}[/{s_style}]'
    if is_active:
        dur = _fmt_duration(u.get('elapsed_s'))
    else:
        dur = u.get('finished') or u.get('started') or '-'
    commit = f" [dim]{u['git_commit'][:8]}[/dim]" if u.get('git_commit') else ''
    kind = u.get('kind') or 'unit'
    raw_ukey = str(u['unit_key'])
    action_text = _format_unit_action(raw_ukey, str(kind), res_data, lang)
    badge, k_style = _unit_category_meta(raw_ukey, str(kind), lang)
    key_style = f'bold {k_style}' if is_active and 'bold' not in k_style else k_style
    return (
        f"[{k_style}]\\[{badge}][/{k_style}] "
        f"[{key_style}]{action_text}[/{key_style}] "
        f"{st_s} [dim]{dur}[/dim]{commit}"
    )


_STAGE_META = {
    'setup': ('⓪ 前置准备', '0. Origin Setup', 'bold bright_magenta'),
    'convert': ('① 转译阶段', '1. F2C Convert', 'bold bright_cyan'),
    'build': ('② 编译阶段', '2. C++ Build', 'bold bright_blue'),
    'runtime': ('③ 运行验证阶段', '3. Runtime Test', 'bold bright_yellow'),
}


def _attach_wf_node(
    parent_branch: Tree,
    wf_node: dict[str, Any],
    *,
    active_keys: set[str],
    lang: str,
    depth: int,
) -> None:
    w_style = _wf_layer_style(depth)
    label = f'[{w_style}]{_translate_wf_label(str(wf_node["workflow_id"]), lang)}[/{w_style}]'
    node = parent_branch.add(label)
    child_depth = min(3, depth + 1)

    for entry in wf_node.get('entries') or ():
        if entry.get('type') == 'unit':
            u = entry['unit']
            is_act = u.get('status') in ('running', '', None) and u['unit_key'] in active_keys
            leaf = node.add(
                _format_unit_leaf(u, is_active=is_act, lang=lang)
            )
            for child_wf in entry.get('children') or ():
                _attach_wf_node(leaf, child_wf, active_keys=active_keys, lang=lang, depth=child_depth)
        else:
            _attach_wf_node(
                node,
                entry['workflow'],
                active_keys=active_keys,
                lang=lang,
                depth=child_depth,
            )


def _build_workflow_tree(
    units: list[dict[str, Any]],
    *,
    active_keys: set[str],
    lang: str,
    corpora: dict[str, dict[str, Any]] | None = None,
) -> Tree:
    """Render structured tree from :func:`projection.build_workflow_tree_data`."""
    root_label = '工作流执行树' if lang == 'zh' else 'Workflow Tree'
    tree = Tree(f'[bold cyan]{root_label}[/bold cyan]')
    groups = build_workflow_tree_data(units, active_keys=active_keys, corpora=corpora)
    if not groups:
        empty_msg = '(暂无执行单元)' if lang == 'zh' else '(no units recorded)'
        tree.add(f'[dim]{empty_msg}[/dim]')
        return tree

    for grp in groups:
        if grp['is_global']:
            global_label = '全局' if lang == 'zh' else 'Global'
            c_branch = tree.add(f'[bold bright_blue]{global_label}[/bold bright_blue]')
            for wf_node in grp['workflows']:
                _attach_wf_node(c_branch, wf_node, active_keys=active_keys, lang=lang, depth=0)
            continue

        reentry_sfx = (
            ('（重入）' if lang == 'zh' else ' (re-entry)')
            if grp.get('is_reentry')
            else ''
        )
        suffix = f" [dim](total={grp['total']})[/dim]" if grp['total'] is not None else ''
        c_branch = tree.add(
            f"[bold bright_magenta]{grp['corpus']}{reentry_sfx}[/bold bright_magenta]{suffix}"
        )
        for st_grp in grp['stages']:
            zh_lbl, en_lbl, st_style = _STAGE_META[st_grp['stage']]
            s_lbl = zh_lbl if lang == 'zh' else en_lbl
            s_branch = c_branch.add(f'[{st_style}]{s_lbl}[/{st_style}]')
            for wf_node in st_grp['workflows']:
                _attach_wf_node(s_branch, wf_node, active_keys=active_keys, lang=lang, depth=1)
        for wf_node in grp['workflows']:
            _attach_wf_node(c_branch, wf_node, active_keys=active_keys, lang=lang, depth=1)

    return tree


@dataclass(frozen=True)
class _TreeRow:
    """One display line in the selectable flattened workflow tree."""

    row_type: str  # 'corpus' | 'stage' | 'workflow' | 'unit' | 'empty'
    prefix: str
    label_markup: str
    is_active: bool = False
    payload: dict[str, Any] = field(default_factory=dict)


def _flatten_wf_node(
    wf_node: dict[str, Any],
    *,
    indent: str,
    is_last: bool,
    active_keys: set[str],
    lang: str,
    depth: int,
    out: list[_TreeRow],
) -> None:
    branch = '└── ' if is_last else '├── '
    child_indent = indent + ('    ' if is_last else '│   ')
    w_style = _wf_layer_style(depth)
    wf_id = str(wf_node['workflow_id'])
    stats = wf_node.get('stats') or {}
    dur_tag = (
        f" [dim]({_fmt_duration(stats.get('duration_s'))})[/dim]"
        if stats.get('duration_s') is not None
        else ''
    )
    label = f'[{w_style}]{_translate_wf_label(wf_id, lang)}[/{w_style}]{dur_tag}'
    out.append(_TreeRow(
        row_type='workflow',
        prefix=indent + branch,
        label_markup=label,
        payload={
            'workflow_id': wf_id,
            'depth': depth,
            'stats': stats,
        },
    ))

    child_depth = min(3, depth + 1)
    entries = list(wf_node.get('entries') or ())
    for idx, entry in enumerate(entries):
        e_last = idx == len(entries) - 1
        e_branch = '└── ' if e_last else '├── '
        e_indent = child_indent + ('    ' if e_last else '│   ')
        if entry.get('type') == 'unit':
            u = entry['unit']
            is_act = u.get('status') in ('running', '', None) and u['unit_key'] in active_keys
            out.append(_TreeRow(
                row_type='unit',
                prefix=child_indent + e_branch,
                label_markup=_format_unit_leaf(u, is_active=is_act, lang=lang),
                is_active=is_act,
                payload=u,
            ))
            child_wfs = list(entry.get('children') or ())
            for c_idx, child_wf in enumerate(child_wfs):
                _flatten_wf_node(
                    child_wf,
                    indent=e_indent,
                    is_last=(c_idx == len(child_wfs) - 1),
                    active_keys=active_keys,
                    lang=lang,
                    depth=child_depth,
                    out=out,
                )
        else:
            _flatten_wf_node(
                entry['workflow'],
                indent=child_indent,
                is_last=e_last,
                active_keys=active_keys,
                lang=lang,
                depth=child_depth,
                out=out,
            )


def _flatten_workflow_tree(
    units: list[dict[str, Any]],
    *,
    active_keys: set[str],
    lang: str,
    corpora: dict[str, dict[str, Any]] | None = None,
) -> list[_TreeRow]:
    """Flatten :func:`projection.build_workflow_tree_data` into 1-line selectable rows."""
    groups = build_workflow_tree_data(units, active_keys=active_keys, corpora=corpora)
    if not groups:
        empty_msg = '(暂无执行单元)' if lang == 'zh' else '(no units recorded)'
        return [_TreeRow(row_type='empty', prefix='', label_markup=f'[dim]{empty_msg}[/dim]', payload={})]

    rows: list[_TreeRow] = []
    for g_idx, grp in enumerate(groups):
        g_last = g_idx == len(groups) - 1
        g_branch = '└── ' if g_last else '├── '
        g_indent = '    ' if g_last else '│   '
        g_stats = grp.get('stats') or {}
        dur_tag = (
            f" [dim]({_fmt_duration(g_stats.get('duration_s'))})[/dim]"
            if g_stats.get('duration_s') is not None
            else ''
        )
        if grp['is_global']:
            global_label = '全局' if lang == 'zh' else 'Global'
            rows.append(_TreeRow(
                row_type='corpus',
                prefix=g_branch,
                label_markup=f'[bold bright_blue]{global_label}[/bold bright_blue]{dur_tag}',
                payload={
                    'corpus': '',
                    'is_global': True,
                    'is_reentry': False,
                    'total': None,
                    'stats': g_stats,
                },
            ))
            wfs = list(grp.get('workflows') or ())
            for w_idx, wf_node in enumerate(wfs):
                _flatten_wf_node(
                    wf_node,
                    indent=g_indent,
                    is_last=(w_idx == len(wfs) - 1),
                    active_keys=active_keys,
                    lang=lang,
                    depth=0,
                    out=rows,
                )
            continue

        reentry_sfx = (
            ('（重入）' if lang == 'zh' else ' (re-entry)')
            if grp.get('is_reentry')
            else ''
        )
        suffix = f" [dim](total={grp['total']})[/dim]" if grp['total'] is not None else ''
        cname = str(grp.get('corpus') or '')
        rows.append(_TreeRow(
            row_type='corpus',
            prefix=g_branch,
            label_markup=f'[bold bright_magenta]{cname}{reentry_sfx}[/bold bright_magenta]{suffix}{dur_tag}',
            payload={
                'corpus': cname,
                'is_global': False,
                'is_reentry': bool(grp.get('is_reentry')),
                'total': grp.get('total'),
                'stats': g_stats,
                'corpus_info': (corpora or {}).get(cname),
            },
        ))
        stages = list(grp.get('stages') or ())
        other_wfs = list(grp.get('workflows') or ())
        total_children = len(stages) + len(other_wfs)
        child_pos = 0
        for st_grp in stages:
            s_last = child_pos == total_children - 1
            child_pos += 1
            s_branch = g_indent + ('└── ' if s_last else '├── ')
            s_indent = g_indent + ('    ' if s_last else '│   ')
            zh_lbl, en_lbl, st_style = _STAGE_META[st_grp['stage']]
            s_lbl = zh_lbl if lang == 'zh' else en_lbl
            s_stats = st_grp.get('stats') or {}
            s_dur = (
                f" [dim]({_fmt_duration(s_stats.get('duration_s'))})[/dim]"
                if s_stats.get('duration_s') is not None
                else ''
            )
            rows.append(_TreeRow(
                row_type='stage',
                prefix=s_branch,
                label_markup=f'[{st_style}]{s_lbl}[/{st_style}]{s_dur}',
                payload={
                    'corpus': cname,
                    'stage': st_grp['stage'],
                    'stats': s_stats,
                },
            ))
            s_wfs = list(st_grp.get('workflows') or ())
            for w_idx, wf_node in enumerate(s_wfs):
                _flatten_wf_node(
                    wf_node,
                    indent=s_indent,
                    is_last=(w_idx == len(s_wfs) - 1),
                    active_keys=active_keys,
                    lang=lang,
                    depth=1,
                    out=rows,
                )
        for wf_node in other_wfs:
            o_last = child_pos == total_children - 1
            child_pos += 1
            _flatten_wf_node(
                wf_node,
                indent=g_indent,
                is_last=o_last,
                active_keys=active_keys,
                lang=lang,
                depth=1,
                out=rows,
            )
    return rows


def _render_selectable_tree_grid(
    rows: list[_TreeRow],
    *,
    cursor: int,
    start: int = 0,
    end: int | None = None,
    highlight: bool = True,
) -> Table:
    """Render 1-line-per-row selectable tree grid with full-width cursor highlight."""
    grid = Table.grid(expand=True, padding=0)
    grid.add_column(ratio=1, no_wrap=True, overflow='ellipsis')
    sliced = rows[start:end]
    for idx, row in enumerate(sliced, start=start):
        selected = highlight and idx == cursor
        marker = ('▶ ', 'bold bright_yellow') if selected else ('  ', '')
        line = Text.assemble(marker, (row.prefix, 'dim'))
        line.append_text(Text.from_markup(row.label_markup))
        grid.add_row(line, style='on grey23' if selected else '')
    return grid


def _fmt_kv_value(val: Any, *, max_len: int = 140) -> str:
    if isinstance(val, list):
        shown = ', '.join(str(x) for x in val[:6])
        if len(val) > 6:
            shown += f' ... (+{len(val) - 6})'
        val_s = shown
    elif isinstance(val, dict):
        val_s = ', '.join(f'{k}={v}' for k, v in list(val.items())[:6])
    else:
        val_s = str(val)
    return val_s[:max_len] + ('...' if len(val_s) > max_len else '')


def _render_hover_panel(
    item: dict[str, Any] | None,
    *,
    lang: str,
) -> Panel:
    """Render event-specific hover/detail inspector for the selected item."""
    zh = lang == 'zh'
    title = '详细信息 (Hover)' if zh else 'Detail Inspector (Hover)'
    if not item or not item.get('kind'):
        msg = (
            '使用 j/k 或 ↑↓ 上下移动光标查看模块用时与详细事件信息；按 i 收起/展开'
            if zh
            else 'Use j/k or arrows to inspect duration and event-specific metadata; press i to toggle'
        )
        return Panel(Text(msg, style='dim'), title=title, box=box.ROUNDED, border_style='bright_cyan')

    kind = str(item['kind'])
    data = item.get('data') or {}
    lines = Text()

    def _add_pair(k_zh: str, k_en: str, val: Any, *, style: str = 'white') -> None:
        if val is None or val == '':
            return
        if lines.plain and not lines.plain.endswith('\n'):
            lines.append('\n')
        lines.append((k_zh if zh else k_en) + ': ', style='bold cyan')
        lines.append(str(val), style=style)

    def _add_stats_block(stats: dict[str, Any]) -> None:
        if not stats:
            return
        _add_pair('用时', 'Duration', _fmt_duration(stats.get('duration_s')), style='bold bright_green')
        u_sum = stats.get('unit_duration_s')
        if u_sum is not None and u_sum != stats.get('duration_s'):
            _add_pair('单元累计', 'Unit sum', _fmt_duration(u_sum), style='green')
        _add_pair('单元数', 'Units', stats.get('unit_count'), style='bright_white')
        if stats.get('tool_calls_count'):
            _add_pair('工具调用', 'Tool calls', stats['tool_calls_count'], style='yellow')
        started = stats.get('started') or '-'
        finished = stats.get('finished') or ('进行中' if zh else 'running')
        _add_pair('时间窗', 'Window', f'{started} -> {finished}', style='dim')
        sc = stats.get('status_counts') or {}
        if sc:
            sc_txt = ', '.join(f'{_STATUS_ZH.get(k, k) if zh else k}:{v}' for k, v in sc.items())
            _add_pair('状态分布', 'Statuses', sc_txt, style='white')
        cost = stats.get('total_cost_usd')
        in_tok = stats.get('input_tokens')
        out_tok = stats.get('output_tokens')
        if cost is not None:
            _add_pair('费用', 'Cost', f'${cost:.4f}', style='bright_magenta')
        if in_tok is not None or out_tok is not None:
            _add_pair('Tokens', 'Tokens', f'in={in_tok or 0} / out={out_tok or 0}', style='bright_blue')

    if kind == 'corpus':
        is_global = bool(data.get('is_global'))
        cname = ('全局队列' if zh else 'Global Queue') if is_global else str(data.get('corpus') or '-')
        if data.get('is_reentry'):
            cname += '（重入）' if zh else ' (re-entry)'
        badge = '语料段' if zh else 'Corpus'
        _add_pair('类型', 'Type', badge, style='bold bright_magenta')
        _add_pair('名称', 'Name', cname, style='bold white')
        _add_stats_block(data.get('stats') or {})
        c_info = data.get('corpus_info')
        if isinstance(c_info, dict) and c_info.get('total'):
            tot = int(c_info['total'])
            prog = c_info.get('progress') or {}
            _add_pair(
                '进度',
                'Progress',
                f"total={tot}  F2C={prog.get('convert', 0)}/{tot}  "
                f"C++={prog.get('build', 0)}/{tot}  Runtime={prog.get('runtime', 0)}/{tot}",
                style='bright_cyan',
            )
    elif kind == 'stage':
        st_key = str(data.get('stage') or '')
        zh_lbl, en_lbl, st_style = _STAGE_META.get(st_key, (st_key, st_key, 'bold cyan'))
        _add_pair('类型', 'Type', '执行阶段' if zh else 'Stage', style=st_style)
        _add_pair('阶段', 'Stage', zh_lbl if zh else en_lbl, style=st_style)
        _add_pair('语料', 'Corpus', data.get('corpus') or '-', style='bright_magenta')
        _add_stats_block(data.get('stats') or {})
    elif kind == 'workflow':
        wf_id = str(data.get('workflow_id') or '-')
        _add_pair('类型', 'Type', '工作流' if zh else 'Workflow', style='bold bright_yellow')
        _add_pair('名称', 'Name', _translate_wf_label(wf_id, lang), style='bold white')
        _add_stats_block(data.get('stats') or {})
        wf_disp = wf_id if zh else _translate_wf_label(wf_id, 'en')
        if wf_disp != _translate_wf_label(wf_id, lang):
            _add_pair('ID', 'ID', wf_disp, style='dim')
    elif kind == 'tool_call':
        tname = str(data.get('tool_name') or '-')
        _add_pair('工具', 'Tool', tname, style=_tool_name_style(tname))
        _add_pair('后端', 'Backend', data.get('backend') or '-', style='bright_cyan')
        _add_pair('时间', 'Time', data.get('ts') or '-', style='dim')
        _add_pair('Call ID', 'Call ID', data.get('tool_call_id') or '-', style='dim')
        _add_pair('所属单元', 'Unit', data.get('unit_key') or '-', style=_unit_category_style(str(data.get('unit_key') or ''), ''))
        wf_raw = str(data.get('workflow_id') or '')
        wf_shown = wf_raw if (zh or not wf_raw) else _translate_wf_label(wf_raw, 'en')
        _add_pair('工作流', 'Workflow', wf_shown or '-', style='bright_blue')
        detail = data.get('detail') if isinstance(data.get('detail'), dict) else {}
        inp = detail.get('input')
        if isinstance(inp, dict) and inp:
            for k, v in list(inp.items())[:5]:
                _add_pair(f'参数[{k}]', f'Arg[{k}]', _fmt_kv_value(v, max_len=200), style='white')
        elif inp is not None:
            _add_pair('输入参数', 'Input', _fmt_kv_value(inp, max_len=240), style='white')
        else:
            _add_pair('摘要', 'Summary', data.get('summary') or '-', style='white')
        meta_extras = [f'{k}={detail[k]}' for k in ('duration_ms', 'status', 'exit_code', 'is_error', 'error') if k in detail]
        if meta_extras:
            _add_pair('附加信息', 'Meta', '  '.join(meta_extras), style='yellow')
    elif kind == 'unit':
        raw_ukey = str(data.get('unit_key') or '-')
        ukind = str(data.get('kind') or 'unit')
        res_data = data.get('result') if isinstance(data.get('result'), dict) else {}
        status = str(data.get('status') or '')
        outcome = str(data.get('outcome') or '')
        is_act = status in ('running', '')
        dur_s = data.get('elapsed_s') if is_act and data.get('elapsed_s') is not None else data.get('duration_s')
        badge, k_style = _unit_category_meta(raw_ukey, ukind, lang)
        st_disp = _STATUS_ZH.get(status, status) if zh else (status or 'running')

        _add_pair('事件', 'Event', f'[{badge}] {_format_unit_action(raw_ukey, ukind, res_data, lang)}', style=f'bold {k_style}')
        _add_pair('状态', 'Status', st_disp, style=_status_style(status, is_active=is_act))
        if outcome and outcome != status:
            _add_pair('结果', 'Outcome', outcome, style='yellow')
        _add_pair('用时', 'Duration', _fmt_duration(dur_s), style='bold bright_green')
        _add_pair('尝试', 'Attempt', data.get('attempt', 1), style='white')
        _add_pair('开始', 'Started', data.get('started') or '-', style='dim')
        _add_pair('结束', 'Finished', data.get('finished') or ('运行中' if zh else 'running'), style='dim')
        if data.get('git_commit'):
            _add_pair('Commit', 'Commit', str(data['git_commit'])[:12], style='bright_cyan')
        _add_pair('单元Key', 'UnitKey', raw_ukey, style='dim')

        # Event-type-specific details
        kl = ukind.lower()
        shown_keys: set[str] = set()
        if kl in ('et_agent', 'tdd_agent_fix') or raw_ukey.startswith(('fix:et_agent:', 'tdd:fix:')):
            usage = data.get('agent_usage') if isinstance(data.get('agent_usage'), dict) else {}
            hb = data.get('heartbeat') if isinstance(data.get('heartbeat'), dict) else {}
            backend = res_data.get('agent') or res_data.get('backend') or usage.get('backend')
            _add_pair('Agent', 'Agent', backend or '-', style='bright_magenta')
            _add_pair('工具调用', 'Tools', data.get('tool_calls_count', 0), style='yellow')
            if usage:
                cost = usage.get('total_cost_usd')
                cost_s = f'${cost:.4f}' if isinstance(cost, (int, float)) else '-'
                tok_s = f"in={usage.get('input_tokens') or 0} out={usage.get('output_tokens') or 0} cache={usage.get('cache_read_input_tokens') or 0}"
                _add_pair('消耗', 'Usage', f'{cost_s} ({tok_s})', style='bright_blue')
            if hb:
                _add_pair('心跳', 'Heartbeat', f"last={hb.get('last_tool_call') or '-'} lines={hb.get('output_lines', 0)} @ {hb.get('ts', '')}", style='dim')
            shown_keys.update({'agent', 'backend'})
        elif kl == 'et_commit_gap' or raw_ukey.startswith('fix:commit_gap:'):
            cases = res_data.get('gap_cases') or res_data.get('cases') or res_data.get('test_files')
            _add_pair('提炼案例', 'Gap cases', _fmt_kv_value(cases) if cases else '-', style='bright_yellow')
            if res_data.get('reason'):
                _add_pair('说明', 'Reason', _fmt_kv_value(res_data['reason']), style='white')
            shown_keys.update({'gap_cases', 'cases', 'test_files', 'reason'})
        elif kl == 'tdd_commit_src' or raw_ukey.startswith('tdd:commit_src:'):
            files = res_data.get('files') or res_data.get('changed_files')
            _add_pair('修改文件', 'Files', _fmt_kv_value(files) if files else '-', style='bright_green')
            if res_data.get('reason'):
                _add_pair('说明', 'Reason', _fmt_kv_value(res_data['reason']), style='white')
            shown_keys.update({'files', 'changed_files', 'reason'})
        elif kl in ('u_convert_candidates', 'reconvert_candidates') or raw_ukey.startswith(('edd:convert:', 'fix:reconvert:')):
            _add_pair('通过', 'Pass', res_data.get('n_pass', res_data.get('passed')), style='green')
            _add_pair('总数', 'Total', res_data.get('n_total', res_data.get('total')), style='white')
            _add_pair('失败', 'Fail', res_data.get('n_fail', res_data.get('failed')), style='red')
            if res_data.get('failed_stems'):
                _add_pair('失败文件', 'Failed stems', _fmt_kv_value(res_data['failed_stems']), style='yellow')
            shown_keys.update({'n_pass', 'passed', 'n_total', 'total', 'n_fail', 'failed', 'failed_stems'})
        elif 'stem_build' in kl or 'sweep_build' in kl or 'baseline_build' in kl or 'bisect' in kl or 'bench' in kl:
            if res_data.get('n_total') is not None:
                _add_pair('通过/总数', 'Pass/Total', f"{res_data.get('n_pass', 0)}/{res_data.get('n_total')}", style='bright_cyan')
            _add_pair('配置', 'Config', _fmt_kv_value(res_data.get('config') or res_data.get('configs')) if (res_data.get('config') or res_data.get('configs')) else None, style='white')
            _add_pair('当前文件', 'Stem', res_data.get('latest_key') or res_data.get('stem'), style='yellow')
            if res_data.get('failed') or res_data.get('bad_stems'):
                _add_pair('异常项', 'Failed', _fmt_kv_value(res_data.get('failed') or res_data.get('bad_stems')), style='red')
            shown_keys.update({'n_pass', 'n_total', 'config', 'configs', 'latest_key', 'stem', 'failed', 'bad_stems'})
        elif 'regression' in kl or 'tdd_' in kl or raw_ukey.startswith(('fix:regression:', 'tdd:regression:')):
            if res_data.get('n_total') is not None:
                _add_pair('回归通过', 'Regression', f"{res_data.get('n_pass', 0)}/{res_data.get('n_total')}", style='bright_green')
            if res_data.get('test') or res_data.get('tests'):
                _add_pair('用例', 'Test', _fmt_kv_value(res_data.get('test') or res_data.get('tests')), style='white')
            if res_data.get('failed_tests') or res_data.get('reason'):
                _add_pair('详情', 'Detail', _fmt_kv_value(res_data.get('failed_tests') or res_data.get('reason')), style='yellow')
            shown_keys.update({'n_pass', 'n_total', 'test', 'tests', 'failed_tests', 'reason'})
        elif kl == 'stage_gate' or raw_ukey.startswith('edd:stage_pass:'):
            _add_pair('门禁阶段', 'Gate stage', res_data.get('stage') or data.get('stage'), style='bright_green')
            if res_data.get('n_total') is not None:
                _add_pair('计数', 'Counts', f"{res_data.get('n_pass', 0)}/{res_data.get('n_total')}", style='white')
            shown_keys.update({'stage', 'n_pass', 'n_total'})
        elif kl in ('wf_enter', 'wf_exit', 'control_signal') or raw_ukey.startswith(('wf:', 'control:')):
            _add_pair('工作流类型', 'WF type', res_data.get('workflow_type'), style='bright_cyan')
            _add_pair('动作', 'Action', res_data.get('action'), style='yellow')
            _add_pair('原因', 'Reason', res_data.get('reason'), style='white')
            _add_pair('目标', 'Target', res_data.get('target') or data.get('corpus'), style='white')
            shown_keys.update({'workflow_type', 'action', 'reason', 'target'})
        elif kl == 'fix_begin' or raw_ukey.startswith(('fix:begin:', 'guard:')):
            _add_pair('目标Stem', 'Stem', res_data.get('stem'), style='white')
            _add_pair('Todo', 'Todo', res_data.get('todo_id'), style='bright_cyan')
            _add_pair('说明', 'Reason', res_data.get('reason'), style='yellow')
            shown_keys.update({'stem', 'todo_id', 'reason'})

        extra_items = [
            (k, v) for k, v in res_data.items()
            if k not in shown_keys and v is not None and v != '' and v != [] and v != {}
        ]
        if extra_items:
            extra_txt = ', '.join(f'{k}={_fmt_kv_value(v, max_len=80)}' for k, v in extra_items[:4])
            _add_pair('附加字段', 'Payload', extra_txt, style='dim')

    return Panel(lines, title=title, box=box.ROUNDED, border_style='bright_cyan')


def _page_range_label(offset: int, shown: int, total: int, lang: str) -> str:
    if total == 0 or shown == 0:
        return '0/0' if lang == 'en' else '0/0 条'
    start = offset + 1
    end = offset + shown
    return f'{start}-{end}/{total}'


def _render_header_panel(snapshot: dict[str, Any]) -> tuple[Panel, int]:
    header = Text()
    header.append('ALForce Watch  ', style='bold cyan')
    header.append(f"({snapshot['collected_at']})  ", style='dim')
    header.append(snapshot['db_path'], style='white')
    if not snapshot['db_exists']:
        header.append('  [state.db not found]', style='bold yellow')

    stop = snapshot.get('stop_requested')
    rows = 3
    if stop:
        rows = 4
        header.append('\n')
        active = snapshot.get('active_units') or []
        waiting = ''
        if active:
            u0 = active[0]
            waiting = (
                f" — waiting for {u0['unit_key']}"
                f" (elapsed {_fmt_duration(u0.get('elapsed_s'))})"
            )
        reason = f" [{stop['reason']}]" if stop.get('reason') else ''
        header.append(
            f"STOP REQUESTED at {stop['ts']}{reason}{waiting}",
            style='bold white on red',
        )
    return Panel(header, border_style='red' if stop else 'cyan'), rows


def _merge_tree_units(
    snapshot: dict[str, Any],
    *,
    include_active: bool,
) -> tuple[list[dict[str, Any]], set[str]]:
    active = snapshot.get('active_units') or []
    recent = snapshot.get('recent_units') or []
    active_keys = {u['unit_key'] for u in active}
    if include_active:
        seen_keys: set[tuple[Any, ...]] = set()
        merged_units: list[dict[str, Any]] = []
        for u in active + recent:
            uid = u.get('id')
            k: tuple[Any, ...] = (
                ('id', int(uid))
                if uid is not None
                else ('key', u['unit_key'], int(u.get('attempt', 1)), str(u.get('started') or ''))
            )
            if k not in seen_keys:
                seen_keys.add(k)
                merged_units.append(u)
    else:
        merged_units = recent
    return merged_units, active_keys


def _render_units_panel(
    snapshot: dict[str, Any],
    st: WatchState,
    *,
    focused: bool,
    highlight_cursor: bool = False,
) -> Panel:
    lang = st.lang
    recent = snapshot.get('recent_units') or []
    merged_units, active_keys = _merge_tree_units(snapshot, include_active=(st.unit_offset == 0))

    units_total = int(snapshot.get('units_total', len(merged_units)))
    u_rng = _page_range_label(st.unit_offset, len(recent), units_total, lang)
    base_title = (
        f'工作流与执行历史 [{u_rng}]' if lang == 'zh'
        else f'Workflow Tree & Units [{u_rng}]'
    )
    title = f'[bold black on bright_yellow] ▶ {base_title} [/bold black on bright_yellow]' if focused else base_title
    if highlight_cursor:
        rows = _flatten_workflow_tree(
            merged_units,
            active_keys=active_keys,
            lang=lang,
            corpora=snapshot.get('corpora'),
        )
        cur = max(0, min(max(0, len(rows) - 1), st.unit_cursor))
        body: Any = _render_selectable_tree_grid(rows, cursor=cur, highlight=True)
    else:
        body = _build_workflow_tree(
            merged_units,
            active_keys=active_keys,
            lang=lang,
            corpora=snapshot.get('corpora'),
        )
    return Panel(
        body,
        title=title,
        box=box.DOUBLE if focused else box.ROUNDED,
        border_style='bright_yellow' if focused else 'cyan',
    )


def _render_progress_panel(snapshot: dict[str, Any], lang: str) -> Panel:
    prog_lines = Text()
    hb = snapshot.get('latest_heartbeat')
    if hb:
        hb_state = hb.get('state')
        in_flight = hb.get('in_flight_tool')
        if lang == 'zh':
            st_extra = ''
            if hb_state:
                st_lbl = f"工具中({in_flight})" if hb_state == 'running_tool' and in_flight else (
                    '等待模型' if hb_state == 'waiting_model' else str(hb_state)
                )
                st_extra = (
                    f"  状态={st_lbl}"
                    f"  静默={_fmt_duration(hb.get('idle_s'))}"
                    f"  工具数={hb.get('tool_calls', 0)}"
                )
            prog_lines.append('心跳: ', style='bold')
            prog_lines.append(
                f"{hb['ts']}  耗时={_fmt_duration(hb.get('elapsed_s'))}{st_extra}"
                f"  最近工具={hb.get('last_tool_call') or '-'}"
                f"  行数={hb.get('output_lines', 0)}"
                f"  字节={hb.get('output_bytes', 0)}\n"
            )
        else:
            st_extra = ''
            if hb_state:
                st_lbl = f"{hb_state}({in_flight})" if in_flight else str(hb_state)
                st_extra = (
                    f"  state={st_lbl}"
                    f"  idle={_fmt_duration(hb.get('idle_s'))}"
                    f"  tools={hb.get('tool_calls', 0)}"
                )
            prog_lines.append('Heartbeat: ', style='bold')
            prog_lines.append(
                f"{hb['ts']}  elapsed={_fmt_duration(hb.get('elapsed_s'))}{st_extra}"
                f"  last_tool={hb.get('last_tool_call') or '-'}"
                f"  lines={hb.get('output_lines', 0)}"
                f"  bytes={hb.get('output_bytes', 0)}\n"
            )
    else:
        prog_lines.append('心跳: ' if lang == 'zh' else 'Heartbeat: ', style='bold')
        prog_lines.append('(无)\n' if lang == 'zh' else '(none)\n', style='dim')

    if usage := snapshot.get('latest_agent_usage'):
        prog_lines.append(_usage_text(usage, lang) + '\n', style='cyan')

    bp = snapshot.get('build_progress')
    if bp:
        lbl = f" ({bp['label']})" if bp.get('label') else ''
        prog_lines.append(('构建' if lang == 'zh' else 'Build') + f'{lbl}: ', style='bold blue')
        prog_lines.append(
            f"[{bp['current']}/{bp['total']}] ({bp['pct']:.1f}%)  {bp['line']}\n"
        )

    tp = snapshot.get('test_progress') or {}
    if tp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(tp['counts'].items()))
        lat = tp.get('latest') or {}
        if lang == 'zh':
            prog_lines.append('测试: ', style='bold magenta')
            prog_lines.append(
                f"共{tp['total']} ({parts})"
                f"  最新={lat.get('test', '-')} [{lat.get('status', '-')}]\n"
            )
        else:
            prog_lines.append('Tests: ', style='bold magenta')
            prog_lines.append(
                f"total={tp['total']} ({parts})"
                f"  latest={lat.get('test', '-')} [{lat.get('status', '-')}]\n"
            )

    bnp = snapshot.get('bench_progress') or {}
    if bnp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(bnp['counts'].items()))
        lat = bnp.get('latest') or {}
        if lang == 'zh':
            prog_lines.append('基准: ', style='bold green')
            prog_lines.append(
                f"共{bnp['total']} ({parts})"
                f"  最新={lat.get('case_id', '-')} [{lat.get('status', '-')}]\n"
            )
        else:
            prog_lines.append('Bench: ', style='bold green')
            prog_lines.append(
                f"total={bnp['total']} ({parts})"
                f"  latest={lat.get('case_id', '-')} [{lat.get('status', '-')}]\n"
            )

    prog_title = '实时进度' if lang == 'zh' else 'Live Progress'
    return Panel(prog_lines, title=prog_title, border_style='blue')


def _build_scrollbar_text(offset: int, visible: int, total: int, height: int) -> Text:
    """Build a fixed-height vertical scrollbar column ('█' thumb on '░' track)."""
    h = max(1, int(height))
    bar = Text()
    if total <= 0 or visible >= total:
        for i in range(h):
            if i:
                bar.append('\n')
            bar.append(' │', style='dim')
        return bar

    thumb_h = max(1, min(h, round(h * max(1, visible) / total)))
    max_off = max(1, total - max(1, visible))
    clamped = min(max_off, max(0, offset))
    thumb_top = round((h - thumb_h) * clamped / max_off)
    for i in range(h):
        if i:
            bar.append('\n')
        if thumb_top <= i < thumb_top + thumb_h:
            bar.append(' █', style='bold bright_yellow')
        else:
            bar.append(' ░', style='dim')
    return bar


def _with_scrollbar(
    content: Any,
    *,
    offset: int,
    visible: int,
    total: int,
    height: int,
) -> Table:
    """Place a vertical scrollbar on the right edge of *content*."""
    grid = Table.grid(expand=True, padding=0)
    grid.add_column(ratio=1)
    grid.add_column(width=2, no_wrap=True)
    grid.add_row(content, _build_scrollbar_text(offset, visible, total, height))
    return grid


def _render_scrolled_panel(
    renderable: Any,
    *,
    width: int,
    viewport_h: int,
    offset: int,
    title_prefix: str,
    lang: str,
) -> tuple[Panel, int, int]:
    """Render *renderable* into a line-sliced focused Panel with a right-side scrollbar."""
    buf = io.StringIO()
    vcons = Console(
        file=buf,
        width=max(36, width - 6),
        force_terminal=True,
        color_system='256',
    )
    vcons.print(renderable)
    all_lines = buf.getvalue().splitlines()
    total_lines = len(all_lines)
    clamped_off = _clamp_offset(offset, total_lines, viewport_h)
    visible = all_lines[clamped_off:clamped_off + viewport_h]
    sliced = Text.from_ansi('\n'.join(visible))
    rng = _page_range_label(clamped_off, len(visible), total_lines, lang)
    title = f'[bold black on bright_yellow] ▶ {title_prefix} [{rng}] [/bold black on bright_yellow]'
    body = _with_scrollbar(
        sliced,
        offset=clamped_off,
        visible=len(visible),
        total=total_lines,
        height=viewport_h,
    )
    panel = Panel(
        body,
        title=title,
        box=box.DOUBLE,
        border_style='bright_yellow',
    )
    return panel, total_lines, clamped_off


def _render_tools_renderable(
    snapshot: dict[str, Any],
    st: WatchState,
    *,
    focused: bool,
    scrollbar_height: int | None = None,
) -> Any:
    lang = st.lang
    tool_calls = snapshot.get('recent_tool_calls') or []
    tools_total = int(snapshot.get('tool_calls_total', len(tool_calls)))
    t_rng = _page_range_label(st.tool_offset, len(tool_calls), tools_total, lang)
    base_title = (
        f'工具调用历史 [{t_rng}]' if lang == 'zh'
        else f'Agent Tool Calls [{t_rng}]'
    )
    tools_table = Table(
        title=None if focused else base_title,
        expand=True,
        box=box.SIMPLE if focused else box.ROUNDED,
    )
    if lang == 'zh':
        tools_table.add_column('时间', style='dim', no_wrap=True)
        tools_table.add_column('单元', no_wrap=True)
        tools_table.add_column('工具', no_wrap=True)
        tools_table.add_column('详情')
    else:
        tools_table.add_column('Time', style='dim', no_wrap=True)
        tools_table.add_column('Unit', no_wrap=True)
        tools_table.add_column('Tool', no_wrap=True)
        tools_table.add_column('Detail')
    if tool_calls:
        st.tool_rows_total = len(tool_calls)
        cur_tool = max(0, min(len(tool_calls) - 1, st.tool_cursor))
        for idx, tc in enumerate(tool_calls):
            ukey = str(tc.get('unit_key') or '-')
            tname = str(tc.get('tool_name') or '-')
            selected = focused and idx == cur_tool
            ts_cell: Any = (
                Text.assemble(('▶ ', 'bold bright_yellow'), (tc['ts'], 'dim'))
                if selected
                else (Text.assemble(('  ', ''), (tc['ts'], 'dim')) if focused else tc['ts'])
            )
            tools_table.add_row(
                ts_cell,
                Text(_format_unit_key_display(ukey), style=_unit_category_style(ukey, '')),
                Text(tname, style=_tool_name_style(tname)),
                tc.get('summary') or '',
                style='on grey23' if selected else None,
            )
    else:
        st.tool_rows_total = 0
        tools_table.add_row('-', '-', '(暂无工具调用)' if lang == 'zh' else '(no tool calls yet)', '')

    if focused:
        title = f'[bold black on bright_yellow] ▶ {base_title} [/bold black on bright_yellow]'
        body: Any = tools_table
        if scrollbar_height is not None:
            body = _with_scrollbar(
                tools_table,
                offset=st.tool_offset,
                visible=len(tool_calls),
                total=tools_total,
                height=scrollbar_height,
            )
        return Panel(body, title=title, box=box.DOUBLE, border_style='bright_yellow')
    return tools_table


@dataclass(frozen=True)
class _StageBar:
    completed: int
    total: int
    color: str

    def __rich_console__(self, console, options):
        width = options.max_width
        filled = width * self.completed // self.total if self.total else 0
        yield Text.assemble(('━' * filled, self.color), ('┄' * (width - filled), 'dim'))


def _render_corpus_table(snapshot: dict[str, Any], lang: str) -> Table:
    zh = lang == 'zh'
    table = Table(title='语料汇总' if zh else 'Corpus Summary', expand=True,
                  show_header=False, box=box.ROUNDED, border_style='dim')
    table.add_column(style='bold', no_wrap=True)
    table.add_column(ratio=1)
    table.add_column(justify='right', no_wrap=True)
    table.add_column(justify='right', no_wrap=True)
    labels = (
        ('convert', 'F2C问题排查进度' if zh else 'F2C translation', 'bright_cyan'),
        ('build', 'cpp编译问题排查进度' if zh else 'C++ compilation', 'bright_blue'),
        ('runtime', '运行问题排查进度' if zh else 'Runtime', 'bright_green'),
    )
    corpora = snapshot.get('corpora') or {}
    for name, info in sorted(corpora.items()) or [('', {})]:
        total = info.get('total', 0)
        if name:
            table.add_row(Text(name, style='bold bright_white'), '', '', '')
        for key, label, color in labels:
            passed = info.get('progress', {}).get(key, 0)
            bar = _StageBar(passed, total, color)
            table.add_row(label, bar, f'{passed}/{total}' if total else '—',
                          f'{passed / total:.1%}' if total else ('暂无数据' if zh else 'No data'))
        table.add_section()
    return table


def _render_footer(st: WatchState) -> Text:
    lang = st.lang
    tabs = (
        [('page', '0:整页'), ('units', '1:工作流树'), ('tools', '2:工具历史')]
        if lang == 'zh'
        else [('page', '0:Overview'), ('units', '1:Workflow Tree'), ('tools', '2:Tool Calls')]
    )
    parts: list[str] = []
    for key_id, lbl in tabs:
        if st.focus == key_id:
            parts.append(f'[bold black on bright_yellow] ▶ {lbl} [/bold black on bright_yellow]')
        else:
            parts.append(f'[dim]  {lbl}  [/dim]')
    tab_bar = ' '.join(parts)
    if lang == 'zh':
        keys = '[dim]j/k/↑↓:移动选中  u/d/PgUp/PgDn:翻页  g/G:首尾  i:详情栏  Tab/0/1/2:切页签  l:English  q:退出[/dim]'
    else:
        keys = '[dim]j/k/Arrows:Move/Select  u/d/PgUp/PgDn:Page  g/G:Top/End  i:Inspector  Tab/0/1/2:Tab  l:中文  q:Quit[/dim]'
    return Text.from_markup(f'{tab_bar}\n{keys}')


def build_dashboard(
    snapshot: dict[str, Any],
    *,
    state: WatchState | None = None,
) -> Group:
    """Build a Rich renderable dashboard from *snapshot*."""
    st = state or WatchState()
    lang = st.lang
    header_panel, _ = _render_header_panel(snapshot)
    renderables: list[Any] = [
        header_panel,
        _render_units_panel(snapshot, st, focused=False),
        _render_progress_panel(snapshot, lang),
        _render_tools_renderable(snapshot, st, focused=False),
        _render_corpus_table(snapshot, lang),
        _render_footer(st),
    ]
    return Group(*renderables)


def _selected_hover_item(
    snapshot: dict[str, Any],
    state: WatchState,
    tree_rows: list[_TreeRow] | None = None,
) -> dict[str, Any] | None:
    if state.focus == 'tools':
        tool_calls = snapshot.get('recent_tool_calls') or []
        if not tool_calls:
            return None
        cur = max(0, min(len(tool_calls) - 1, state.tool_cursor))
        state.tool_cursor = cur
        return {'kind': 'tool_call', 'data': tool_calls[cur]}
    rows = tree_rows
    if rows is None:
        merged_units, active_keys = _merge_tree_units(snapshot, include_active=True)
        rows = _flatten_workflow_tree(
            merged_units,
            active_keys=active_keys,
            lang=state.lang,
            corpora=snapshot.get('corpora'),
        )
    if not rows or rows[0].row_type == 'empty':
        return None
    cur = max(0, min(len(rows) - 1, state.unit_cursor))
    state.unit_cursor = cur
    chosen = rows[cur]
    return {'kind': chosen.row_type, 'data': chosen.payload}


def build_interactive_layout(
    snapshot: dict[str, Any],
    *,
    state: WatchState,
    width: int,
    height: int,
) -> Layout:
    """Build a fixed-screen Layout so footer, hover inspector, and active focus never clip."""
    header_panel, header_rows = _render_header_panel(snapshot)
    footer_rows = 2
    hover_width = max(34, min(52, width * 36 // 100)) if (state.show_detail and width >= 72) else 0
    main_width = max(36, width - hover_width) if hover_width > 0 else width
    main_height = max(6, height - header_rows - footer_rows)
    viewport_h = max(3, main_height - 2)
    state.viewport_height = viewport_h

    selected_item: dict[str, Any] | None = None
    if state.focus == 'page':
        merged_units, active_keys = _merge_tree_units(snapshot, include_active=(state.unit_offset == 0))
        tree_rows = _flatten_workflow_tree(
            merged_units,
            active_keys=active_keys,
            lang=state.lang,
            corpora=snapshot.get('corpora'),
        )
        state.tree_total_lines = 0 if (len(tree_rows) == 1 and tree_rows[0].row_type == 'empty') else len(tree_rows)
        state.tree_line_start = 1
        selected_item = _selected_hover_item(snapshot, state, tree_rows)

        body_group = Group(
            _render_units_panel(snapshot, state, focused=False, highlight_cursor=True),
            _render_progress_panel(snapshot, state.lang),
            _render_tools_renderable(snapshot, state, focused=False),
            _render_corpus_table(snapshot, state.lang),
        )
        title_prefix = '整页总览' if state.lang == 'zh' else 'Overview'
        main_renderable, total_lines, clamped_off = _render_scrolled_panel(
            body_group,
            width=main_width,
            viewport_h=viewport_h,
            offset=state.page_offset,
            title_prefix=title_prefix,
            lang=state.lang,
        )
        state.page_total_lines = total_lines
        state.page_offset = clamped_off
    elif state.focus == 'units':
        merged_units, active_keys = _merge_tree_units(snapshot, include_active=True)
        tree_rows = _flatten_workflow_tree(
            merged_units,
            active_keys=active_keys,
            lang=state.lang,
            corpora=snapshot.get('corpora'),
        )
        total_lines = len(tree_rows)
        state.tree_total_lines = 0 if (total_lines == 1 and tree_rows[0].row_type == 'empty') else total_lines
        state.tree_line_start = 0
        selected_item = _selected_hover_item(snapshot, state, tree_rows)

        cur = max(0, min(max(0, total_lines - 1), state.unit_cursor))
        state.unit_cursor = cur
        clamped_off = _clamp_offset(state.unit_offset, total_lines, viewport_h)
        state.unit_offset = clamped_off

        vis_end = min(total_lines, clamped_off + viewport_h)
        grid = _render_selectable_tree_grid(
            tree_rows,
            cursor=cur,
            start=clamped_off,
            end=vis_end,
            highlight=state.tree_total_lines > 0,
        )
        title_prefix = '工作流与执行历史' if state.lang == 'zh' else 'Workflow Tree & Units'
        rng = _page_range_label(clamped_off, max(0, vis_end - clamped_off), total_lines, state.lang)
        title = f'[bold black on bright_yellow] ▶ {title_prefix} [{rng}] [/bold black on bright_yellow]'
        body = _with_scrollbar(
            grid,
            offset=clamped_off,
            visible=max(0, vis_end - clamped_off),
            total=total_lines,
            height=viewport_h,
        )
        main_renderable = Panel(body, title=title, box=box.DOUBLE, border_style='bright_yellow')
    else:
        main_renderable = _render_tools_renderable(
            snapshot,
            state,
            focused=True,
            scrollbar_height=viewport_h,
        )
        selected_item = _selected_hover_item(snapshot, state)

    layout = Layout()
    if hover_width > 0:
        hover_panel = _render_hover_panel(selected_item, lang=state.lang)
        body_layout = Layout(name='body')
        body_layout.split_row(
            Layout(main_renderable, name='main', ratio=1),
            Layout(hover_panel, name='hover', size=hover_width),
        )
        layout.split_column(
            Layout(header_panel, name='header', size=header_rows),
            body_layout,
            Layout(_render_footer(state), name='footer', size=footer_rows),
        )
    else:
        layout.split_column(
            Layout(header_panel, name='header', size=header_rows),
            Layout(main_renderable, name='main', ratio=1),
            Layout(_render_footer(state), name='footer', size=footer_rows),
        )
    return layout


def run_status(
    db_path: Path | str | None = None,
    *,
    corpus: str | None = None,
    as_json: bool = False,
    stream: TextIO | None = None,
) -> int:
    """Print a one-shot status snapshot (plain text or JSON) and return 0."""
    out = sys.stdout if stream is None else stream
    snap = collect_snapshot(db_path, corpus=corpus)
    if as_json:
        out.write(format_snapshot_json(snap))
    else:
        out.write(render_status_text(snap))
    out.flush()
    return 0


def _read_key_nonblocking(fd: int, timeout_s: float) -> str | None:
    """Read one key or ANSI escape sequence from *fd* within *timeout_s*."""
    import os
    ready, _, _ = select.select([fd], [], [], timeout_s)
    if not ready:
        return None
    raw = os.read(fd, 1)
    if not raw:
        return None
    ch = raw.decode('utf-8', errors='ignore')
    if ch != '\x1b':
        return ch
    seq = ch
    for _ in range(6):
        r2, _, _ = select.select([fd], [], [], 0.05)
        if not r2:
            break
        nxt_raw = os.read(fd, 1)
        if not nxt_raw:
            break
        nxt = nxt_raw.decode('utf-8', errors='ignore')
        seq += nxt
        if len(seq) >= 3 and (nxt.isalpha() or nxt == '~'):
            break
    return seq


def _adaptive_limits(cons: Console, unit_limit: int | None, tool_limit: int | None) -> tuple[int, int]:
    """Fit visible rows cleanly within the terminal height when limits aren't pinned."""
    height = getattr(getattr(cons, 'size', None), 'height', 40) or 40
    avail = max(6, height - 18)
    u_lim = unit_limit if unit_limit is not None else max(3, min(12, avail // 2))
    t_lim = tool_limit if tool_limit is not None else max(3, min(12, avail - u_lim))
    return max(1, int(u_lim)), max(1, int(t_lim))


def run_watch(
    db_path: Path | str | None = None,
    *,
    corpus: str | None = None,
    interval: float = 1.0,
    once: bool = False,
    console: Console | None = None,
    lang: str = 'zh',
    unit_limit: int | None = None,
    tool_limit: int | None = None,
) -> int:
    """Run the Rich Live watch dashboard (or render one frame with ``once=True``)."""
    refresh_s = max(0.1, float(interval))
    cons = Console() if console is None else console
    u_lim, t_lim = _adaptive_limits(cons, unit_limit, tool_limit)
    state = WatchState(
        lang='en' if lang == 'en' else 'zh',
        unit_limit=u_lim,
        tool_limit=t_lim,
    )
    use_tty = False

    def _fetch() -> dict[str, Any]:
        req_units = state.unit_limit
        req_unit_offset = state.unit_offset
        if use_tty:
            h = getattr(getattr(cons, 'size', None), 'height', 40) or 40
            if state.focus == 'units':
                req_units = max(2000, state.unit_limit)
                req_unit_offset = 0
            elif state.focus == 'tools' and tool_limit is None:
                state.tool_limit = max(6, h - 10)
            elif state.focus == 'page':
                state.unit_limit = u_lim
                state.tool_limit = t_lim
                req_units = state.unit_limit
        return collect_snapshot(
            db_path,
            corpus=corpus,
            recent_units=req_units,
            recent_tools=state.tool_limit,
            unit_offset=req_unit_offset,
            tool_offset=state.tool_offset,
        )

    if once:
        snap = _fetch()
        cons.print(build_dashboard(snap, state=state))
        return 0

    use_tty = False
    fd = -1
    old_termios = None
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            import termios
            import tty
            fd = sys.stdin.fileno()
            old_termios = termios.tcgetattr(fd)
            tty.setcbreak(fd)
            new_mode = termios.tcgetattr(fd)
            new_mode[3] &= ~(termios.ECHO | termios.ICANON)
            termios.tcsetattr(fd, termios.TCSADRAIN, new_mode)
            use_tty = True
    except Exception:
        use_tty = False

    def _render_frame(s_snap: dict[str, Any]) -> Any:
        if use_tty:
            sz = getattr(cons, 'size', None)
            w = getattr(sz, 'width', 120) or 120
            h = getattr(sz, 'height', 40) or 40
            return build_interactive_layout(s_snap, state=state, width=w, height=h)
        return build_dashboard(s_snap, state=state)

    try:
        snap = _fetch()
        with Live(
            _render_frame(snap),
            console=cons,
            screen=use_tty,
            auto_refresh=False,
        ) as live:
            live.refresh()
            while True:
                if use_tty:
                    key = _read_key_nonblocking(fd, refresh_s)
                    if key is not None:
                        should_quit = apply_watch_key(
                            state,
                            key,
                            units_total=int(snap.get('units_total', 0)),
                            tools_total=int(snap.get('tool_calls_total', 0)),
                            page_total=state.page_total_lines,
                            viewport_height=state.viewport_height,
                        )
                        if should_quit:
                            break
                        # Drain any queued burst keys before redrawing once
                        while True:
                            extra = _read_key_nonblocking(fd, 0.0)
                            if extra is None:
                                break
                            if apply_watch_key(
                                state,
                                extra,
                                units_total=int(snap.get('units_total', 0)),
                                tools_total=int(snap.get('tool_calls_total', 0)),
                                page_total=state.page_total_lines,
                                viewport_height=state.viewport_height,
                            ):
                                should_quit = True
                                break
                        if should_quit:
                            break
                else:
                    time.sleep(refresh_s)
                snap = _fetch()
                live.update(_render_frame(snap), refresh=True)
    except KeyboardInterrupt:
        log.raw('')
    finally:
        if use_tty and old_termios is not None:
            import termios
            termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
    return 0
