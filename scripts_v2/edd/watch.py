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
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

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
        'stop_requested': None,
        'latest_heartbeat': None,
        'recent_tool_calls': [],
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

        recent_unit_rows = _safe_rows(
            conn,
            'SELECT unit_key, workflow_id, run_id, kind, status, attempt, '
            'git_commit, started, finished '
            'FROM units ORDER BY COALESCE(NULLIF(finished, ""), started) DESC, '
            'rowid DESC LIMIT ?',
            (int(recent_units),),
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

        # 4. Last N agent tool calls (chronological order)
        tc_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "agent.tool_call" ORDER BY id DESC LIMIT ?',
            (int(recent_tools),),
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


def build_dashboard(snapshot: dict[str, Any]) -> Group:
    """Build a Rich renderable dashboard from *snapshot*."""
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

    # Active workflow / unit stack
    units_table = Table(title='Units', expand=True)
    units_table.add_column('Workflow', style='cyan', no_wrap=True)
    units_table.add_column('Unit', style='bold')
    units_table.add_column('Kind', no_wrap=True)
    units_table.add_column('Status', no_wrap=True)
    units_table.add_column('Elapsed / Finished', justify='right', no_wrap=True)

    active = snapshot.get('active_units') or []
    if active:
        for u in active:
            units_table.add_row(
                u.get('workflow_id') or '-',
                u['unit_key'],
                u.get('kind') or '-',
                '[bold green]running[/bold green]',
                _fmt_duration(u.get('elapsed_s')),
            )
    else:
        recent = snapshot.get('recent_units') or []
        if recent:
            for u in recent[:5]:
                units_table.add_row(
                    u.get('workflow_id') or '-',
                    u['unit_key'],
                    u.get('kind') or '-',
                    u.get('status') or '-',
                    u.get('finished') or u.get('started') or '-',
                )
        else:
            units_table.add_row('-', '(no units recorded)', '-', '-', '-')
    renderables.append(units_table)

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

    renderables.append(Panel(prog_lines, title='Live Progress', border_style='blue'))

    # Recent agent tool calls
    tools_table = Table(title='Recent Agent Tool Calls', expand=True)
    tools_table.add_column('Time', style='dim', no_wrap=True)
    tools_table.add_column('Unit', style='cyan', no_wrap=True)
    tools_table.add_column('Tool', style='bold yellow', no_wrap=True)
    tools_table.add_column('Detail')
    tool_calls = snapshot.get('recent_tool_calls') or []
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
    corpus_table = Table(title='Corpus & Todo Summary', expand=True)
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


def run_watch(
    db_path: Path | str | None = None,
    *,
    corpus: str | None = None,
    interval: float = 1.0,
    once: bool = False,
    console: Console | None = None,
) -> int:
    """Run the Rich Live watch dashboard (or render one frame with ``once=True``)."""
    refresh_s = max(0.1, float(interval))
    cons = Console() if console is None else console
    if once:
        snap = collect_snapshot(db_path, corpus=corpus)
        cons.print(build_dashboard(snap))
        return 0

    try:
        snap = collect_snapshot(db_path, corpus=corpus)
        with Live(
            build_dashboard(snap),
            console=cons,
            refresh_per_second=max(1.0, min(10.0, 1.0 / refresh_s)),
        ) as live:
            while True:
                time.sleep(refresh_s)
                snap = collect_snapshot(db_path, corpus=corpus)
                live.update(build_dashboard(snap))
    except KeyboardInterrupt:
        log.raw('')
    return 0
