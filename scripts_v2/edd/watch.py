"""Read-only status snapshot and Rich Live watch dashboard for ``state.db`` (P2b).

Queries ``units``, ``events``, ``stems``, ``todo``, and ``corpus`` via a
read-only SQLite connection (``mode=ro``, ``PRAGMA query_only = ON``) so
inspection never blocks or mutates a running harness.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import select
from typing import Any, TextIO

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from alcorpora.verify import log
from . import store

_TS_FMT = '%Y-%m-%d %H:%M:%S'


def _open_readonly(db_path: Path) -> sqlite3.Connection | None:
    if not db_path.is_file():
        return None
    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout = 5000')
    conn.execute('PRAGMA query_only = ON')
    return conn


def _parse_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {'value': parsed}
    except json.JSONDecodeError:
        return {}


def _elapsed_since(ts_str: str, now_dt: datetime) -> float | None:
    if not ts_str:
        return None
    try:
        started = datetime.strptime(ts_str, _TS_FMT)
    except ValueError:
        return None
    return max(0.0, (now_dt - started).total_seconds())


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


def _tool_summary(data: dict[str, Any]) -> str:
    tool_input = data.get('tool_input')
    if tool_input is None:
        return ''
    if isinstance(tool_input, dict):
        for key in ('command', 'file_path', 'path', 'pattern', 'query'):
            val = tool_input.get(key)
            if isinstance(val, str) and val:
                return val[:80] + ('...' if len(val) > 80 else '')
        text = json.dumps(tool_input, ensure_ascii=False)
        return text[:80] + ('...' if len(text) > 80 else '')
    text = str(tool_input)
    return text[:80] + ('...' if len(text) > 80 else '')


def _safe_rows(conn: sqlite3.Connection, sql: str,
               params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def collect_snapshot(
    db_path: Path | str | None = None,
    *,
    corpus: str | None = None,
    recent_tools: int = 10,
    recent_units: int = 10,
    unit_offset: int = 0,
    tool_offset: int = 0,
) -> dict[str, Any]:
    """Collect a read-only observability snapshot from ``state.db``."""
    resolved = (
        Path(db_path).expanduser().resolve()
        if db_path is not None else store.default_db_path()
    )
    now_dt = datetime.now()
    collected_at = now_dt.strftime(_TS_FMT)

    empty: dict[str, Any] = {
        'db_path': str(resolved),
        'db_exists': False,
        'collected_at': collected_at,
        'active_units': [],
        'recent_units': [],
        'units_total': 0,
        'stop_requested': None,
        'latest_heartbeat': None,
        'recent_tool_calls': [],
        'tool_calls_total': 0,
        'build_progress': None,
        'test_progress': {'total': 0, 'counts': {}, 'latest': None},
        'bench_progress': {'total': 0, 'counts': {}, 'latest': None},
        'corpora': {},
        'todo': {'total': 0, 'open': 0, 'done': 0, 'skip': 0, 'open_items': []},
    }

    conn = _open_readonly(resolved)
    if conn is None:
        return empty

    try:
        snap = dict(empty)
        snap['db_exists'] = True

        # 1. Active & recent units
        active_rows = _safe_rows(
            conn,
            'SELECT unit_key, workflow_id, run_id, kind, status, attempt, '
            'git_commit, agent_pgid, agent_started, started, finished '
            'FROM units WHERE status = "running" ORDER BY started ASC, unit_key ASC',
        )
        active_units: list[dict[str, Any]] = []
        for r in active_rows:
            d = dict(r)
            d['elapsed_s'] = _elapsed_since(d['started'], now_dt)
            active_units.append(d)
        snap['active_units'] = active_units

        u_cnt = _safe_rows(conn, 'SELECT COUNT(*) AS n FROM units')
        snap['units_total'] = int(u_cnt[0]['n']) if u_cnt else 0

        recent_unit_rows = _safe_rows(
            conn,
            'SELECT unit_key, workflow_id, run_id, kind, status, attempt, '
            'git_commit, started, finished '
            'FROM units ORDER BY COALESCE(NULLIF(finished, ""), started) DESC, '
            'rowid DESC LIMIT ? OFFSET ?',
            (int(recent_units), max(0, int(unit_offset))),
        )
        snap['recent_units'] = [dict(r) for r in recent_unit_rows]

        # 2. Stop-requested banner
        stop_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "stop.requested" ORDER BY id DESC LIMIT 1',
        )
        if stop_rows:
            sr = stop_rows[0]
            stop_id = int(sr['id'])
            # Clear the banner only if a later unit.finish recorded paused/aborted.
            settled = _safe_rows(
                conn,
                'SELECT id, data_json FROM events '
                'WHERE kind = "unit.finish" AND id > ? ORDER BY id DESC LIMIT 5',
                (stop_id,),
            )
            already_stopped = any(
                _parse_json(row['data_json']).get('status') in ('paused', 'aborted')
                for row in settled
            )
            if not already_stopped:
                sdata = _parse_json(sr['data_json'])
                snap['stop_requested'] = {
                    'id': stop_id,
                    'ts': sr['ts'],
                    'run_id': sr['run_id'],
                    'workflow_id': sr['workflow_id'],
                    'unit_key': sr['unit_key'],
                    'reason': str(sdata.get('reason', '')),
                    'target': str(sdata.get('target', '')),
                }

        # 3. Latest heartbeat
        hb_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, span, data_json '
            'FROM events WHERE kind = "unit.heartbeat" ORDER BY id DESC LIMIT 1',
        )
        if hb_rows:
            hr = hb_rows[0]
            hdata = _parse_json(hr['data_json'])
            snap['latest_heartbeat'] = {
                'id': int(hr['id']),
                'ts': hr['ts'],
                'unit_key': hr['unit_key'],
                'elapsed_s': hdata.get('elapsed_s'),
                'last_tool_call': hdata.get('last_tool_call'),
                'output_lines': hdata.get('output_lines', 0),
                'output_bytes': hdata.get('output_bytes', 0),
            }

        # 4. Paginated agent tool calls (chronological order within page)
        tc_cnt = _safe_rows(
            conn,
            'SELECT COUNT(*) AS n FROM events WHERE kind = "agent.tool_call"',
        )
        snap['tool_calls_total'] = int(tc_cnt[0]['n']) if tc_cnt else 0

        tc_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "agent.tool_call" ORDER BY id DESC LIMIT ? OFFSET ?',
            (int(recent_tools), max(0, int(tool_offset))),
        )
        tool_calls: list[dict[str, Any]] = []
        for tr in reversed(tc_rows):
            tdata = _parse_json(tr['data_json'])
            tool_calls.append({
                'id': int(tr['id']),
                'ts': tr['ts'],
                'unit_key': tr['unit_key'],
                'backend': str(tdata.get('backend', '')),
                'tool_name': str(tdata.get('tool_name', '')),
                'tool_call_id': str(tdata.get('tool_call_id', '')),
                'summary': _tool_summary(tdata),
            })
        snap['recent_tool_calls'] = tool_calls

        # 5. Latest build progress ([n/N])
        bp_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "build.progress" ORDER BY id DESC LIMIT 1',
        )
        if bp_rows:
            br = bp_rows[0]
            bdata = _parse_json(br['data_json'])
            cur = int(bdata.get('current', 0))
            tot = int(bdata.get('total', 0))
            snap['build_progress'] = {
                'id': int(br['id']),
                'ts': br['ts'],
                'unit_key': br['unit_key'],
                'current': cur,
                'total': tot,
                'pct': round((100.0 * cur / tot), 1) if tot > 0 else 0.0,
                'line': str(bdata.get('line', '')),
                'label': str(bdata.get('label', '')),
            }

        # 6. Test & bench progress
        test_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, unit_key, data_json '
            'FROM events WHERE kind = "test.result" ORDER BY id DESC LIMIT 5000',
        )
        if test_rows:
            latest_tr = test_rows[0]
            latest_run = latest_tr['run_id']
            counts: dict[str, int] = {}
            total_tests = 0
            for tr in test_rows:
                if latest_run and tr['run_id'] != latest_run:
                    continue
                st_val = str(_parse_json(tr['data_json']).get('status', 'UNKNOWN'))
                counts[st_val] = counts.get(st_val, 0) + 1
                total_tests += 1
            ldata = _parse_json(latest_tr['data_json'])
            snap['test_progress'] = {
                'total': total_tests,
                'counts': counts,
                'latest': {
                    'id': int(latest_tr['id']),
                    'ts': latest_tr['ts'],
                    'test': str(ldata.get('test', '')),
                    'config': str(ldata.get('config', '')),
                    'status': str(ldata.get('status', '')),
                    'elapsed_s': ldata.get('elapsed_s', 0.0),
                },
            }

        bench_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, unit_key, data_json '
            'FROM events WHERE kind = "bench.case" ORDER BY id DESC LIMIT 5000',
        )
        if bench_rows:
            latest_br = bench_rows[0]
            latest_run = latest_br['run_id']
            bcounts: dict[str, int] = {}
            total_bench = 0
            for br in bench_rows:
                if latest_run and br['run_id'] != latest_run:
                    continue
                st_val = str(_parse_json(br['data_json']).get('status', 'UNKNOWN'))
                bcounts[st_val] = bcounts.get(st_val, 0) + 1
                total_bench += 1
            lbdata = _parse_json(latest_br['data_json'])
            snap['bench_progress'] = {
                'total': total_bench,
                'counts': bcounts,
                'latest': {
                    'id': int(latest_br['id']),
                    'ts': latest_br['ts'],
                    'case_id': str(lbdata.get('case_id', '')),
                    'status': str(lbdata.get('status', '')),
                    'elapsed_s': lbdata.get('elapsed_s', 0.0),
                    'corpus': str(lbdata.get('corpus', '')),
                    'stem': str(lbdata.get('stem', '')),
                },
            }

        # 7. Corpus stem status summaries
        if corpus:
            corpus_rows = _safe_rows(
                conn,
                'SELECT name, target_dir, origin_ok, updated '
                'FROM corpus WHERE name = ?',
                (corpus,),
            )
        else:
            corpus_rows = _safe_rows(
                conn,
                'SELECT name, target_dir, origin_ok, updated '
                'FROM corpus ORDER BY name',
            )
        corpora: dict[str, Any] = {}
        for cr in corpus_rows:
            cname = cr['name']
            s_rows = _safe_rows(
                conn,
                'SELECT status, COUNT(*) AS n FROM stems '
                'WHERE corpus = ? AND status != "" AND stem != ? '
                'GROUP BY status',
                (cname, store.BASELINE_KEY),
            )
            scounts = {str(r['status']): int(r['n']) for r in s_rows}
            br_rows = _safe_rows(
                conn,
                'SELECT stage, side, ok, passed, total, cpu_seconds, '
                'case_sum_seconds, wall_seconds, origin_cpu_seconds, ratio, '
                'git_commit, ts '
                'FROM bench_runs WHERE corpus = ? AND side != "fortran" '
                'ORDER BY id DESC LIMIT 1',
                (cname,),
            )
            latest_bench = dict(br_rows[0]) if br_rows else None
            corpora[cname] = {
                'total': sum(scounts.values()),
                'counts': scounts,
                'origin_ok': bool(cr['origin_ok']),
                'updated': cr['updated'],
                'latest_bench': latest_bench,
            }
        snap['corpora'] = corpora

        # 8. Todo summary
        todo_counts_rows = _safe_rows(
            conn,
            'SELECT status, COUNT(*) AS n FROM todo GROUP BY status',
        )
        tcounts = {str(r['status']): int(r['n']) for r in todo_counts_rows}
        open_rows = _safe_rows(
            conn,
            'SELECT id, kind, stem, test, fail_type, retries '
            'FROM todo WHERE status = "open" ORDER BY id LIMIT 10',
        )
        snap['todo'] = {
            'total': sum(tcounts.values()),
            'open': tcounts.get('open', 0),
            'done': tcounts.get('done', 0),
            'skip': tcounts.get('skip', 0),
            'open_items': [dict(r) for r in open_rows],
        }

        return snap
    finally:
        conn.close()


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
        lines.append(
            f"\nLatest heartbeat: {hb['ts']} unit={hb['unit_key'] or '-'}"
            f" elapsed={_fmt_duration(hb.get('elapsed_s'))}"
            f" last_tool={tool} lines={hb.get('output_lines', 0)}"
            f" bytes={hb.get('output_bytes', 0)}"
        )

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
        f" done={todo.get('done', 0)} skip={todo.get('skip', 0)}"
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
    focus: str = 'units'  # 'units' | 'tools'
    unit_offset: int = 0
    unit_limit: int = 12
    tool_offset: int = 0
    tool_limit: int = 12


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
) -> bool:
    """Apply one keystroke to *state*. Returns True if the user requested quit."""
    if key in ('q', 'Q'):
        return True
    if key in ('l', 'L'):
        state.lang = 'en' if state.lang == 'zh' else 'zh'
        return False
    if key == '\t':
        state.focus = 'tools' if state.focus == 'units' else 'units'
        return False

    total = units_total if state.focus == 'units' else tools_total
    limit = state.unit_limit if state.focus == 'units' else state.tool_limit
    offset = state.unit_offset if state.focus == 'units' else state.tool_offset

    if key in ('j', '\x1b[B'):
        offset += 1
    elif key in ('k', '\x1b[A'):
        offset -= 1
    elif key in ('d', ' ', '\x1b[6~'):
        offset += max(1, limit // 2)
    elif key in ('u', 'b', '\x1b[5~'):
        offset -= max(1, limit // 2)
    elif key in ('g', '\x1b[H'):
        offset = 0
    elif key in ('G', '\x1b[F'):
        offset = max(0, total - limit)

    clamped = _clamp_offset(offset, total, limit)
    if state.focus == 'units':
        state.unit_offset = clamped
    else:
        state.tool_offset = clamped
    return False


_WF_TOKENS_ZH_TO_EN = (
    ('EDD↳提取↳TDD-', 'EDD-Fix-TDD-'),
    ('EDD↳提取-', 'EDD-Fix-'),
    ('EDD验证并修复-', 'EDD-verify-fix-'),
    ('EDD验证-', 'EDD-verify-'),
    ('EDD主流程-', 'EDD-'),
    ('EDD推进-', 'EDD-advance-'),
    ('EDD二分修复-', 'EDD-bisect-fix-'),
    ('EDD二分-', 'EDD-bisect-'),
    ('TDD主流程-清空待修队列-', 'TDD-drain-queue-'),
    ('TDD单测-', 'TDD-fix-'),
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

_WF_TOKENS_EN_TO_ZH = tuple((en, zh) for zh, en in _WF_TOKENS_ZH_TO_EN)


def _translate_wf_label(wf_id: str, lang: str) -> str:
    if not wf_id:
        return '-'
    out = wf_id
    pairs = _WF_TOKENS_ZH_TO_EN if lang == 'en' else _WF_TOKENS_EN_TO_ZH
    for src, dst in pairs:
        out = out.replace(src, dst)
    return out


def _wf_layer_and_anchor(wf_id: str) -> tuple[int, str]:
    """Classify workflow ID into (level 1/2/3/0, trailing anchor)."""
    if not wf_id:
        return 0, ''
    anchor = wf_id.rsplit('-', 1)[-1]
    if '_' in anchor:
        anchor = anchor.rsplit('_', 1)[-1]
    if wf_id.startswith(('EDD↳提取↳TDD-', 'EDD-Fix-TDD-')) or '-tdd-' in wf_id:
        return 3, anchor
    if wf_id.startswith(('EDD↳提取-', 'EDD-Fix-')) or '-fix-' in wf_id:
        return 2, anchor
    if wf_id.startswith(('EDD主流程-', 'EDD验证', 'EDD推进-', 'EDD二分', 'EDD-', 'alforce-EddWorkflow', 'alforce-BisectWorkflow')):
        return 1, anchor
    return 0, anchor


def _format_unit_leaf(u: dict[str, Any], *, is_active: bool) -> str:
    st = u.get('status') or ('running' if is_active else '-')
    if is_active:
        st_s = '[bold green]running[/bold green]'
        dur = _fmt_duration(u.get('elapsed_s'))
    else:
        st_s = '[green]completed[/green]' if st == 'completed' else f'[yellow]{st}[/yellow]'
        dur = u.get('finished') or u.get('started') or '-'
    commit = f" [dim]{u['git_commit'][:8]}[/dim]" if u.get('git_commit') else ''
    kind = u.get('kind') or 'unit'
    return f"[bold]{u['unit_key']}[/bold] [{kind}] {st_s} [dim]{dur}[/dim]{commit}"


def _build_workflow_tree(
    units: list[dict[str, Any]],
    *,
    active_keys: set[str],
    lang: str,
) -> Tree:
    """Render units grouped into an explicit EDD -> Fix -> TDD -> Unit tree."""
    root_label = '工作流执行树 (Workflow Tree)' if lang == 'zh' else 'Workflow Tree'
    tree = Tree(f'[bold cyan]{root_label}[/bold cyan]')
    if not units:
        tree.add('[dim](no units recorded)[/dim]')
        return tree

    # Collect unique workflow IDs in display order
    wf_units: dict[str, list[dict[str, Any]]] = {}
    for u in units:
        wid = str(u.get('workflow_id') or '-')
        wf_units.setdefault(wid, []).append(u)

    # Index level-1 and level-2 nodes by anchor so child workflows attach underneath
    l1_by_anchor: dict[str, str] = {}
    l2_by_anchor: dict[str, str] = {}
    for wid in wf_units:
        lvl, anchor = _wf_layer_and_anchor(wid)
        if lvl == 1 and anchor not in l1_by_anchor:
            l1_by_anchor[anchor] = wid
        elif lvl == 2 and anchor not in l2_by_anchor:
            l2_by_anchor[anchor] = wid

    nodes: dict[str, Tree] = {}

    def _ensure_wf_node(wid: str) -> Tree:
        if wid in nodes:
            return nodes[wid]
        lvl, anchor = _wf_layer_and_anchor(wid)
        label = f'[cyan]{_translate_wf_label(wid, lang)}[/cyan]'
        if lvl == 3:
            parent_wid = l2_by_anchor.get(anchor) or l1_by_anchor.get(anchor)
            parent = _ensure_wf_node(parent_wid) if parent_wid and parent_wid != wid else tree
            nodes[wid] = parent.add(label)
        elif lvl == 2:
            parent_wid = l1_by_anchor.get(anchor)
            parent = _ensure_wf_node(parent_wid) if parent_wid and parent_wid != wid else tree
            nodes[wid] = parent.add(label)
        else:
            nodes[wid] = tree.add(label)
        return nodes[wid]

    for wid, items in wf_units.items():
        branch = _ensure_wf_node(wid)
        for u in items:
            branch.add(_format_unit_leaf(u, is_active=(u['unit_key'] in active_keys)))

    return tree


def _page_range_label(offset: int, shown: int, total: int, lang: str) -> str:
    if total == 0 or shown == 0:
        return '0/0' if lang == 'en' else '0/0 条'
    start = offset + 1
    end = offset + shown
    return f'{start}-{end}/{total}'


def build_dashboard(
    snapshot: dict[str, Any],
    *,
    state: WatchState | None = None,
) -> Group:
    """Build a Rich renderable dashboard from *snapshot*."""
    st = state or WatchState()
    lang = st.lang
    renderables: list[Any] = []

    # Header + stop-requested banner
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
    renderables.append(Panel(header, border_style='red' if stop else 'cyan'))

    # Hierarchical workflow tree + paginated unit history
    active = snapshot.get('active_units') or []
    recent = snapshot.get('recent_units') or []
    active_keys = {u['unit_key'] for u in active}
    if st.unit_offset == 0:
        seen_keys: set[str] = set()
        merged_units: list[dict[str, Any]] = []
        for u in active + recent:
            k = (u['unit_key'], u.get('attempt', 1))
            if k not in seen_keys:
                seen_keys.add(k)
                merged_units.append(u)
    else:
        merged_units = recent

    units_total = int(snapshot.get('units_total', len(merged_units)))
    u_rng = _page_range_label(st.unit_offset, len(recent), units_total, lang)
    tree_title = (
        f'工作流与执行历史 [{u_rng}]' if lang == 'zh'
        else f'Workflow Tree & Units [{u_rng}]'
    )
    wf_tree = _build_workflow_tree(merged_units, active_keys=active_keys, lang=lang)
    renderables.append(Panel(
        wf_tree,
        title=tree_title,
        border_style='yellow' if st.focus == 'units' else 'cyan',
    ))

    # Heartbeat + Build / Test / Bench progress
    prog_lines = Text()
    hb = snapshot.get('latest_heartbeat')
    if hb:
        prog_lines.append('Heartbeat: ', style='bold')
        prog_lines.append(
            f"{hb['ts']}  elapsed={_fmt_duration(hb.get('elapsed_s'))}"
            f"  last_tool={hb.get('last_tool_call') or '-'}"
            f"  lines={hb.get('output_lines', 0)}"
            f"  bytes={hb.get('output_bytes', 0)}\n"
        )
    else:
        prog_lines.append('Heartbeat: ', style='bold')
        prog_lines.append('(none)\n', style='dim')

    bp = snapshot.get('build_progress')
    if bp:
        lbl = f" ({bp['label']})" if bp.get('label') else ''
        prog_lines.append(f'Build{lbl}: ', style='bold blue')
        prog_lines.append(
            f"[{bp['current']}/{bp['total']}] ({bp['pct']:.1f}%)  {bp['line']}\n"
        )

    tp = snapshot.get('test_progress') or {}
    if tp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(tp['counts'].items()))
        lat = tp.get('latest') or {}
        prog_lines.append('Tests: ', style='bold magenta')
        prog_lines.append(
            f"total={tp['total']} ({parts})"
            f"  latest={lat.get('test', '-')} [{lat.get('status', '-')}]\n"
        )

    bnp = snapshot.get('bench_progress') or {}
    if bnp.get('total'):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(bnp['counts'].items()))
        lat = bnp.get('latest') or {}
        prog_lines.append('Bench: ', style='bold green')
        prog_lines.append(
            f"total={bnp['total']} ({parts})"
            f"  latest={lat.get('case_id', '-')} [{lat.get('status', '-')}]\n"
        )

    prog_title = '实时进度 (Live Progress)' if lang == 'zh' else 'Live Progress'
    renderables.append(Panel(prog_lines, title=prog_title, border_style='blue'))

    # Paginated agent tool calls
    tool_calls = snapshot.get('recent_tool_calls') or []
    tools_total = int(snapshot.get('tool_calls_total', len(tool_calls)))
    t_rng = _page_range_label(st.tool_offset, len(tool_calls), tools_total, lang)
    tools_title = (
        f'Agent 工具调用历史 [{t_rng}]' if lang == 'zh'
        else f'Agent Tool Calls [{t_rng}]'
    )
    tools_table = Table(
        title=tools_title,
        expand=True,
        border_style='yellow' if st.focus == 'tools' else None,
    )
    tools_table.add_column('Time', style='dim', no_wrap=True)
    tools_table.add_column('Unit', style='cyan', no_wrap=True)
    tools_table.add_column('Tool', style='bold yellow', no_wrap=True)
    tools_table.add_column('Detail')
    if tool_calls:
        for tc in tool_calls:
            tools_table.add_row(
                tc['ts'],
                tc.get('unit_key') or '-',
                tc.get('tool_name') or '-',
                tc.get('summary') or '',
            )
    else:
        tools_table.add_row('-', '-', '(no tool calls yet)', '')
    renderables.append(tools_table)

    # Corpus stem summary + Todo counts
    corpus_title = '语料与 Todo 汇总' if lang == 'zh' else 'Corpus & Todo Summary'
    corpus_table = Table(title=corpus_title, expand=True)
    corpus_table.add_column('Scope', style='bold')
    corpus_table.add_column('Total', justify='right', no_wrap=True)
    corpus_table.add_column('Breakdown')
    corpora = snapshot.get('corpora') or {}
    for cname, info in sorted(corpora.items()):
        parts = ', '.join(f"{k}={v}" for k, v in sorted(info['counts'].items()))
        corpus_table.add_row(cname, str(info['total']), parts or 'empty')
    todo = snapshot.get('todo') or {}
    corpus_table.add_row(
        'todo',
        str(todo.get('total', 0)),
        f"open={todo.get('open', 0)}, done={todo.get('done', 0)}, skip={todo.get('skip', 0)}",
    )
    renderables.append(corpus_table)

    # Interactive keybinding footer
    if lang == 'zh':
        help_txt = (
            f"[dim]焦点:{'工作流树' if st.focus == 'units' else '工具历史'} | "
            f"j/k/↑↓:滚动  u/d/PgUp/PgDn:翻页  g/G:首尾  Tab:切焦点  l:中/英({lang})  q:退出[/dim]"
        )
    else:
        help_txt = (
            f"[dim]Focus:{st.focus} | "
            f"j/k/Arrows:Scroll  u/d/PgUp/PgDn:Page  g/G:Top/End  Tab:Switch  l:Lang({lang})  q:Quit[/dim]"
        )
    renderables.append(Text.from_markup(help_txt))

    return Group(*renderables)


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
        out.write(json.dumps(snap, indent=2) + '\n')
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
    ch = os.read(fd, 1).decode('utf-8', errors='ignore')
    if ch != '\x1b':
        return ch
    seq = ch
    for _ in range(4):
        r2, _, _ = select.select([fd], [], [], 0.01)
        if not r2:
            break
        nxt = os.read(fd, 1).decode('utf-8', errors='ignore')
        seq += nxt
        if nxt.isalpha() or nxt == '~':
            break
    return seq


def run_watch(
    db_path: Path | str | None = None,
    *,
    corpus: str | None = None,
    interval: float = 1.0,
    once: bool = False,
    console: Console | None = None,
    lang: str = 'zh',
    unit_limit: int = 12,
    tool_limit: int = 12,
) -> int:
    """Run the Rich Live watch dashboard (or render one frame with ``once=True``)."""
    refresh_s = max(0.1, float(interval))
    cons = Console() if console is None else console
    state = WatchState(
        lang='en' if lang == 'en' else 'zh',
        unit_limit=max(1, int(unit_limit)),
        tool_limit=max(1, int(tool_limit)),
    )

    def _fetch() -> dict[str, Any]:
        return collect_snapshot(
            db_path,
            corpus=corpus,
            recent_units=state.unit_limit,
            recent_tools=state.tool_limit,
            unit_offset=state.unit_offset,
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
            use_tty = True
    except Exception:
        use_tty = False

    try:
        snap = _fetch()
        with Live(
            build_dashboard(snap, state=state),
            console=cons,
            refresh_per_second=max(1.0, min(10.0, 1.0 / refresh_s)),
        ) as live:
            while True:
                if use_tty:
                    key = _read_key_nonblocking(fd, refresh_s)
                    if key is not None:
                        if apply_watch_key(
                            state,
                            key,
                            units_total=int(snap.get('units_total', 0)),
                            tools_total=int(snap.get('tool_calls_total', 0)),
                        ):
                            break
                else:
                    time.sleep(refresh_s)
                snap = _fetch()
                live.update(build_dashboard(snap, state=state))
    except KeyboardInterrupt:
        log.raw('')
    finally:
        if use_tty and old_termios is not None:
            import termios
            termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
    return 0
