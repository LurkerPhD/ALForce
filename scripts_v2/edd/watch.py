"""Presentation layer (Textual TUI dashboard & plain-text status) for ``state.db``.

Strictly presentation only — all SQL queries and tree grouping live in
:mod:`edd.projection`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, TextIO

from rich.markup import escape as _markup_escape
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import DataTable, Static, TabbedContent, TabPane, Tree

from .projection import build_workflow_tree_data, collect_snapshot, format_snapshot_json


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


def _fmt_usage_cost(record: dict[str, Any], lang: str) -> str:
    """Format CNY/USD estimate with model and tier label for zh/en display."""
    tier = record.get('pricing_tier')
    model_lbl = str(record.get('pricing_label') or '')
    if lang == 'zh':
        cost_cny = record.get('total_cost_cny')
        if isinstance(cost_cny, (int, float)):
            tier_lbl = '峰时' if tier == 'peak' else ('谷时' if tier == 'off_peak' else '')
            parts = [p for p in (model_lbl, tier_lbl) if p]
            sfx = f" ({' '.join(parts)})" if parts else ''
            return f'¥{cost_cny:.4f}{sfx}'
        cost_usd = record.get('total_cost_usd')
        return f'${cost_usd:.4f}' if isinstance(cost_usd, (int, float)) else '—'
    cost_usd = record.get('total_cost_usd')
    if not isinstance(cost_usd, (int, float)):
        return '—'
    tier_lbl = 'peak' if tier == 'peak' else ('off-peak' if tier == 'off_peak' else '')
    parts = [p for p in (model_lbl, tier_lbl) if p]
    sfx = f" ({' '.join(parts)})" if parts else ''
    return f'${cost_usd:.4f}{sfx}'


def _usage_text(report: dict[str, Any], lang: str) -> str:
    def tokens(key: str) -> str:
        value = report.get(key)
        return f'{value:,}' if value is not None else '—'

    amount = _fmt_usage_cost(report, lang)
    elapsed = _fmt_duration(report.get('duration_s'))
    client = str(report.get('client') or report.get('backend') or '—')
    model = str(report.get('model') or '').strip()
    effort = str(report.get('effort') or '').strip()
    spec = '/'.join(x for x in (model, effort) if x)
    who = f'{client} ({spec})' if spec else client
    source = f"{report['ts']}  {who}  {elapsed}"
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
        lines.append('  (none)')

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
        lines.append('\nCorpora:')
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

    issues = snapshot.get('issues') or {}
    if issues.get('total', 0) > 0:
        lines.append(
            f"\nIssues: total={issues.get('total', 0)} active={issues.get('active', 0)}"
            f" (open={issues.get('open', 0)} in_progress={issues.get('in_progress', 0)}"
            f" reproduced={issues.get('reproduced', 0)} fixed={issues.get('fixed', 0)}"
            f" wontfix={issues.get('wontfix', 0)})"
        )
        for item in (issues.get('active_items') or [])[:5]:
            corpus_txt = f" corpus={item['corpus']}" if item.get('corpus') else ''
            metric_txt = f" [{item['metric']}]" if item.get('metric') else ''
            lines.append(
                f"  - #{item['id']} [{item['severity']}/{item['category']}/{item['status']}]"
                f"{corpus_txt} {item['title']}{metric_txt}"
            )

    return '\n'.join(lines) + '\n'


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
    if 'code_review' in k or uk.startswith('tdd:codereview:'):
        return ('Agent审查' if lang == 'zh' else 'Agent-Review', 'bold bright_magenta')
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


_BISECT_OUTCOME_META = {
    'PASS': ('通过', 'PASS', 'green'),
    'SPLIT': ('拆分', 'SPLIT', 'bold yellow'),
    'NEEDS_FIX': ('需修复', 'NEEDS_FIX', 'bold red'),
    'FALLBACK': ('回退Fortran', 'FALLBACK', 'magenta'),
    'TIMEOUT_RETRY': ('超时重试', 'RETRY', 'yellow'),
    'GLOBAL_FAIL': ('全局失败', 'GLOBAL_FAIL', 'bold red'),
    'FALSE_CLEAN': ('伪通过', 'FALSE_CLEAN', 'bold red'),
}


def _fmt_slice_range(data: dict[str, Any]) -> str:
    lo = data.get('slice_start')
    hi = data.get('slice_end')
    tot = data.get('layer_total')
    if lo is None or tot is None:
        return ''
    try:
        lo_i = int(lo)
        tot_i = int(tot)
        hi_i = int(hi) if hi is not None else lo_i
    except (TypeError, ValueError):
        return ''
    if lo_i <= 0 or tot_i <= 0:
        return ''
    return f'{lo_i}/{tot_i}' if lo_i == hi_i else f'{lo_i}-{hi_i}/{tot_i}'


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
        slice_txt = _fmt_slice_range(res_data)
        if slice_txt:
            raw_layer = res_data.get('cur_layer')
            if raw_layer is None:
                raw_layer = res_data.get('layer')
            layer_tag = f' L{raw_layer}' if raw_layer is not None else ''
            stems = res_data.get('batch') if isinstance(res_data.get('batch'), list) else []
            if len(stems) == 1:
                stem_info = _stem_short(str(stems[0]))
            elif stems:
                stem_info = f'{len(stems)}个文件' if zh else f'{len(stems)} stems'
            elif res_data.get('batch_size'):
                cnt = res_data['batch_size']
                stem_info = f'{cnt}个文件' if zh else f'{cnt} stems'
            else:
                stem_info = ''
            info_sfx = f' ({stem_info})' if stem_info else ''
            if res_data.get('is_retest'):
                return (
                    f'复验批次 #{seq}{layer_tag} [{slice_txt}]{info_sfx}'
                    if zh
                    else f'Retest batch #{seq}{layer_tag} [{slice_txt}]{info_sfx}'
                )
            depth = res_data.get('split_depth')
            depth_tag = (
                (f' 第{depth}层' if zh else f' D{depth}')
                if depth is not None
                else ''
            )
            return (
                f'二分批次构建 #{seq}{layer_tag}{depth_tag} [{slice_txt}]{info_sfx}'
                if zh
                else f'Bisect batch build #{seq}{layer_tag}{depth_tag} [{slice_txt}]{info_sfx}'
            )
        return f'二分批次构建 #{seq}' if zh else f'Bisect batch build #{seq}'
    if k == 'u_bisect_batch_bench_classify' or unit_key.startswith('bisect:batch_bench:'):
        seq = parts[3] if len(parts) >= 4 else ''
        base = f'二分批次运行判别 #{seq}' if zh else f'Bisect batch bench #{seq}'
        outcome = str(res_data.get('outcome') or '')
        if outcome:
            o_zh, o_en, _ = _BISECT_OUTCOME_META.get(outcome, (outcome, outcome, 'yellow'))
            return f"{base} {o_zh if zh else o_en}"
        return base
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
    if k == 'tdd_code_review' or unit_key.startswith('tdd:codereview:'):
        return (f'代码审查 {eid}' if zh else f'Code review: {eid}').strip()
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
    hb = u.get('heartbeat') if isinstance(u.get('heartbeat'), dict) else {}
    eff_data = {**hb, **res_data}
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
    action_text = _markup_escape(_format_unit_action(raw_ukey, str(kind), eff_data, lang))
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


def _merge_tree_units(
    snapshot: dict[str, Any],
    *,
    include_active: bool,
) -> tuple[list[dict[str, Any]], set[str]]:
    active = snapshot.get('active_units') or []
    recent = snapshot.get('recent_units') or []
    active_keys = {u['unit_key'] for u in active}
    if not include_active:
        return recent, active_keys

    def _dedup_key(u: dict[str, Any]) -> tuple[Any, ...]:
        uid = u.get('id')
        if uid is not None:
            return ('id', int(uid))
        return ('key', u['unit_key'], int(u.get('attempt', 1)), str(u.get('started') or ''))

    active_by_key = {_dedup_key(u): u for u in active}
    seen_keys: set[tuple[Any, ...]] = set()
    merged_units: list[dict[str, Any]] = []
    for u in recent:
        k = _dedup_key(u)
        if k in seen_keys:
            continue
        seen_keys.add(k)
        merged_units.append(active_by_key.get(k, u))
    for u in active:
        k = _dedup_key(u)
        if k not in seen_keys:
            seen_keys.add(k)
            merged_units.append(u)
    return merged_units, active_keys


def _fmt_kv_value(val: Any, *, max_len: int = 160) -> str:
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


def _build_header_text(snapshot: dict[str, Any]) -> Text:
    header = Text()
    header.append('ALForce Watch  ', style='bold cyan')
    header.append(f"({snapshot['collected_at']})  ", style='dim')
    header.append(snapshot['db_path'], style='white')
    if not snapshot['db_exists']:
        header.append('  [state.db not found]', style='bold yellow')

    stop = snapshot.get('stop_requested')
    if stop:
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
    return header


def _build_progress_text(snapshot: dict[str, Any], lang: str) -> Text:
    zh = lang == 'zh'
    prog_lines = Text()
    prog_lines.append('实时进度\n' if zh else 'Live Progress\n', style='bold bright_blue')
    hb = snapshot.get('latest_heartbeat')
    if hb:
        hb_state = hb.get('state')
        in_flight = hb.get('in_flight_tool')
        if zh:
            st_extra = ''
            if hb_state:
                st_lbl = (
                    f'工具中({in_flight})'
                    if hb_state == 'running_tool' and in_flight
                    else ('等待模型' if hb_state == 'waiting_model' else str(hb_state))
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
        prog_lines.append('心跳: ' if zh else 'Heartbeat: ', style='bold')
        prog_lines.append('(无)\n' if zh else '(none)\n', style='dim')

    if usage := snapshot.get('latest_agent_usage'):
        prog_lines.append(_usage_text(usage, lang) + '\n', style='cyan')

    bp = snapshot.get('build_progress')
    if bp:
        lbl = f" ({bp['label']})" if bp.get('label') else ''
        prog_lines.append(('构建' if zh else 'Build') + f'{lbl}: ', style='bold blue')
        prog_lines.append(f"[{bp['current']}/{bp['total']}] ({bp['pct']:.1f}%)  {bp['line']}\n")

    tp = snapshot.get('test_progress') or {}
    if tp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(tp['counts'].items()))
        lat = tp.get('latest') or {}
        if zh:
            prog_lines.append('测试: ', style='bold magenta')
            prog_lines.append(
                f"共{tp['total']} ({parts})  最新={lat.get('test', '-')} [{lat.get('status', '-')}]\n"
            )
        else:
            prog_lines.append('Tests: ', style='bold magenta')
            prog_lines.append(
                f"total={tp['total']} ({parts})  latest={lat.get('test', '-')} [{lat.get('status', '-')}]\n"
            )

    bnp = snapshot.get('bench_progress') or {}
    if bnp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(bnp['counts'].items()))
        lat = bnp.get('latest') or {}
        if zh:
            prog_lines.append('基准: ', style='bold green')
            prog_lines.append(
                f"共{bnp['total']} ({parts})  最新={lat.get('case_id', '-')} [{lat.get('status', '-')}]\n"
            )
        else:
            prog_lines.append('Bench: ', style='bold green')
            prog_lines.append(
                f"total={bnp['total']} ({parts})  latest={lat.get('case_id', '-')} [{lat.get('status', '-')}]\n"
            )

    return prog_lines


def _build_corpus_text(snapshot: dict[str, Any], lang: str, *, bar_width: int = 22) -> Text:
    zh = lang == 'zh'
    out = Text()
    out.append('语料汇总\n' if zh else 'Corpus Summary\n', style='bold bright_white')
    labels = (
        ('convert', 'F2C问题排查进度' if zh else 'F2C translation', 'bright_cyan'),
        ('build', 'cpp编译问题排查进度' if zh else 'C++ compilation', 'bright_blue'),
        ('runtime', '运行问题排查进度' if zh else 'Runtime', 'bright_green'),
    )
    corpora = snapshot.get('corpora') or {}
    entries = sorted(corpora.items()) or [('', {})]
    for idx, (name, info) in enumerate(entries):
        if idx > 0:
            out.append('\n')
        total = int(info.get('total', 0) or 0)
        dep = info.get('dependency_layers') or {}
        if name:
            out.append(f'{name}\n', style='bold bright_white')
        dep_total = int(dep.get('total', total) or 0)
        if dep_total > 0:
            unproc_n = int(dep.get('unprocessed', 0) or 0)
            conv_n = int(dep.get('converted', 0) or 0)
            built_n = int(dep.get('built', 0) or 0)
            tested_n = int(dep.get('tested', 0) or 0)
            if zh:
                out.append(f'  未处理 {unproc_n}', style='dim')
                out.append(f'  通过F2C转换 {conv_n}', style='bold bright_cyan')
                out.append(f'  通过cpp构建 {built_n}', style='bold bright_blue')
                out.append(f'  通过运行测试 {tested_n}', style='bold bright_green')
                out.append(f'  共 {dep_total}\n', style='bold white')
            else:
                out.append(f'  unprocessed {unproc_n}', style='dim')
                out.append(f'  f2c {conv_n}', style='bold bright_cyan')
                out.append(f'  cpp built {built_n}', style='bold bright_blue')
                out.append(f'  tested {tested_n}', style='bold bright_green')
                out.append(f'  total {dep_total}\n', style='bold white')
        for key, label, color in labels:
            passed = int((info.get('progress') or {}).get(key, 0) or 0)
            filled = bar_width * passed // total if total else 0
            cnt_s = f'{passed}/{total}' if total else '—'
            pct_s = f'{passed / total:.1%}' if total else ('暂无数据' if zh else 'No data')
            out.append(f'  {label:<18} ')
            out.append('━' * filled, style=color)
            out.append('┄' * max(0, bar_width - filled), style='dim')
            out.append(f'  {cnt_s:>7}  {pct_s}\n')

    out.append('\n')
    out.append(
        '依赖层 (消费者 -> 生产者)   ' if zh else 'Dependency layers (consumer -> producer)   ',
        style='bold',
    )
    out.append('■ ', style='dim')
    out.append('未处理  ' if zh else 'unprocessed  ')
    out.append('■ ', style='bright_cyan')
    out.append('通过F2C转换  ' if zh else 'f2c converted  ')
    out.append('■ ', style='bright_blue')
    out.append('通过cpp构建  ' if zh else 'cpp built  ')
    out.append('■ ', style='bright_green')
    out.append('通过运行测试' if zh else 'runtime passed')
    return out


_STEM_STATE_STYLE = {
    'unprocessed': 'dim',
    'converted': 'bright_cyan',
    'built': 'bright_blue',
    'tested': 'bright_green',
}
_STEM_STATE_LABEL_ZH = {
    'unprocessed': '未处理',
    'converted': '通过F2C转换',
    'built': '通过cpp构建',
    'tested': '通过运行测试',
}
_STEM_STATE_LABEL_EN = {
    'unprocessed': 'unprocessed',
    'converted': 'f2c converted',
    'built': 'cpp built',
    'tested': 'runtime passed',
}


def _build_hover_text(item: dict[str, Any] | None, *, lang: str) -> Text:
    """Build vertical, event-type-specific hover inspector content."""
    zh = lang == 'zh'
    lines = Text()
    title = '详细信息 (Hover)' if zh else 'Detail Inspector (Hover)'
    lines.append(f'{title}\n', style='bold bright_cyan')

    if not item or not item.get('kind'):
        msg = (
            '使用 j/k、↑↓ 或鼠标点击选中条目，查看模块用时与详细事件信息；按 i 收起/展开'
            if zh
            else 'Use j/k, arrows, or mouse click to inspect duration and event-specific metadata; press i to toggle'
        )
        lines.append(msg, style='dim')
        return lines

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
        cost_usd = stats.get('total_cost_usd')
        cost_cny = stats.get('total_cost_cny')
        in_tok = stats.get('input_tokens')
        out_tok = stats.get('output_tokens')
        cache_tok = stats.get('cache_read_input_tokens')
        if cost_cny is not None or cost_usd is not None:
            _add_pair('费用', 'Cost', _fmt_usage_cost(stats, lang), style='bright_magenta')
        if in_tok is not None or out_tok is not None or cache_tok is not None:
            _add_pair(
                'Tokens',
                'Tokens',
                f'in={in_tok or 0} / out={out_tok or 0} / cache={cache_tok or 0}',
                style='bright_blue',
            )

    kind = str(item['kind'])
    data = item.get('data') or {}

    if kind == 'corpus':
        is_global = bool(data.get('is_global'))
        cname = ('全局队列' if zh else 'Global Queue') if is_global else str(data.get('corpus') or '-')
        if data.get('is_reentry'):
            cname += '（重入）' if zh else ' (re-entry)'
        _add_pair('类型', 'Type', '语料段' if zh else 'Corpus', style='bold bright_magenta')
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
        client = str(data.get('client') or '').strip()
        profile = str(data.get('profile') or '').strip()
        model = str(data.get('model') or '').strip()
        effort = str(data.get('effort') or '').strip()
        if client or profile:
            agent_disp = (
                f'{client} ({profile})'
                if (client and profile and profile != client)
                else (client or profile)
            )
            _add_pair('客户端', 'Client', agent_disp, style='bright_magenta')
        if model:
            _add_pair('模型', 'Model', model, style='bright_cyan')
        if effort:
            _add_pair('Effort', 'Effort', effort, style='cyan')
        _add_pair('时间', 'Time', data.get('ts') or '-', style='dim')
        _add_pair('Call ID', 'Call ID', data.get('tool_call_id') or '-', style='dim')
        _add_pair(
            '所属单元',
            'Unit',
            data.get('unit_key') or '-',
            style=_unit_category_style(str(data.get('unit_key') or ''), ''),
        )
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
        meta_extras = [
            f'{k}={detail[k]}'
            for k in ('duration_ms', 'status', 'exit_code', 'is_error', 'error')
            if k in detail
        ]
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

        kl = ukind.lower()
        shown_keys: set[str] = set()
        if (
            kl in ('et_agent', 'tdd_agent_fix', 'tdd_code_review', 'tdd_repair_test')
            or raw_ukey.startswith(('fix:et_agent:', 'tdd:fix:', 'tdd:codereview:', 'tdd:repair:'))
        ):
            meta = data.get('agent_meta') if isinstance(data.get('agent_meta'), dict) else {}
            usage = data.get('agent_usage') if isinstance(data.get('agent_usage'), dict) else {}
            hb = data.get('heartbeat') if isinstance(data.get('heartbeat'), dict) else {}
            client = str(meta.get('client') or usage.get('client') or '').strip()
            profile = str(
                meta.get('profile') or usage.get('profile') or res_data.get('agent') or ''
            ).strip()
            model = str(meta.get('model') or usage.get('model') or '').strip()
            effort = str(meta.get('effort') or usage.get('effort') or '').strip()
            backend = client or profile or res_data.get('backend') or usage.get('backend')
            agent_disp = (
                f'{client} ({profile})'
                if (client and profile and profile != client)
                else backend
            )
            _add_pair('Agent', 'Agent', agent_disp or '-', style='bright_magenta')
            if model:
                _add_pair('模型', 'Model', model, style='bright_cyan')
            if effort:
                _add_pair('Effort', 'Effort', effort, style='cyan')
            _add_pair('工具调用', 'Tools', data.get('tool_calls_count', 0), style='yellow')
            if usage:
                cost_s = _fmt_usage_cost(usage, lang)
                tok_s = (
                    f"in={usage.get('input_tokens') or 0} "
                    f"out={usage.get('output_tokens') or 0} "
                    f"cache={usage.get('cache_read_input_tokens') or 0}"
                )
                _add_pair('消耗', 'Usage', f'{cost_s} ({tok_s})', style='bright_blue')
            if hb:
                _add_pair(
                    '心跳',
                    'Heartbeat',
                    f"last={hb.get('last_tool_call') or '-'} lines={hb.get('output_lines', 0)} @ {hb.get('ts', '')}",
                    style='dim',
                )
            if kl == 'tdd_code_review' or raw_ukey.startswith('tdd:codereview:'):
                verdict = res_data.get('verdict')
                if verdict:
                    v_style = 'bright_green' if str(verdict).lower() == 'approve' else 'bright_red'
                    _add_pair('审查结论', 'Verdict', verdict, style=v_style)
                if res_data.get('summary'):
                    _add_pair('摘要', 'Summary', _fmt_kv_value(res_data['summary'], max_len=240), style='white')
                if res_data.get('blocking_issues'):
                    _add_pair('阻塞项', 'Blocking', _fmt_kv_value(res_data['blocking_issues'], max_len=240), style='yellow')
                shown_keys.update({'verdict', 'summary', 'blocking_issues'})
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
            hb_data = data.get('heartbeat') if isinstance(data.get('heartbeat'), dict) else {}
            bdata = {**hb_data, **res_data}
            if bdata.get('cur_layer') is not None or bdata.get('layer') is not None:
                lval = bdata.get('cur_layer') if bdata.get('cur_layer') is not None else bdata.get('layer')
                _add_pair('依赖层', 'Layer', f'L{lval}', style='bright_magenta')
            if bdata.get('split_depth') is not None:
                sd = bdata['split_depth']
                _add_pair('二分深度', 'Split depth', f'第{sd}层' if zh else f'D{sd}', style='bright_cyan')
            slice_txt = _fmt_slice_range(bdata)
            if slice_txt:
                _add_pair('切片区间', 'Slice', slice_txt, style='bold bright_yellow')
            if bdata.get('is_retest'):
                _add_pair('复验', 'Retest', '是' if zh else 'Yes', style='bright_green')
            if bdata.get('cur_parent') is not None or bdata.get('parent_seq') is not None:
                pval = bdata.get('cur_parent') if bdata.get('cur_parent') is not None else bdata.get('parent_seq')
                _add_pair('父批次', 'Parent', f'#{pval}', style='cyan')
            if res_data.get('outcome'):
                ov = str(res_data['outcome'])
                _, _, o_style = _BISECT_OUTCOME_META.get(ov, (ov, ov, 'yellow'))
                _add_pair('判定', 'Classify', ov, style=o_style)
            if isinstance(bdata.get('batch'), list) and bdata['batch']:
                _add_pair('批次文件', 'Batch', f"({len(bdata['batch'])}) {_fmt_kv_value(bdata['batch'], max_len=240)}", style='white')
            if res_data.get('n_total') is not None:
                _add_pair('通过/总数', 'Pass/Total', f"{res_data.get('n_pass', 0)}/{res_data.get('n_total')}", style='bright_cyan')
            _add_pair('配置', 'Config', _fmt_kv_value(res_data.get('config') or res_data.get('configs')) if (res_data.get('config') or res_data.get('configs')) else None, style='white')
            _add_pair('当前文件', 'Stem', res_data.get('latest_key') or res_data.get('stem'), style='yellow')
            if res_data.get('failed') or res_data.get('bad_stems'):
                _add_pair('异常项', 'Failed', _fmt_kv_value(res_data.get('failed') or res_data.get('bad_stems')), style='red')
            shown_keys.update({
                'n_pass', 'n_total', 'config', 'configs', 'latest_key', 'stem', 'failed', 'bad_stems',
                'cur_layer', 'layer', 'split_depth', 'slice_start', 'slice_end', 'layer_total',
                'is_retest', 'cur_parent', 'parent_seq', 'outcome', 'batch',
            })
        elif 'regression' in kl or 'tdd_' in kl or raw_ukey.startswith(('fix:regression:', 'tdd:regression:', 'tdd:fullreg:', 'tdd:targeted:')):
            is_reg_test = (
                'regression' in kl
                or kl == 'tdd_targeted_verify'
                or raw_ukey.startswith(('fix:regression:', 'tdd:regression:', 'tdd:fullreg:', 'tdd:targeted:'))
            )
            n_total = res_data.get('n_total')
            if n_total is not None:
                n_pass = res_data.get('n_pass', 0)
                n_fail = res_data.get('n_fail')
                n_skip = res_data.get('n_skip')
                n_cases = res_data.get('n_cases')
                detail_parts: list[str] = []
                if isinstance(n_cases, int) and n_cases > 0 and n_cases != n_total:
                    detail_parts.append(
                        f'{n_cases} 用例' if zh else f"{n_cases} {'case' if n_cases == 1 else 'cases'}"
                    )
                if isinstance(n_fail, int) and n_fail > 0:
                    detail_parts.append(f'失败 {n_fail}' if zh else f'{n_fail} failed')
                if isinstance(n_skip, int) and n_skip > 0:
                    detail_parts.append(f'跳过 {n_skip}' if zh else f'{n_skip} skipped')
                suffix = f" ({', '.join(detail_parts)})" if detail_parts else ''
                reg_style = 'bright_red' if isinstance(n_fail, int) and n_fail > 0 else 'bright_green'
                _add_pair('测试数量', 'Tests run', f'{n_pass}/{n_total}{suffix}', style=reg_style)
            elif is_reg_test:
                _add_pair('测试数量', 'Tests run', '未知' if zh else 'Unknown', style='dim')
            if res_data.get('test') or res_data.get('tests'):
                _add_pair('用例', 'Test', _fmt_kv_value(res_data.get('test') or res_data.get('tests')), style='white')
            if res_data.get('failed_tests') or res_data.get('reason'):
                _add_pair('详情', 'Detail', _fmt_kv_value(res_data.get('failed_tests') or res_data.get('reason')), style='yellow')
            shown_keys.update({'n_pass', 'n_total', 'n_fail', 'n_skip', 'n_cases', 'test', 'tests', 'failed_tests', 'reason'})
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

    elif kind == 'overview_corpus':
        cname = str(data.get('corpus') or '-')
        dep = data.get('dependency_layers') or {}
        layers = dep.get('layers') or []
        _add_pair('类型', 'Type', '语料依赖总览' if zh else 'Corpus Dependency Overview', style='bold bright_magenta')
        _add_pair('语料', 'Corpus', cname, style='bold white')
        _add_pair('图谱来源', 'Graph mode', dep.get('mode') or '-', style='cyan')
        _add_pair('依赖层数', 'Layers', len(layers), style='white')
        _add_pair(
            '状态统计',
            'Counts',
            (
                f"未处理={dep.get('unprocessed', 0)} / 通过F2C={dep.get('converted', 0)} / "
                f"通过C++构建={dep.get('built', 0)} / 通过运行={dep.get('tested', 0)} / 共={dep.get('total', 0)}"
                if zh
                else f"unprocessed={dep.get('unprocessed', 0)} / f2c={dep.get('converted', 0)} / "
                f"built={dep.get('built', 0)} / tested={dep.get('tested', 0)} / total={dep.get('total', 0)}"
            ),
            style='bright_white',
        )
        prog = data.get('progress')
        tot = int(data.get('total') or 0)
        if isinstance(prog, dict) and tot:
            _add_pair(
                '阶段进度',
                'Phase Progress',
                f"F2C {prog.get('convert', 0)}/{tot} | "
                f"C++ {prog.get('build', 0)}/{tot} | "
                f"Run {prog.get('runtime', 0)}/{tot}",
                style='bright_green',
            )

    elif kind == 'dep_layer':
        cname = str(data.get('corpus') or '-')
        lidx = data.get('index', 0)
        tot = int(data.get('total', 0) or 0)
        tested = int(data.get('tested', 0) or 0)
        stems = data.get('stems') or []
        _add_pair('类型', 'Type', '依赖层' if zh else 'Dependency Layer', style='bold bright_cyan')
        _add_pair('语料', 'Corpus', cname, style='bold white')
        _add_pair('层级', 'Layer', f'L{lidx} ({"消费者 -> 生产者" if zh else "consumer -> producer"})', style='bright_white')
        _add_pair('运行通过', 'Runtime passed', f'{tested}/{tot}', style='bright_green' if tested == tot and tot else 'bright_blue')
        _add_pair(
            '阶段分布',
            'Breakdown',
            (
                f"未处理={data.get('unprocessed', 0)} / 通过F2C={data.get('converted', 0)} / "
                f"通过C++构建={data.get('built', 0)} / 通过运行={data.get('tested', 0)}"
                if zh
                else f"unprocessed={data.get('unprocessed', 0)} / f2c={data.get('converted', 0)} / "
                f"built={data.get('built', 0)} / tested={data.get('tested', 0)}"
            ),
            style='white',
        )
        if stems:
            lines.append('\n')
            lines.append(('模块列表:\n' if zh else 'Stems:\n'), style='bold cyan')
            for item in stems[:40]:
                st_cat = str(item.get('state') or 'unprocessed')
                st_style = _STEM_STATE_STYLE.get(st_cat, 'dim')
                st_lbl = (_STEM_STATE_LABEL_ZH if zh else _STEM_STATE_LABEL_EN).get(st_cat, st_cat)
                raw_st = str(item.get('raw_status') or '')
                raw_tag = f' ({raw_st})' if raw_st else ''
                cpp_tag = ' [C++]' if item.get('in_cpp') else ''
                lines.append('  ■ ', style=st_style)
                lines.append(f"{item.get('stem', '-')}", style='white')
                lines.append(f' [{st_lbl}]{raw_tag}', style='dim')
                if cpp_tag:
                    lines.append(cpp_tag, style='cyan')
                lines.append('\n')
            if len(stems) > 40:
                lines.append(
                    f'  ... (+{len(stems) - 40})' if not zh else f'  ... (还有 {len(stems) - 40} 个)',
                    style='dim',
                )

    elif kind == 'dep_stem':
        st_cat = str(data.get('state') or 'unprocessed')
        st_style = _STEM_STATE_STYLE.get(st_cat, 'dim')
        st_lbl = (_STEM_STATE_LABEL_ZH if zh else _STEM_STATE_LABEL_EN).get(st_cat, st_cat)
        _add_pair('类型', 'Type', '依赖图源文件' if zh else 'Dependency Stem', style='bold bright_yellow')
        _add_pair('语料', 'Corpus', data.get('corpus') or '-', style='bold white')
        _add_pair('层级', 'Layer', f"L{data.get('layer_index', 0)}", style='bright_cyan')
        _add_pair('文件', 'Stem', data.get('stem') or '-', style='white')
        _add_pair('当前阶段', 'Stage', st_lbl, style=st_style)
        _add_pair('原始状态', 'Raw status', data.get('raw_status') or '-', style='white')
        _add_pair('当前C++侧', 'In C++ side', ('是' if zh else 'Yes') if data.get('in_cpp') else ('否' if zh else 'No'), style='cyan' if data.get('in_cpp') else 'dim')

    return lines


def _collect_collapsed_keys(node: Any, out: set[str]) -> None:
    if (
        isinstance(node.data, dict)
        and '_node_key' in node.data
        and getattr(node, 'allow_expand', True)
        and bool(node.children)
        and not node.is_expanded
    ):
        out.add(str(node.data['_node_key']))
    for child in node.children:
        _collect_collapsed_keys(child, out)


def _collect_expanded_keys(node: Any, out: set[str]) -> None:
    if (
        isinstance(node.data, dict)
        and '_node_key' in node.data
        and getattr(node, 'allow_expand', True)
        and bool(node.children)
        and node.is_expanded
    ):
        out.add(str(node.data['_node_key']))
    for child in node.children:
        _collect_expanded_keys(child, out)


def _overview_row_budget(tree: Tree[dict[str, Any]], *, max_width: int | None = None) -> tuple[int, int]:
    """Return `(avail_width, indent_cols)` for `#overview-tree` square wrapping."""
    if max_width is not None and max_width > 0:
        avail = int(max_width)
    elif tree.is_mounted and int(tree.scrollable_content_region.width) > 0:
        avail = int(tree.scrollable_content_region.width)
    elif tree.is_mounted and int(tree.size.width) > 0:
        avail = int(tree.size.width)
    else:
        avail = 76
    return max(24, avail), 8


def _append_stem_squares(target: Text, stems: list[dict[str, Any]]) -> None:
    """Append space-separated colored `■` glyphs for a slice of *stems*."""
    for s_idx, item in enumerate(stems):
        if s_idx > 0:
            target.append(' ')
        st_cat = str(item.get('state') or 'unprocessed')
        target.append('■', style=_STEM_STATE_STYLE.get(st_cat, 'dim'))


def _populate_overview_layers_tree(
    tree: Tree[dict[str, Any]],
    snapshot: dict[str, Any],
    *,
    lang: str,
    max_width: int | None = None,
) -> None:
    """Populate Tab 0 dependency-layer overview matching progress.html."""
    zh = lang == 'zh'
    avail_width, indent_cols = _overview_row_budget(tree, max_width=max_width)
    had_nodes = bool(tree.root.children)
    prev_key = (
        tree.cursor_node.data.get('_node_key')
        if tree.cursor_node is not None and isinstance(tree.cursor_node.data, dict)
        else None
    )
    prev_scroll_y = float(tree.scroll_y) if tree.is_mounted else 0.0
    collapsed: set[str] = set()
    expanded: set[str] = set()
    _collect_collapsed_keys(tree.root, collapsed)
    _collect_expanded_keys(tree.root, expanded)

    tree.clear()
    tree.root.label = Text.from_markup(
        f"[bold cyan]{'语料依赖层总览' if zh else 'Dependency Layers Overview'}[/bold cyan]"
    )

    corpora = snapshot.get('corpora') or {}
    rendered_any = False
    for cname, info in sorted(corpora.items()):
        dep = info.get('dependency_layers') or {}
        layers = dep.get('layers') or []
        if not layers:
            continue
        rendered_any = True
        tot = int(dep.get('total', 0) or 0)
        unp = int(dep.get('unprocessed', 0) or 0)
        cnv = int(dep.get('converted', 0) or 0)
        blt = int(dep.get('built', 0) or 0)
        tst = int(dep.get('tested', 0) or 0)

        c_lbl = Text()
        c_lbl.append(cname, style='bold bright_magenta')
        if zh:
            c_lbl.append(f'  未处理 {unp}', style='dim')
            c_lbl.append(f'  F2C {cnv}', style='bright_cyan')
            c_lbl.append(f'  C++构建 {blt}', style='bright_blue')
            c_lbl.append(f'  运行通过 {tst}', style='bright_green')
            c_lbl.append(f'  共 {tot}', style='white')
        else:
            c_lbl.append(f'  unprocessed {unp}', style='dim')
            c_lbl.append(f'  f2c {cnv}', style='bright_cyan')
            c_lbl.append(f'  built {blt}', style='bright_blue')
            c_lbl.append(f'  tested {tst}', style='bright_green')
            c_lbl.append(f'  total {tot}', style='white')

        c_key = f'ov:corpus:{cname}'
        c_node = tree.root.add(
            c_lbl,
            data={
                '_node_key': c_key,
                'kind': 'overview_corpus',
                'data': {
                    'corpus': cname,
                    'total': info.get('total', tot),
                    'progress': info.get('progress'),
                    'dependency_layers': dep,
                },
            },
            expand=(c_key in expanded),
        )

        for layer in layers:
            lidx = int(layer.get('index', 0))
            ltot = int(layer.get('total', 0))
            ltst = int(layer.get('tested', 0))
            stems = layer.get('stems') or []

            l_hdr = Text()
            l_hdr.append(f'L{lidx}', style='bold bright_white')
            l_hdr.append(
                f' ({ltot} 文件, {ltst}/{ltot} 运行通过)' if zh else f' ({ltot} stems, {ltst}/{ltot} passed)',
                style='dim',
            )
            inline_budget = avail_width - indent_cols - l_hdr.cell_len - 2
            squares_cells = (2 * len(stems) - 1) if stems else 0
            fits_inline = not stems or squares_cells <= inline_budget

            l_lbl = l_hdr.copy()
            if stems and fits_inline:
                l_lbl.append('  ')
                _append_stem_squares(l_lbl, stems)

            layer_data = {
                'corpus': cname,
                'index': lidx,
                'total': ltot,
                'unprocessed': int(layer.get('unprocessed', 0)),
                'converted': int(layer.get('converted', 0)),
                'built': int(layer.get('built', 0)),
                'tested': ltst,
                'stems': stems,
            }
            l_key = f'ov:layer:{cname}:{lidx}'
            l_node = c_node.add(
                l_lbl,
                data={
                    '_node_key': l_key,
                    'kind': 'dep_layer',
                    'data': layer_data,
                },
                expand=(l_key in expanded),
            )
            if stems and not fits_inline:
                row_budget = max(10, avail_width - indent_cols - 4)
                per_row = max(1, (row_budget + 1) // 2)
                for row_idx, start in enumerate(range(0, len(stems), per_row)):
                    chunk = stems[start : start + per_row]
                    row_lbl = Text('  ')
                    _append_stem_squares(row_lbl, chunk)
                    c_node.add_leaf(
                        row_lbl,
                        data={
                            '_node_key': f'ov:layer:{cname}:{lidx}:row:{row_idx}',
                            'kind': 'dep_layer',
                            'data': layer_data,
                        },
                    )

            for item in stems:
                sname = str(item.get('stem') or '')
                st_cat = str(item.get('state') or 'unprocessed')
                st_lbl = (_STEM_STATE_LABEL_ZH if zh else _STEM_STATE_LABEL_EN).get(st_cat, st_cat)
                raw_st = str(item.get('raw_status') or '')
                s_lbl = Text()
                s_lbl.append('■ ', style=_STEM_STATE_STYLE.get(st_cat, 'dim'))
                s_lbl.append(sname, style='white')
                s_lbl.append(f' [{st_lbl}]', style=_STEM_STATE_STYLE.get(st_cat, 'dim'))
                if raw_st:
                    s_lbl.append(f' ({raw_st})', style='dim')
                if item.get('in_cpp'):
                    s_lbl.append(' [C++]', style='cyan')
                l_node.add_leaf(
                    s_lbl,
                    data={
                        '_node_key': f'ov:stem:{cname}:{lidx}:{sname}',
                        'kind': 'dep_stem',
                        'data': {
                            'corpus': cname,
                            'layer_index': lidx,
                            **item,
                        },
                    },
                )

    if not rendered_any:
        empty_msg = '(暂无语料依赖层)' if zh else '(no corpus dependency layers yet)'
        tree.root.add_leaf(
            Text.from_markup(f'[dim]{empty_msg}[/dim]'),
            data={'_node_key': 'ov:empty', 'kind': None, 'data': {}},
        )

    tree._build()
    if had_nodes and prev_key:
        target = _find_node_by_key(tree.root, prev_key)
        restored = target is not None
        if target is None and tree.root.children:
            target = tree.root.children[0]
        if target is not None:
            tree.move_cursor(target, animate=False)
        if restored and tree.is_mounted:
            tree.scroll_to(y=prev_scroll_y, animate=False)
            tree.call_after_refresh(tree.scroll_to, y=prev_scroll_y, animate=False)
    elif tree.root.children:
        tree.move_cursor(tree.root.children[0], animate=False)


def _find_node_by_key(node: Any, target_key: str) -> Any | None:
    if isinstance(node.data, dict) and node.data.get('_node_key') == target_key:
        return node
    for child in node.children:
        found = _find_node_by_key(child, target_key)
        if found is not None:
            return found
    return None


def _last_expanded_node(node: Any) -> Any | None:
    if not node.children:
        return node
    if node.is_expanded:
        return _last_expanded_node(node.children[-1])
    return node


def _populate_workflow_tree(
    tree: Tree[dict[str, Any]],
    snapshot: dict[str, Any],
    *,
    lang: str,
) -> None:
    """Populate a Textual ``Tree`` from projection data while keeping state."""
    merged_units, active_keys = _merge_tree_units(snapshot, include_active=True)
    corpora = snapshot.get('corpora')
    groups = build_workflow_tree_data(
        merged_units,
        active_keys=active_keys,
        corpora=corpora,
    )

    had_nodes = bool(tree.root.children)
    prev_key = (
        tree.cursor_node.data.get('_node_key')
        if tree.cursor_node is not None and isinstance(tree.cursor_node.data, dict)
        else None
    )
    prev_last = _last_expanded_node(tree.root.children[-1]) if had_nodes else None
    prev_last_key = (
        prev_last.data.get('_node_key')
        if prev_last is not None and isinstance(prev_last.data, dict)
        else None
    )
    prev_scroll_y = float(tree.scroll_y) if tree.is_mounted else 0.0
    max_scroll_y = float(tree.max_scroll_y) if tree.is_mounted else 0.0
    was_near_bottom = (
        (not tree.is_mounted)
        or (max_scroll_y <= 0.0)
        or (prev_scroll_y >= max_scroll_y - 1.5)
    )
    follow_latest = (not had_nodes) or (prev_key == prev_last_key and was_near_bottom)
    collapsed: set[str] = set()
    _collect_collapsed_keys(tree.root, collapsed)

    tree.clear()
    tree.root.label = Text.from_markup(
        f"[bold cyan]{'工作流执行树' if lang == 'zh' else 'Workflow Tree'}[/bold cyan]"
    )

    if not groups:
        empty_msg = '(暂无执行单元)' if lang == 'zh' else '(no units recorded)'
        tree.root.add_leaf(
            Text.from_markup(f'[dim]{empty_msg}[/dim]'),
            data={'_node_key': 'empty', 'kind': None, 'data': {}},
        )
        return

    def _add_entries(
        parent_node: Any,
        entries: list[dict[str, Any]],
        *,
        wf_id: str,
        wf_key: str,
        depth: int,
    ) -> None:
        child_depth = min(3, depth + 1)
        for idx, entry in enumerate(entries):
            if entry.get('type') == 'unit':
                u = entry['unit']
                is_act = u.get('status') in ('running', '', None) and u['unit_key'] in active_keys
                uid = u.get('id')
                u_key = (
                    f'unit:{uid}'
                    if uid is not None
                    else f'unit:{wf_id}:{idx}:{u["unit_key"]}:{u.get("attempt", 1)}'
                )
                u_payload = {
                    '_node_key': u_key,
                    'kind': 'unit',
                    'data': u,
                }
                u_label = Text.from_markup(_format_unit_leaf(u, is_active=is_act, lang=lang))
                children_wfs = list(entry.get('children') or ())
                child_entries = list(entry.get('entries') or ())
                if children_wfs or child_entries:
                    u_node = parent_node.add(
                        u_label,
                        data=u_payload,
                        expand=(u_key not in collapsed),
                    )
                    for c_wf in children_wfs:
                        _add_wf(u_node, c_wf, depth=child_depth, key_prefix=u_key)
                    if child_entries:
                        _add_entries(
                            u_node,
                            child_entries,
                            wf_id=wf_id,
                            wf_key=u_key,
                            depth=depth,
                        )
                else:
                    parent_node.add_leaf(u_label, data=u_payload)
            else:
                _add_wf(
                    parent_node,
                    entry['workflow'],
                    depth=child_depth,
                    key_prefix=f'{wf_key}/{idx}',
                )

    def _add_wf(
        parent_node: Any,
        wf_node: dict[str, Any],
        *,
        depth: int,
        key_prefix: str,
    ) -> None:
        wf_id = str(wf_node['workflow_id'])
        wf_key = f'{key_prefix}/wf:{wf_id}'
        stats = wf_node.get('stats') or {}
        dur_tag = (
            f" [dim]({_fmt_duration(stats.get('duration_s'))})[/dim]"
            if stats.get('duration_s') is not None
            else ''
        )
        w_style = _wf_layer_style(depth)
        wf_label = Text.from_markup(
            f'[{w_style}]{_translate_wf_label(wf_id, lang)}[/{w_style}]{dur_tag}'
        )
        branch = parent_node.add(
            wf_label,
            data={
                '_node_key': wf_key,
                'kind': 'workflow',
                'data': {'workflow_id': wf_id, 'depth': depth, 'stats': stats},
            },
            expand=(wf_key not in collapsed),
        )
        _add_entries(
            branch,
            list(wf_node.get('entries') or ()),
            wf_id=wf_id,
            wf_key=wf_key,
            depth=depth,
        )

    for g_idx, grp in enumerate(groups):
        g_stats = grp.get('stats') or {}
        dur_tag = (
            f" [dim]({_fmt_duration(g_stats.get('duration_s'))})[/dim]"
            if g_stats.get('duration_s') is not None
            else ''
        )
        if grp['is_global']:
            g_key = f'corpus:{g_idx}:global'
            g_lbl = Text.from_markup(
                f"[bold bright_blue]{'全局' if lang == 'zh' else 'Global'}[/bold bright_blue]{dur_tag}"
            )
            c_node = tree.root.add(
                g_lbl,
                data={
                    '_node_key': g_key,
                    'kind': 'corpus',
                    'data': {
                        'corpus': '',
                        'is_global': True,
                        'is_reentry': False,
                        'total': None,
                        'stats': g_stats,
                    },
                },
                expand=(g_key not in collapsed),
            )
            for wf_node in grp['workflows']:
                _add_wf(c_node, wf_node, depth=0, key_prefix=g_key)
            continue

        cname = str(grp.get('corpus') or '')
        reentry_sfx = (
            ('（重入）' if lang == 'zh' else ' (re-entry)')
            if grp.get('is_reentry')
            else ''
        )
        suffix = f" [dim](total={grp['total']})[/dim]" if grp['total'] is not None else ''
        g_key = f'corpus:{g_idx}:{cname}'
        c_lbl = Text.from_markup(
            f'[bold bright_magenta]{cname}{reentry_sfx}[/bold bright_magenta]{suffix}{dur_tag}'
        )
        c_node = tree.root.add(
            c_lbl,
            data={
                '_node_key': g_key,
                'kind': 'corpus',
                'data': {
                    'corpus': cname,
                    'is_global': False,
                    'is_reentry': bool(grp.get('is_reentry')),
                    'total': grp.get('total'),
                    'stats': g_stats,
                    'corpus_info': (corpora or {}).get(cname),
                },
            },
            expand=(g_key not in collapsed),
        )
        for s_idx, st_grp in enumerate(grp['stages']):
            st_name = str(st_grp['stage'])
            zh_lbl, en_lbl, st_style = _STAGE_META[st_name]
            s_lbl = zh_lbl if lang == 'zh' else en_lbl
            s_stats = st_grp.get('stats') or {}
            s_dur = (
                f" [dim]({_fmt_duration(s_stats.get('duration_s'))})[/dim]"
                if s_stats.get('duration_s') is not None
                else ''
            )
            s_key = f'{g_key}/stage:{s_idx}:{st_name}'
            s_node = c_node.add(
                Text.from_markup(f'[{st_style}]{s_lbl}[/{st_style}]{s_dur}'),
                data={
                    '_node_key': s_key,
                    'kind': 'stage',
                    'data': {'corpus': cname, 'stage': st_name, 'stats': s_stats},
                },
                expand=(s_key not in collapsed),
            )
            for wf_node in st_grp['workflows']:
                _add_wf(s_node, wf_node, depth=1, key_prefix=s_key)
        for wf_node in grp['workflows']:
            _add_wf(c_node, wf_node, depth=1, key_prefix=g_key)

    # Rebuild cached line indices synchronously so ``target._line`` is resolved
    # before ``move_cursor`` assigns ``cursor_line``.
    tree._build()
    if follow_latest and tree.root.children:
        target = _last_expanded_node(tree.root.children[-1])
        if target is not None:
            tree.move_cursor(target, animate=False)
        if tree.is_mounted:
            tree.call_after_refresh(tree.scroll_end, animate=False)
    else:
        target = _find_node_by_key(tree.root, prev_key) if prev_key else None
        restored = target is not None
        if target is None and tree.root.children:
            target = _last_expanded_node(tree.root.children[-1])
        if target is not None:
            tree.move_cursor(target, animate=False)
        if restored and tree.is_mounted:
            tree.scroll_to(y=prev_scroll_y, animate=False)
            tree.call_after_refresh(tree.scroll_to, y=prev_scroll_y, animate=False)


class AlforceWatchApp(App[None]):
    """Interactive read-only Textual dashboard for ``.alforce/state.db``."""

    CSS = """
    Screen {
        layout: vertical;
    }
    #header-bar {
        height: auto;
        border: round cyan;
        padding: 0 1;
    }
    #header-bar.stop-active {
        border: round red;
    }
    #body {
        height: 1fr;
    }
    #main-pane {
        width: 1fr;
        height: 1fr;
    }
    #tabs {
        height: 1fr;
    }
    #tabs > ContentSwitcher {
        height: 1fr;
    }
    TabPane {
        height: 1fr;
        padding: 0;
    }
    #overview-tree, #units-tree, #tools-table {
        height: 1fr;
    }
    #overview-summary {
        height: auto;
        max-height: 36%;
        border-bottom: solid $primary;
        padding: 0 1;
    }
    #hover-pane {
        width: 44;
        min-width: 34;
        max-width: 56;
        height: 1fr;
        border: round cyan;
        padding: 0 1;
    }
    #hover-pane.hidden {
        display: none;
    }
    #footer-bar {
        height: 2;
        padding: 0 1;
        background: $panel;
    }
    """

    BINDINGS = [
        Binding('q', 'quit', 'Quit', show=False, priority=True),
        Binding('Q', 'quit', 'Quit', show=False, priority=True),
        Binding('escape', 'quit', 'Quit', show=False, priority=True),
        Binding('l', 'toggle_lang', 'Lang', show=False, priority=True),
        Binding('L', 'toggle_lang', 'Lang', show=False, priority=True),
        Binding('i', 'toggle_hover', 'Hover', show=False, priority=True),
        Binding('I', 'toggle_hover', 'Hover', show=False, priority=True),
        Binding('1', 'show_tab("tab-page")', 'Overview', show=False, priority=True),
        Binding('2', 'show_tab("tab-units")', 'Tree', show=False, priority=True),
        Binding('3', 'show_tab("tab-tools")', 'Tools', show=False, priority=True),
        Binding('tab', 'cycle_tab', 'Cycle tab', show=False, priority=True),
        Binding('j', 'cursor_down', 'Down', show=False),
        Binding('k', 'cursor_up', 'Up', show=False),
        Binding('ctrl+d', 'half_page_down', 'Half Page Down', show=False, priority=True),
        Binding('ctrl+u', 'half_page_up', 'Half Page Up', show=False, priority=True),
        Binding('g', 'cursor_top', 'Top', show=False),
        Binding('G', 'cursor_bottom', 'End', show=False),
        Binding('r', 'refresh_now', 'Refresh', show=False, priority=True),
    ]

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        corpus: str | None = None,
        interval: float = 1.0,
        lang: str = 'zh',
        unit_limit: int = 2000,
        tool_limit: int = 200,
    ) -> None:
        super().__init__()
        self.db_path = db_path
        self.corpus = corpus
        self.interval = max(0.2, float(interval))
        self.lang = 'en' if lang == 'en' else 'zh'
        self.unit_limit = max(20, int(unit_limit))
        self.tool_limit = max(20, int(tool_limit))
        self.show_detail = True
        self.snapshot: dict[str, Any] = {}
        self._tool_items: dict[str, dict[str, Any]] = {}
        self._tool_order: list[str] = []
        self._tools_signature: list[tuple[str, str, str, str, str]] = []
        self._tools_lang: str | None = None
        self._overview_sig: Any = None
        self._units_sig: Any = None
        self._corpus_summary_sig: Any = None
        self._units_first_open: bool = True
        self._tools_first_open: bool = True

    def compose(self) -> ComposeResult:
        yield Static(id='header-bar')
        with Horizontal(id='body'):
            with Vertical(id='main-pane'):
                with TabbedContent(initial='tab-page', id='tabs'):
                    with TabPane('1:总览' if self.lang == 'zh' else '1:Overview', id='tab-page'):
                        with VerticalScroll(id='overview-summary'):
                            yield Static(id='overview-corpus')
                        ov_tree: Tree[dict[str, Any]] = Tree('', id='overview-tree')
                        ov_tree.show_root = False
                        yield ov_tree
                    with TabPane('2:工作流树' if self.lang == 'zh' else '2:Workflow Tree', id='tab-units'):
                        u_tree: Tree[dict[str, Any]] = Tree('', id='units-tree')
                        u_tree.show_root = False
                        yield u_tree
                    with TabPane('3:工具历史' if self.lang == 'zh' else '3:Tool Calls', id='tab-tools'):
                        table: DataTable[Any] = DataTable(id='tools-table', cursor_type='row')
                        yield table
            with VerticalScroll(id='hover-pane'):
                yield Static(id='hover-content')
        yield Static(id='footer-bar')

    def on_mount(self) -> None:
        self.refresh_snapshot()
        self.call_after_refresh(self._refresh_overview_tree)
        self.set_interval(self.interval, self._poll_snapshot)
        self.query_one('#overview-tree', Tree).focus()

    def on_resize(self) -> None:
        if self.snapshot:
            self.call_after_refresh(self._refresh_overview_tree)

    def _overview_effective_width(self, ov_tree: Tree[dict[str, Any]]) -> int | None:
        reg_w = int(ov_tree.scrollable_content_region.width) if ov_tree.is_mounted else 0
        if reg_w > 0:
            return reg_w
        if int(self.size.width) > 0:
            hover_w = 44 if self.show_detail else 0
            return max(24, int(self.size.width) - hover_w)
        return None

    def _compute_overview_sig(self, max_width: int | None) -> Any:
        corpora = self.snapshot.get('corpora') or {}
        items: list[Any] = []
        for cname, info in sorted(corpora.items()):
            dep = info.get('dependency_layers') or {}
            layers = dep.get('layers') or []
            layer_sig = tuple(
                (
                    int(layer.get('index', 0)),
                    int(layer.get('total', 0)),
                    int(layer.get('unprocessed', 0)),
                    int(layer.get('converted', 0)),
                    int(layer.get('built', 0)),
                    int(layer.get('tested', 0)),
                    tuple(
                        (
                            str(st.get('stem') or ''),
                            str(st.get('state') or ''),
                            str(st.get('raw_status') or ''),
                            bool(st.get('in_cpp')),
                        )
                        for st in (layer.get('stems') or ())
                    ),
                )
                for layer in layers
            )
            items.append((
                cname,
                int(dep.get('total', 0) or 0),
                int(dep.get('unprocessed', 0) or 0),
                int(dep.get('converted', 0) or 0),
                int(dep.get('built', 0) or 0),
                int(dep.get('tested', 0) or 0),
                layer_sig,
            ))
        return (self.lang, max_width, tuple(items))

    def _compute_corpus_summary_sig(self) -> Any:
        corpora = self.snapshot.get('corpora') or {}
        items = []
        for cname, info in sorted(corpora.items()):
            prog = info.get('progress') or {}
            dep = info.get('dependency_layers') or {}
            items.append((
                cname,
                int(info.get('total', 0) or 0),
                int(prog.get('convert', 0) or 0),
                int(prog.get('build', 0) or 0),
                int(prog.get('runtime', 0) or 0),
                int(dep.get('total', 0) or 0),
                int(dep.get('unprocessed', 0) or 0),
                int(dep.get('converted', 0) or 0),
                int(dep.get('built', 0) or 0),
                int(dep.get('tested', 0) or 0),
            ))
        return (self.lang, tuple(items))

    def _compute_units_sig(self) -> Any:
        def _u_key(u: dict[str, Any]) -> tuple[Any, ...]:
            hb = u.get('heartbeat') if isinstance(u.get('heartbeat'), dict) else {}
            usage = u.get('agent_usage') if isinstance(u.get('agent_usage'), dict) else {}
            return (
                u.get('id'),
                str(u.get('unit_key') or ''),
                str(u.get('status') or ''),
                str(u.get('outcome') or ''),
                str(u.get('started') or ''),
                str(u.get('finished') or ''),
                str(u.get('git_commit') or ''),
                int(u.get('tool_calls_count') or 0),
                str(hb.get('ts') or ''),
                usage.get('total_cost_usd'),
                u.get('elapsed_s') if u.get('status') == 'running' else None,
            )

        active = tuple(_u_key(u) for u in (self.snapshot.get('active_units') or ()))
        recent = tuple(_u_key(u) for u in (self.snapshot.get('recent_units') or ()))
        corpora_totals = tuple(
            (cname, info.get('total'))
            for cname, info in sorted((self.snapshot.get('corpora') or {}).items())
        )
        return (self.lang, active, recent, corpora_totals)

    def _refresh_overview_tree(self, *, force: bool = False) -> None:
        ov_tree = self.query_one('#overview-tree', Tree)
        eff_width = self._overview_effective_width(ov_tree)
        sig = self._compute_overview_sig(eff_width)
        if not force and sig == self._overview_sig and ov_tree.root.children:
            return
        self._overview_sig = sig
        _populate_overview_layers_tree(
            ov_tree,
            self.snapshot,
            lang=self.lang,
            max_width=eff_width,
        )

    def _active_tab_id(self) -> str:
        tabs = self.query_one('#tabs', TabbedContent)
        return tabs.active or 'tab-page'

    def _active_widget(self) -> Tree[dict[str, Any]] | DataTable[Any]:
        tab_id = self._active_tab_id()
        if tab_id == 'tab-units':
            return self.query_one('#units-tree', Tree)
        if tab_id == 'tab-tools':
            return self.query_one('#tools-table', DataTable)
        return self.query_one('#overview-tree', Tree)

    def _update_hover(self, item: dict[str, Any] | None) -> None:
        self.query_one('#hover-content', Static).update(_build_hover_text(item, lang=self.lang))

    def _sync_hover_from_active(self) -> None:
        widget = self._active_widget()
        if isinstance(widget, Tree):
            node = widget.cursor_node
            data = node.data if node is not None and isinstance(node.data, dict) else None
            if data and data.get('kind'):
                self._update_hover({'kind': data['kind'], 'data': data.get('data')})
            else:
                self._update_hover(None)
        else:
            if not self._tool_order:
                self._update_hover(None)
                return
            row_idx = max(0, min(len(self._tool_order) - 1, widget.cursor_row))
            key = self._tool_order[row_idx]
            tc = self._tool_items.get(key)
            self._update_hover({'kind': 'tool_call', 'data': tc} if tc else None)

    def _render_tab_labels_and_footer(self) -> None:
        zh = self.lang == 'zh'
        tabs = self.query_one('#tabs', TabbedContent)
        tab_titles = (
            ('tab-page', '1:总览' if zh else '1:Overview'),
            ('tab-units', '2:工作流树' if zh else '2:Workflow Tree'),
            ('tab-tools', '3:工具历史' if zh else '3:Tool Calls'),
        )
        for pid, lbl in tab_titles:
            tabs.get_tab(pid).label = lbl

        active = self._active_tab_id()
        parts: list[str] = []
        for pid, lbl in tab_titles:
            if active == pid:
                parts.append(f'[bold black on bright_yellow] ▶ {lbl} [/bold black on bright_yellow]')
            else:
                parts.append(f'[dim]  {lbl}  [/dim]')
        tab_bar = ' '.join(parts)
        if zh:
            keys = '[dim]j/k/↑↓:移动选中  Ctrl-u/d:半页  g/G:首尾  i:详情栏  Tab/1/2/3:切页签  r:刷新  l:English  q/Esc:退出[/dim]'
        else:
            keys = '[dim]j/k/Arrows:Move/Select  Ctrl-u/d:HalfPage  g/G:Top/End  i:Inspector  Tab/1/2/3:Tab  r:Refresh  l:中文  q/Esc:Quit[/dim]'
        self.query_one('#footer-bar', Static).update(Text.from_markup(f'{tab_bar}\n{keys}'))

    def _populate_tools_table(self) -> None:
        table = self.query_one('#tools-table', DataTable)
        tool_calls = self.snapshot.get('recent_tool_calls') or []
        sig = [
            (
                f"tc:{tc.get('id', idx)}",
                str(tc.get('ts') or '-'),
                str(tc.get('unit_key') or '-'),
                str(tc.get('tool_name') or '-'),
                str(tc.get('summary') or ''),
            )
            for idx, tc in enumerate(tool_calls)
        ]
        if (
            self._tools_lang == self.lang
            and sig == self._tools_signature
            and bool(tool_calls) == bool(self._tool_order)
        ):
            for idx, tc in enumerate(tool_calls):
                row_key = sig[idx][0]
                self._tool_items[row_key] = tc
            return

        had_rows = bool(self._tool_order)
        prev_row = table.cursor_row
        prev_key: str | None = (
            self._tool_order[prev_row]
            if (had_rows and 0 <= prev_row < len(self._tool_order))
            else None
        )
        prev_last_key: str | None = self._tool_order[-1] if had_rows else None
        prev_scroll_y = float(table.scroll_y) if table.is_mounted else 0.0
        max_scroll_y = float(table.max_scroll_y) if table.is_mounted else 0.0
        was_near_bottom = (
            (not table.is_mounted)
            or (max_scroll_y <= 0.0)
            or (prev_scroll_y >= max_scroll_y - 1.5)
        )
        follow_latest = (not had_rows) or (prev_key == prev_last_key and was_near_bottom)

        if self._tools_lang != self.lang:
            table.clear(columns=True)
            cols = ('时间', '单元', '工具', '详情') if self.lang == 'zh' else ('Time', 'Unit', 'Tool', 'Detail')
            table.add_columns(*cols)
            self._tools_lang = self.lang
        else:
            table.clear(columns=False)

        self._tool_items = {}
        self._tool_order = []
        self._tools_signature = sig
        if tool_calls:
            for row_key, ts_s, ukey, tname, summary_s in sig:
                tc = tool_calls[len(self._tool_order)]
                table.add_row(
                    Text(ts_s, style='dim'),
                    Text(_format_unit_key_display(ukey), style=_unit_category_style(ukey, '')),
                    Text(tname, style=_tool_name_style(tname)),
                    summary_s,
                    key=row_key,
                )
                self._tool_items[row_key] = tc
                self._tool_order.append(row_key)
            if follow_latest:
                target_row = len(self._tool_order) - 1
                table.move_cursor(row=target_row, animate=False, scroll=True)
            elif prev_key in self._tool_items:
                target_row = self._tool_order.index(prev_key)
                adjusted_scroll_y = max(0.0, prev_scroll_y + (target_row - prev_row))
                table.move_cursor(row=target_row, animate=False, scroll=False)
                if table.is_mounted:
                    table.call_after_refresh(table.scroll_to, y=adjusted_scroll_y, animate=False)
            else:
                adjusted_scroll_y = max(0.0, prev_scroll_y - 1.0)
                table.move_cursor(row=0, animate=False, scroll=False)
                if table.is_mounted:
                    table.call_after_refresh(table.scroll_to, y=adjusted_scroll_y, animate=False)
        else:
            self._tools_signature = []
            empty_msg = '(暂无工具调用)' if self.lang == 'zh' else '(no tool calls yet)'
            table.add_row('-', '-', empty_msg, '')

    def _poll_snapshot(self) -> None:
        """Fetch a fresh snapshot on a background thread so UI input never blocks."""
        self.run_worker(
            self._fetch_snapshot_bg,
            thread=True,
            exclusive=True,
            group='snapshot-poll',
        )

    def _fetch_snapshot_bg(self) -> None:
        snap = collect_snapshot(
            self.db_path,
            corpus=self.corpus,
            recent_units=self.unit_limit,
            recent_tools=self.tool_limit,
        )
        if self.is_running:
            self.call_from_thread(self._apply_polled_snapshot, snap)

    def _apply_polled_snapshot(self, snap: dict[str, Any]) -> None:
        self.snapshot = snap
        self._apply_snapshot_render()

    def refresh_snapshot(self) -> None:
        self.snapshot = collect_snapshot(
            self.db_path,
            corpus=self.corpus,
            recent_units=self.unit_limit,
            recent_tools=self.tool_limit,
        )
        self._apply_snapshot_render()

    def _apply_snapshot_render(self) -> None:
        header_bar = self.query_one('#header-bar', Static)
        header_bar.update(_build_header_text(self.snapshot))
        header_bar.set_class(bool(self.snapshot.get('stop_requested')), 'stop-active')

        self._refresh_overview_tree()

        units_sig = self._compute_units_sig()
        units_tree = self.query_one('#units-tree', Tree)
        if units_sig != self._units_sig or not units_tree.root.children:
            self._units_sig = units_sig
            _populate_workflow_tree(
                units_tree,
                self.snapshot,
                lang=self.lang,
            )

        corpus_sig = self._compute_corpus_summary_sig()
        if corpus_sig != self._corpus_summary_sig:
            self._corpus_summary_sig = corpus_sig
            self.query_one('#overview-corpus', Static).update(
                _build_corpus_text(self.snapshot, self.lang)
            )

        self._populate_tools_table()
        self._render_tab_labels_and_footer()
        self._sync_hover_from_active()

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted[dict[str, Any]]) -> None:
        if event.control is not self._active_widget():
            return
        data = event.node.data if isinstance(event.node.data, dict) else None
        if data and data.get('kind'):
            self._update_hover({'kind': data['kind'], 'data': data.get('data')})
        else:
            self._update_hover(None)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table is not self._active_widget():
            return
        rkey = str(event.row_key.value) if event.row_key is not None else ''
        tc = self._tool_items.get(rkey)
        self._update_hover({'kind': 'tool_call', 'data': tc} if tc else None)

    def _on_tab_entered(self, tab_id: str) -> None:
        if tab_id == 'tab-units' and self._units_first_open:
            utree = self.query_one('#units-tree', Tree)
            if utree.root.children:
                self._units_first_open = False
                last = _last_expanded_node(utree.root.children[-1])
                utree._build()
                if last is not None:
                    utree.move_cursor(last, animate=False)
                if utree.is_mounted:
                    utree.call_after_refresh(utree.scroll_end, animate=False)
        elif tab_id == 'tab-tools' and self._tools_first_open and self._tool_order:
            self._tools_first_open = False
            tbl = self.query_one('#tools-table', DataTable)
            tbl.move_cursor(row=len(self._tool_order) - 1, animate=False, scroll=True)
            if tbl.is_mounted:
                tbl.call_after_refresh(tbl.scroll_end, animate=False)

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if event.tabbed_content.id != 'tabs':
            return
        self._on_tab_entered(str(event.tabbed_content.active or ''))
        self._render_tab_labels_and_footer()
        self._active_widget().focus()
        self._sync_hover_from_active()

    def action_toggle_lang(self) -> None:
        self.lang = 'en' if self.lang == 'zh' else 'zh'
        self._apply_snapshot_render()

    def action_toggle_hover(self) -> None:
        self.show_detail = not self.show_detail
        self.query_one('#hover-pane', VerticalScroll).set_class(not self.show_detail, 'hidden')
        if self.snapshot:
            self.call_after_refresh(self._refresh_overview_tree)

    def action_show_tab(self, tab_id: str) -> None:
        tabs = self.query_one('#tabs', TabbedContent)
        tabs.active = tab_id
        self._on_tab_entered(tab_id)
        self._render_tab_labels_and_footer()
        self._active_widget().focus()
        self._sync_hover_from_active()

    def action_cycle_tab(self) -> None:
        order = ('tab-page', 'tab-units', 'tab-tools')
        cur = self._active_tab_id()
        idx = order.index(cur) if cur in order else 0
        self.action_show_tab(order[(idx + 1) % len(order)])

    def action_cursor_down(self) -> None:
        self._active_widget().action_cursor_down()

    def action_cursor_up(self) -> None:
        self._active_widget().action_cursor_up()

    def _move_half_page(self, direction: int) -> None:
        widget = self._active_widget()
        if isinstance(widget, Tree):
            if not widget.root.children:
                return
            step = max(1, widget.scrollable_content_region.height // 2)
            cur = 0 if widget.cursor_line < 0 else widget.cursor_line
            last = max(0, widget.last_line)
            target = max(0, min(last, cur + direction * step))
            widget.move_cursor_to_line(target, animate=False)
            widget.scroll_to_line(target, animate=False)
        elif self._tool_order:
            height = widget.scrollable_content_region.height
            if height > 1:
                height -= 1  # account for DataTable header row
            step = max(1, height // 2)
            target = max(0, min(len(self._tool_order) - 1, widget.cursor_row + direction * step))
            widget.move_cursor(row=target, animate=False, scroll=True)
        self._sync_hover_from_active()

    def action_half_page_down(self) -> None:
        self._move_half_page(1)

    def action_half_page_up(self) -> None:
        self._move_half_page(-1)

    def action_cursor_top(self) -> None:
        widget = self._active_widget()
        if isinstance(widget, Tree):
            if widget.root.children:
                widget.move_cursor(widget.root.children[0], animate=False)
        elif self._tool_order:
            widget.move_cursor(row=0, animate=False)

    def action_cursor_bottom(self) -> None:
        widget = self._active_widget()
        if isinstance(widget, Tree):
            if widget.root.children:
                last = _last_expanded_node(widget.root.children[-1])
                if last is not None:
                    widget.move_cursor(last, animate=False)
        elif self._tool_order:
            widget.move_cursor(row=len(self._tool_order) - 1, animate=False)

    def action_refresh_now(self) -> None:
        self.refresh_snapshot()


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


def run_watch(
    db_path: Path | str | None = None,
    *,
    corpus: str | None = None,
    interval: float = 1.0,
    lang: str = 'zh',
    unit_limit: int = 2000,
    tool_limit: int = 200,
) -> int:
    """Run the interactive Textual live dashboard and return 0."""
    app = AlforceWatchApp(
        db_path,
        corpus=corpus,
        interval=interval,
        lang=lang,
        unit_limit=unit_limit,
        tool_limit=tool_limit,
    )
    app.run()
    return 0
