"""Read-only SQLite data projection for ``state.db``.

Pure data layer (stdlib + :mod:`edd.store` only — zero Rich/UI imports, zero
presentation strings or colors).  Produces structured snapshots and workflow
trees consumed by ``watch.py``, CLI status, and web exporters.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from . import pricing, store

_TS_FMT = '%Y-%m-%d %H:%M:%S'
STAGE_ORDER = ('setup', 'convert', 'build', 'runtime')
_RUNTIME_BUILD_KINDS = frozenset({
    'u_stem_build',
    'u_baseline_build',
    'u_bisect_batch_build',
})
_RUNTIME_BUILD_PREFIXES = (
    'edd:stem_build:',
    'edd:baseline_build:',
    'bisect:batch_build:',
)


def _effective_stage_for_unit(u: dict[str, Any]) -> str:
    """Normalize runtime-phase mixed/baseline/batch builds into ``runtime``."""
    kind = str(u.get('kind') or '').strip()
    unit_key = str(u.get('unit_key') or '').strip()
    if kind in _RUNTIME_BUILD_KINDS or unit_key.startswith(_RUNTIME_BUILD_PREFIXES):
        return 'runtime'
    return str(u.get('stage') or '').strip()


def _open_readonly(db_path: Path) -> sqlite3.Connection | None:
    if not db_path.is_file():
        return None
    uri = f'file:{db_path.resolve()}?mode=ro'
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


def _duration_between(started: str | None, finished: str | None, now_dt: Any = None) -> float | None:
    """Return elapsed seconds between started and finished (or from started to now_dt)."""
    if not started:
        return None
    if not finished:
        return _elapsed_since(started, now_dt) if now_dt is not None else None
    try:
        s_dt = datetime.fromisoformat(str(started).replace('Z', '+00:00'))
        f_dt = datetime.fromisoformat(str(finished).replace('Z', '+00:00'))
        if (s_dt.tzinfo is None) == (f_dt.tzinfo is None):
            return max(0.0, (f_dt - s_dt).total_seconds())
    except (TypeError, ValueError):
        pass
    if now_dt is not None:
        s_el = _elapsed_since(started, now_dt)
        f_el = _elapsed_since(finished, now_dt)
        if s_el is not None and f_el is not None:
            return max(0.0, s_el - f_el)
        return s_el
    return None


def _tool_detail(data: dict[str, Any]) -> dict[str, Any]:
    """Extract structured tool call details for the hover inspector."""
    detail: dict[str, Any] = {}
    tool_input = data.get('tool_input')
    if isinstance(tool_input, dict):
        shown: dict[str, str] = {}
        for key, val in list(tool_input.items())[:8]:
            text = str(val)
            shown[str(key)] = text[:300] + ('...' if len(text) > 300 else '')
        detail['input'] = shown
    elif tool_input is not None:
        text = str(tool_input)
        detail['input'] = text[:400] + ('...' if len(text) > 400 else '')
    for extra in ('duration_ms', 'status', 'is_error', 'error', 'exit_code'):
        val = data.get(extra)
        if val is not None and val != '':
            if isinstance(val, str):
                detail[extra] = val[:300] + ('...' if len(val) > 300 else '')
            else:
                detail[extra] = val
    return detail


def _parse_usage_record(row: Any) -> dict[str, Any] | None:
    """Parse one ``agent.usage`` row into normalized token/cost metrics."""
    report = dict(row)
    data = _parse_json(report.pop('data_json', '{}'))
    usage = data.get('usage')
    if not isinstance(usage, dict):
        return None

    def number(key: str) -> int | float | None:
        value = usage.get(key)
        if type(value) in (int, float) and value >= 0 and math.isfinite(value):
            return value
        return None

    report['backend'] = data.get('backend') or None
    for key in ('input_tokens', 'output_tokens', 'cache_read_input_tokens',
                'cache_creation_input_tokens', 'total_cost_usd'):
        report[key] = number(key)

    # Support OpenAI/DeepSeek native usage field names when Anthropic keys are absent.
    if report['input_tokens'] is None:
        report['input_tokens'] = number('prompt_cache_miss_tokens')
    if report['cache_read_input_tokens'] is None:
        report['cache_read_input_tokens'] = number('prompt_cache_hit_tokens')
    if report['output_tokens'] is None:
        report['output_tokens'] = number('completion_tokens')

    reported_cost = report['total_cost_usd']
    report['reported_cost_usd'] = reported_cost
    est = pricing.calculate_token_cost(
        input_tokens=report['input_tokens'],
        output_tokens=report['output_tokens'],
        cache_read_input_tokens=report['cache_read_input_tokens'],
        cache_creation_input_tokens=report['cache_creation_input_tokens'],
        ts=report.get('ts'),
        model=data.get('pricing_model') or data.get('model'),
    )
    if est.cost_cny is not None or est.cost_usd is not None:
        report['total_cost_cny'] = est.cost_cny
        report['total_cost_usd'] = est.cost_usd
        report['pricing_model'] = est.model_id
        report['pricing_label'] = est.display_name
        report['pricing_tier'] = est.tier
    else:
        report['total_cost_cny'] = None
        report['pricing_model'] = None
        report['pricing_label'] = None
        report['pricing_tier'] = None

    ms = number('duration_ms')
    report['duration_s'] = ms / 1000 if ms is not None else number('duration_seconds')
    return report


def _collect_units_from_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recursively collect unit dicts from workflow tree entries."""
    collected: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        unit = entry.get('unit')
        if isinstance(unit, dict):
            collected.append(unit)
        elif 'unit_key' in entry:
            collected.append(entry)
        children = entry.get('children')
        if isinstance(children, list):
            collected.extend(_collect_units_from_entries(children))
        workflows = entry.get('workflows')
        if isinstance(workflows, list):
            for wf in workflows:
                if isinstance(wf, dict) and isinstance(wf.get('entries'), list):
                    collected.extend(_collect_units_from_entries(wf['entries']))
    return collected


def _summarize_units(units: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute aggregated duration, status counts, tool calls, and usage stats."""
    status_counts: dict[str, int] = {}
    started_vals: list[str] = []
    finished_vals: list[str] = []
    running_units: list[dict[str, Any]] = []
    unit_durations: list[float] = []
    total_tool_calls = 0
    total_cost_usd = 0.0
    total_cost_cny = 0.0
    has_cost = False
    has_cost_cny = False
    seen_models: set[str] = set()
    seen_labels: set[str] = set()
    input_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    has_tokens = False

    for unit in units:
        if not isinstance(unit, dict):
            continue
        st_name = str(unit.get('status') or '')
        if st_name:
            status_counts[st_name] = status_counts.get(st_name, 0) + 1
        started = str(unit.get('started') or '')
        finished = str(unit.get('finished') or '')
        if started:
            started_vals.append(started)
        if finished:
            finished_vals.append(finished)
        if st_name == 'running':
            running_units.append(unit)
        dur = unit.get('duration_s')
        if dur is not None:
            unit_durations.append(float(dur))
        tc = unit.get('tool_calls_count')
        if isinstance(tc, int):
            total_tool_calls += tc
        usage = unit.get('agent_usage')
        if isinstance(usage, dict):
            cost = usage.get('total_cost_usd')
            if isinstance(cost, (int, float)):
                total_cost_usd += float(cost)
                has_cost = True
            cost_cny = usage.get('total_cost_cny')
            if isinstance(cost_cny, (int, float)):
                total_cost_cny += float(cost_cny)
                has_cost_cny = True
            pm = usage.get('pricing_model')
            pl = usage.get('pricing_label')
            if isinstance(pm, str) and pm:
                seen_models.add(pm)
            if isinstance(pl, str) and pl:
                seen_labels.add(pl)
            in_tok = usage.get('input_tokens')
            out_tok = usage.get('output_tokens')
            cache_tok = usage.get('cache_read_input_tokens')
            if isinstance(in_tok, (int, float)):
                input_tokens += int(in_tok)
                has_tokens = True
            if isinstance(out_tok, (int, float)):
                output_tokens += int(out_tok)
                has_tokens = True
            if isinstance(cache_tok, (int, float)):
                cache_read_tokens += int(cache_tok)
                has_tokens = True

    earliest_started = min(started_vals) if started_vals else ''
    latest_finished = max(finished_vals) if (finished_vals and not running_units) else ''
    unit_duration_s = round(sum(unit_durations), 3) if unit_durations else None

    wall_duration_s: float | None = None
    if earliest_started:
        if running_units:
            best_span: float | None = None
            for ru in running_units:
                ru_dur = ru.get('duration_s')
                if ru_dur is None:
                    ru_dur = ru.get('elapsed_s')
                if ru_dur is None:
                    continue
                ru_start = str(ru.get('started') or '')
                gap = _duration_between(earliest_started, ru_start) if ru_start else 0.0
                if gap is None:
                    gap = 0.0
                span = gap + float(ru_dur)
                if best_span is None or span > best_span:
                    best_span = span
            wall_duration_s = best_span
        elif latest_finished:
            wall_duration_s = _duration_between(earliest_started, latest_finished)

    duration_s = round(wall_duration_s, 3) if wall_duration_s is not None else unit_duration_s
    return {
        'unit_count': len(units),
        'status_counts': status_counts,
        'started': earliest_started,
        'finished': latest_finished,
        'duration_s': duration_s,
        'unit_duration_s': unit_duration_s,
        'tool_calls_count': total_tool_calls,
        'total_cost_usd': round(total_cost_usd, 6) if has_cost else None,
        'total_cost_cny': round(total_cost_cny, 6) if has_cost_cny else None,
        'pricing_model': (
            next(iter(seen_models)) if len(seen_models) == 1
            else ('mixed' if len(seen_models) > 1 else None)
        ),
        'pricing_label': (
            next(iter(seen_labels)) if len(seen_labels) == 1
            else ('Mixed' if len(seen_labels) > 1 else None)
        ),
        'input_tokens': input_tokens if has_tokens else None,
        'output_tokens': output_tokens if has_tokens else None,
        'cache_read_input_tokens': cache_read_tokens if has_tokens else None,
    }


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


def _safe_rows(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[Any, ...] = (),
) -> list[sqlite3.Row]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def _corpus_progress(conn: sqlite3.Connection, corpus: str,
                     counts: dict[str, int]) -> dict[str, int]:
    """Count stems with evidence for each phase, excluding the baseline."""
    total = sum(counts.values())
    runtime = counts.get('PASS', 0)
    built = runtime + sum(counts.get(k, 0) for k in ('DIFF', 'TIMEOUT', 'SLOW', 'CRASHED'))
    converted = built + counts.get('BUILD_FAIL', 0)
    # TODO and WIP alone say nothing about conversion. After a completed
    # scan they are candidates, and after the all-C++ gate they also built.
    rows = _safe_rows(
        conn,
        """SELECT id, status, result_json FROM units WHERE corpus=? AND
           (kind='u_convert_candidates' OR (kind='stage_gate' AND stage='convert'))
           ORDER BY id DESC LIMIT 1""", (corpus,),
    )
    scan = rows[0] if rows else None
    scanned = False
    if scan and scan['status'] == 'completed':
        result = _parse_json(scan['result_json'])
        scanned = result.get('ok') is True or (
            result.get('passed') is True and result.get('n_total') == total)
    # A later scan invalidates the previous build gate. A running build
    # preserves the conversion evidence but cannot prove a successful link.
    rows = _safe_rows(
        conn,
        """SELECT status, result_json FROM units WHERE corpus=? AND id>? AND
           (kind='u_sweep_build_all_cpp' OR (kind='stage_gate' AND stage='build'))
           ORDER BY id DESC LIMIT 1""", (corpus, scan['id'] if scan else 0),
    )
    all_built = False
    if rows and rows[0]['status'] == 'completed':
        result = _parse_json(rows[0]['result_json'])
        all_built = (result.get('passed') is True and result.get('n_total') == total) or (
            result.get('build_ok') is True and result.get('n_stems') == total)
    if scanned or all_built:
        converted += counts.get('TODO', 0) + counts.get('WIP', 0)
    if all_built:
        built = converted - counts.get('BUILD_FAIL', 0)
    return {'convert': converted, 'build': built, 'runtime': runtime}


def _latest_agent_usage(conn: sqlite3.Connection, corpus: str | None) -> dict[str, Any] | None:
    """Project one usage event without adding overlapping provider summaries."""
    sql = """SELECT e.id, e.ts, e.workflow_id, e.run_id, e.unit_key, e.data_json
             FROM events e WHERE e.kind='agent.usage'"""
    params = ()
    if corpus:
        sql += """ AND EXISTS (SELECT 1 FROM units u WHERE u.workflow_id=e.workflow_id
                  AND u.run_id=e.run_id AND u.unit_key=e.unit_key AND u.corpus=?)"""
        params = (store.canonical_corpus_name(corpus),)
    rows = _safe_rows(conn, sql + ' ORDER BY e.id DESC LIMIT 1', params)
    if not rows:
        return None
    return _parse_usage_record(rows[0])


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
        'latest_agent_usage': None,
        'recent_tool_calls': [],
        'tool_calls_total': 0,
        'build_progress': None,
        'test_progress': {'total': 0, 'counts': {}, 'latest': None},
        'bench_progress': {'total': 0, 'counts': {}, 'latest': None},
        'corpora': {},
        'todo': {'total': 0, 'open': 0, 'pending': 0, 'done': 0, 'skip': 0, 'open_items': []},
        'alerts': {'open': 0, 'acked': 0, 'resolved': 0, 'recent': []},
    }

    conn = _open_readonly(resolved)
    if conn is None:
        return empty

    try:
        snap = dict(empty)
        snap['db_exists'] = True
        snap['latest_agent_usage'] = _latest_agent_usage(conn, corpus)

        # 1. Active & recent units
        active_rows = _safe_rows(
            conn,
            'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
            'parent_unit_key, corpus, stage, kind, status, outcome, '
            'attempt, result_json, git_commit, agent_pgid, agent_started, '
            'started, finished '
            'FROM units WHERE status = "running" ORDER BY started ASC, id ASC',
        )
        active_units: list[dict[str, Any]] = []
        for r in active_rows:
            d = dict(r)
            elapsed = _elapsed_since(d['started'], now_dt)
            d['elapsed_s'] = elapsed
            d['duration_s'] = elapsed
            d['result'] = _parse_json(d.get('result_json'))
            active_units.append(d)
        snap['active_units'] = active_units

        u_cnt = _safe_rows(conn, 'SELECT COUNT(*) AS n FROM units')
        snap['units_total'] = int(u_cnt[0]['n']) if u_cnt else 0

        recent_unit_rows = _safe_rows(
            conn,
            'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
            'parent_unit_key, corpus, stage, kind, status, outcome, '
            'attempt, result_json, git_commit, started, finished '
            'FROM units ORDER BY COALESCE(NULLIF(finished, ""), started) DESC, '
            'id DESC LIMIT ? OFFSET ?',
            (int(recent_units), max(0, int(unit_offset))),
        )
        recent_units_list: list[dict[str, Any]] = []
        for r in recent_unit_rows:
            d = dict(r)
            d['duration_s'] = _duration_between(d.get('started'), d.get('finished'), now_dt)
            d['result'] = _parse_json(d.get('result_json'))
            recent_units_list.append(d)

        unit_keys = list({
            str(u.get('unit_key') or '')
            for u in (*active_units, *recent_units_list)
            if u.get('unit_key')
        })
        if unit_keys:
            ph = ','.join('?' for _ in unit_keys)
            tc_cnt_rows = _safe_rows(
                conn,
                f'SELECT unit_key, COUNT(*) AS n FROM events '
                f'WHERE kind = "agent.tool_call" AND unit_key IN ({ph}) '
                f'GROUP BY unit_key',
                unit_keys,
            )
            tool_counts = {str(r['unit_key']): int(r['n']) for r in tc_cnt_rows}

            usage_rows = _safe_rows(
                conn,
                f'SELECT unit_key, ts, data_json FROM events '
                f'WHERE kind = "agent.usage" AND unit_key IN ({ph}) '
                f'ORDER BY id ASC',
                unit_keys,
            )
            usage_by_unit: dict[str, dict[str, Any]] = {}
            for ur in usage_rows:
                parsed = _parse_usage_record(ur)
                if parsed is not None:
                    usage_by_unit[str(ur['unit_key'])] = parsed

            hb_rows = _safe_rows(
                conn,
                f'SELECT unit_key, ts, data_json FROM events '
                f'WHERE kind = "unit.heartbeat" AND unit_key IN ({ph}) '
                f'ORDER BY id ASC',
                unit_keys,
            )
            hb_by_unit: dict[str, dict[str, Any]] = {}
            for hr in hb_rows:
                hdata = _parse_json(hr['data_json'])
                hdata['ts'] = hr['ts']
                hb_by_unit[str(hr['unit_key'])] = hdata

            for u in (*active_units, *recent_units_list):
                ukey = str(u.get('unit_key') or '')
                u['tool_calls_count'] = tool_counts.get(ukey, 0)
                if ukey in usage_by_unit:
                    u['agent_usage'] = usage_by_unit[ukey]
                if ukey in hb_by_unit:
                    u['heartbeat'] = hb_by_unit[ukey]

        snap['recent_units'] = recent_units_list

        # 2. Stop-requested banner
        stop_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "stop.requested" ORDER BY id DESC LIMIT 1',
        )
        if stop_rows:
            sr = stop_rows[0]
            stop_id = int(sr['id'])
            sdata = _parse_json(sr['data_json'])
            target_wf = str(sdata.get('target') or sr['workflow_id'] or '')
            settled = _safe_rows(
                conn,
                'SELECT e.data_json FROM events e '
                'LEFT JOIN units u ON u.unit_key = e.unit_key AND u.workflow_id = e.workflow_id '
                'WHERE e.kind = "unit.finish" AND e.id > ? '
                'AND (? = "" OR e.workflow_id = ? OR u.parent_workflow_id = ?)',
                (stop_id, target_wf, target_wf, target_wf),
            )
            already_stopped = any(
                _parse_json(row['data_json']).get('status') in ('paused', 'aborted')
                for row in settled
            )
            if not already_stopped and target_wf:
                aborted_wf = _safe_rows(
                    conn,
                    'SELECT 1 FROM units '
                    'WHERE (workflow_id = ? OR parent_workflow_id = ?) '
                    'AND status = "aborted" '
                    '  AND COALESCE(NULLIF(finished, ""), started) >= ? '
                    'LIMIT 1',
                    (target_wf, target_wf, sr['ts']),
                )
                already_stopped = bool(aborted_wf)
            if not already_stopped:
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
                'idle_s': hdata.get('idle_s'),
                'in_flight_tool': hdata.get('in_flight_tool'),
                'tool_calls': hdata.get('tool_calls', 0),
                'state': hdata.get('state'),
            }

        # 4. Paginated agent tool calls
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
                'detail': _tool_detail(tdata),
            })
        if tool_calls:
            tc_ids = [int(tc['id']) for tc in tool_calls]
            ph = ','.join('?' for _ in tc_ids)
            wf_rows = _safe_rows(
                conn,
                f'SELECT id, workflow_id FROM events WHERE id IN ({ph})',
                tc_ids,
            )
            wf_by_id = {int(r['id']): str(r['workflow_id'] or '') for r in wf_rows}
            for tc in tool_calls:
                tc['workflow_id'] = wf_by_id.get(int(tc['id']), '')
        snap['recent_tool_calls'] = tool_calls

        # 5. Latest build progress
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

        # 7. Corpus stem status summaries (canonical corpus keys only)
        if corpus:
            canon_filter = store.canonical_corpus_name(corpus)
            corpus_rows = _safe_rows(
                conn,
                'SELECT name, target_dir, origin_ok, updated '
                'FROM corpus WHERE name = ?',
                (canon_filter,),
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
                'progress': _corpus_progress(conn, cname, scounts),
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
            'pending': tcounts.get('pending', 0),
            'done': tcounts.get('done', 0),
            'skip': tcounts.get('skip', 0),
            'open_items': [dict(r) for r in open_rows],
        }

        # 9. Alerts summary
        alert_count_rows = _safe_rows(
            conn,
            'SELECT status, COUNT(*) AS n FROM alerts GROUP BY status',
        )
        acounts = {str(r['status']): int(r['n']) for r in alert_count_rows}
        recent_alert_rows = _safe_rows(
            conn,
            'SELECT id, dedupe_key, severity, kind, corpus, workflow_id, status, '
            'summary, occurrences, updated_at '
            'FROM alerts WHERE status IN ("open", "acked") '
            'ORDER BY id DESC LIMIT 5',
        )
        snap['alerts'] = {
            'open': acounts.get('open', 0),
            'acked': acounts.get('acked', 0),
            'resolved': acounts.get('resolved', 0),
            'recent': [dict(r) for r in recent_alert_rows],
        }

        return snap
    finally:
        conn.close()


def format_snapshot_json(snapshot: dict[str, Any]) -> str:
    """Serialize *snapshot* as indented JSON."""
    return json.dumps(snapshot, indent=2) + '\n'


def _unit_ts_key(u: dict[str, Any]) -> tuple[str, int, str]:
    uid = u.get('id')
    ts = str(u.get('started') or u.get('finished') or '').strip()
    return (
        ts or '\uffff',
        int(uid) if uid is not None else 0,
        str(u.get('unit_key') or ''),
    )


def _unit_inst_key(u: dict[str, Any]) -> tuple[Any, ...]:
    uid = u.get('id')
    if uid is not None:
        return (uid,)
    return (id(u),)


def _pick_parent_unit(
    candidates: list[dict[str, Any]],
    child_ts: tuple[str, int, str],
) -> dict[str, Any]:
    ordered = sorted(candidates, key=_unit_ts_key)
    prior = [u for u in ordered if _unit_ts_key(u) <= child_ts]
    if not prior:
        return ordered[0]
    max_started = str(prior[-1].get('started') or '')
    same_ts = [u for u in prior if str(u.get('started') or '') == max_started]
    failing = [
        u for u in same_ts
        if u.get('outcome') in ('not_passed', 'failed') or u.get('status') == 'failed'
    ]
    if failing:
        return failing[-1]
    return prior[-1]


def _relocate_concurrent_control_signals(
    wf_units: dict[str, list[dict[str, Any]]],
    children_by_parent_wf: dict[str, list[str]],
    children_by_unit_inst: dict[tuple[Any, ...], list[str]],
) -> None:
    """Move parent ``control_signal`` units that overlap an active child into that child.

    When a user sends ``stop``/``abort`` while a child ``FixWorkflow`` or
    ``TddWorkflow`` is mid-flight, the parent workflow logs a concurrent
    ``control_signal`` unit whose timestamp falls inside the active child's
    span.  Leaving it at parent depth makes DFS pre-order emit the later child
    completion before the earlier parent signal; attaching it inside the
    deepest overlapping active descendant keeps display order strictly
    chronological.
    """
    span_cache: dict[str, tuple[str, str]] = {}

    def _subtree_span(wid: str) -> tuple[str, str]:
        if wid in span_cache:
            return span_cache[wid]
        # Guard against unexpected cycles while computing span.
        span_cache[wid] = ('', '')
        starts: list[str] = []
        ends: list[str] = []
        for u in wf_units.get(wid, ()):
            s_ts = str(u.get('started') or u.get('finished') or '').strip()
            e_ts = str(u.get('finished') or u.get('started') or '').strip()
            if s_ts:
                starts.append(s_ts)
            if e_ts:
                ends.append(e_ts)
            for cw in children_by_unit_inst.get(_unit_inst_key(u), ()):
                cs, ce = _subtree_span(cw)
                if cs:
                    starts.append(cs)
                if ce:
                    ends.append(ce)
        for cw in children_by_parent_wf.get(wid, ()):
            cs, ce = _subtree_span(cw)
            if cs:
                starts.append(cs)
            if ce:
                ends.append(ce)
        span = (min(starts) if starts else '', max(ends) if ends else '')
        span_cache[wid] = span
        return span

    def _find_deepest_child(wid: str, u_ts: str, u_ts_key: tuple[str, int, str]) -> str | None:
        cands: list[tuple[str, str]] = []
        for cw in children_by_parent_wf.get(wid, ()):
            cs, ce = _subtree_span(cw)
            if cs and ce and cs <= u_ts <= ce:
                cands.append((cs, cw))
        for pu in wf_units.get(wid, ()):
            if _unit_ts_key(pu) > u_ts_key:
                continue
            for cw in children_by_unit_inst.get(_unit_inst_key(pu), ()):
                cs, ce = _subtree_span(cw)
                if cs and ce and cs <= u_ts <= ce:
                    cands.append((cs, cw))
        if not cands:
            return None
        cands.sort(key=lambda pair: pair[0])
        chosen = cands[-1][1]
        deeper = _find_deepest_child(chosen, u_ts, u_ts_key)
        return deeper or chosen

    moves: list[tuple[str, str, dict[str, Any]]] = []
    for wid, items in wf_units.items():
        for u in items:
            if str(u.get('kind') or '') != 'control_signal':
                continue
            if children_by_unit_inst.get(_unit_inst_key(u)):
                continue
            u_ts = str(u.get('started') or u.get('finished') or '').strip()
            if not u_ts:
                continue
            target_wid = _find_deepest_child(wid, u_ts, _unit_ts_key(u))
            if target_wid and target_wid != wid:
                moves.append((wid, target_wid, u))

    if not moves:
        return
    moved_ids = {id(u) for _, _, u in moves}
    for src_wid in {src for src, _, _ in moves}:
        wf_units[src_wid] = [u for u in wf_units[src_wid] if id(u) not in moved_ids]
    touched_dst: set[str] = set()
    for _, dst_wid, u in moves:
        wf_units[dst_wid].append(u)
        touched_dst.add(dst_wid)
    for dst_wid in touched_dst:
        wf_units[dst_wid].sort(key=_unit_ts_key)


def _build_wf_nodes(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build nested workflow/unit nodes strictly from DB parent columns."""
    wf_units: dict[str, list[dict[str, Any]]] = {}
    parent_by_wid: dict[str, str] = {}
    parent_unit_by_wid: dict[str, str] = {}

    for u in items:
        wid = str(u.get('workflow_id') or '-')
        wf_units.setdefault(wid, []).append(u)
        pwid = str(u.get('parent_workflow_id') or '').strip()
        if pwid and pwid != wid and wid not in parent_by_wid:
            parent_by_wid[wid] = pwid
        puk = str(u.get('parent_unit_key') or '').strip()
        if puk and wid not in parent_unit_by_wid:
            parent_unit_by_wid[wid] = puk

    for w_items in wf_units.values():
        w_items.sort(key=_unit_ts_key)

    units_by_wf_ukey: dict[tuple[str, str], list[dict[str, Any]]] = {}
    units_by_ukey: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for wid, w_items in wf_units.items():
        for u in w_items:
            ukey = str(u.get('unit_key') or '')
            if ukey:
                units_by_wf_ukey.setdefault((wid, ukey), []).append(u)
                units_by_ukey.setdefault(ukey, []).append((wid, u))

    children_by_parent_wf: dict[str, list[str]] = {}
    children_by_unit_inst: dict[tuple[Any, ...], list[str]] = {}
    root_wids: list[str] = []
    for wid in wf_units:
        child_ts = _unit_ts_key(wf_units[wid][0])
        pwid = parent_by_wid.get(wid)
        puk = parent_unit_by_wid.get(wid)
        if puk and pwid and pwid in wf_units and pwid != wid:
            cands = units_by_wf_ukey.get((pwid, puk))
            if cands:
                parent_u = _pick_parent_unit(cands, child_ts)
                children_by_unit_inst.setdefault(_unit_inst_key(parent_u), []).append(wid)
                continue
        elif puk:
            cands = [u for ow, u in units_by_ukey.get(puk, ()) if ow != wid]
            if cands:
                parent_u = _pick_parent_unit(cands, child_ts)
                children_by_unit_inst.setdefault(_unit_inst_key(parent_u), []).append(wid)
                continue
        if pwid and pwid in wf_units and pwid != wid:
            children_by_parent_wf.setdefault(pwid, []).append(wid)
            continue
        root_wids.append(wid)

    _relocate_concurrent_control_signals(
        wf_units, children_by_parent_wf, children_by_unit_inst
    )

    visited: set[str] = set()

    def _build_node(wid: str) -> dict[str, Any] | None:
        if wid in visited:
            return None
        visited.add(wid)

        timeline: list[tuple[tuple[str, int, str], int, str, Any]] = []
        for u in wf_units.get(wid, ()):
            timeline.append((_unit_ts_key(u), 0, 'unit', u))
        for cwid in children_by_parent_wf.get(wid, ()):
            c_items = wf_units.get(cwid)
            if c_items:
                timeline.append((_unit_ts_key(c_items[0]), 1, 'child_wf', cwid))
        timeline.sort(key=lambda item: (item[0], item[1]))

        entries: list[dict[str, Any]] = []
        for _, _, item_kind, payload in timeline:
            if item_kind == 'unit':
                u = payload
                unit_children: list[dict[str, Any]] = []
                for cwid in sorted(
                    children_by_unit_inst.get(_unit_inst_key(u), ()),
                    key=lambda cw: _unit_ts_key(wf_units[cw][0]),
                ):
                    cnode = _build_node(cwid)
                    if cnode is not None:
                        unit_children.append(cnode)
                entries.append({
                    'type': 'unit',
                    'unit': u,
                    'children': unit_children,
                })
            else:
                cnode = _build_node(str(payload))
                if cnode is not None:
                    entries.append({
                        'type': 'workflow',
                        'workflow': cnode,
                    })

        return {
            'workflow_id': wid,
            'entries': entries,
            'stats': _summarize_units(_collect_units_from_entries(entries)),
        }

    nodes: list[dict[str, Any]] = []
    for wid in sorted(
        (w for w in root_wids if wf_units.get(w)),
        key=lambda w: _unit_ts_key(wf_units[w][0]),
    ):
        node = _build_node(wid)
        if node is not None:
            nodes.append(node)
    return nodes


def validate_tree_monotonic(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return any non-monotonic timestamp transitions in display DFS pre-order."""
    violations: list[dict[str, Any]] = []
    prev_ts = ''
    prev_unit: dict[str, Any] | None = None

    def _walk_wf(wf_node: dict[str, Any]) -> None:
        nonlocal prev_ts, prev_unit
        for entry in wf_node.get('entries') or ():
            if entry.get('type') == 'unit':
                u = entry['unit']
                ts = str(u.get('started') or u.get('finished') or '').strip()
                if prev_ts and ts and ts < prev_ts:
                    violations.append({
                        'prev_ts': prev_ts,
                        'prev_unit_key': (prev_unit or {}).get('unit_key', ''),
                        'prev_kind': (prev_unit or {}).get('kind', ''),
                        'curr_ts': ts,
                        'curr_unit_key': u.get('unit_key', ''),
                        'curr_kind': u.get('kind', ''),
                    })
                if ts:
                    prev_ts = ts
                    prev_unit = u
                for c_wf in entry.get('children') or ():
                    _walk_wf(c_wf)
            else:
                _walk_wf(entry['workflow'])

    for grp in tree:
        for st_grp in grp.get('stages') or ():
            for wf_node in st_grp.get('workflows') or ():
                _walk_wf(wf_node)
        for wf_node in grp.get('workflows') or ():
            _walk_wf(wf_node)
    return violations


def assert_tree_monotonic(tree: list[dict[str, Any]]) -> None:
    """Hard gate: raise ``ValueError`` if projected tree is not chronologically monotonic."""
    violations = validate_tree_monotonic(tree)
    if violations:
        v = violations[0]
        raise ValueError(
            f"workflow tree timestamp inversion ({len(violations)} total): "
            f"{v['prev_ts']} [{v['prev_kind']} {v['prev_unit_key']}] -> "
            f"{v['curr_ts']} [{v['curr_kind']} {v['curr_unit_key']}]"
        )


def build_workflow_tree_data(
    units: list[dict[str, Any]],
    *,
    active_keys: set[str],
    corpora: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Group *units* chronologically into contiguous corpus/global segments."""
    if not units:
        return []

    wf_buckets: dict[str, list[dict[str, Any]]] = {}
    parent_by_wid: dict[str, str] = {}
    parent_unit_by_wid: dict[str, str] = {}
    unit_to_wf: dict[str, str] = {}

    for u in units:
        wid = str(u.get('workflow_id') or '-')
        ukey = str(u.get('unit_key') or '')
        wf_buckets.setdefault(wid, []).append(u)
        if ukey and ukey not in unit_to_wf:
            unit_to_wf[ukey] = wid
        pwid = str(u.get('parent_workflow_id') or '').strip()
        if pwid and pwid != wid and wid not in parent_by_wid:
            parent_by_wid[wid] = pwid
        puk = str(u.get('parent_unit_key') or '').strip()
        if puk and wid not in parent_unit_by_wid:
            parent_unit_by_wid[wid] = puk

    root_cache: dict[str, str] = {}

    def _resolve_root(wid: str) -> str:
        if wid in root_cache:
            return root_cache[wid]
        cur = wid
        seen = {cur}
        while True:
            pwid = parent_by_wid.get(cur)
            nxt = pwid if (pwid and pwid in wf_buckets and pwid not in seen) else None
            if nxt is None:
                puk = parent_unit_by_wid.get(cur)
                cand = unit_to_wf.get(puk) if puk else None
                if cand and cand in wf_buckets and cand not in seen:
                    nxt = cand
            if nxt is None:
                root_cache[wid] = cur
                return cur
            seen.add(nxt)
            cur = nxt

    root_groups: dict[str, list[dict[str, Any]]] = {}
    for wid, items in wf_buckets.items():
        root_groups.setdefault(_resolve_root(wid), []).extend(items)

    def _group_corpus(root_wid: str, g_units: list[dict[str, Any]]) -> str:
        ordered = sorted(g_units, key=_unit_ts_key)
        for u in ordered:
            if str(u.get('workflow_id') or '-') == root_wid:
                cn = str(u.get('corpus') or '').strip()
                if cn:
                    return cn
        for u in ordered:
            cn = str(u.get('corpus') or '').strip()
            if cn:
                return cn
        return ''

    sorted_roots = sorted(
        root_groups.items(),
        key=lambda kv: min((_unit_ts_key(u) for u in kv[1]), default=('', 0, '')),
    )

    segments: list[tuple[str, list[dict[str, Any]]]] = []
    for root_wid, g_units in sorted_roots:
        cname = _group_corpus(root_wid, g_units)
        if segments and segments[-1][0] == cname:
            segments[-1][1].extend(g_units)
        else:
            segments.append((cname, list(g_units)))

    corpora_map = corpora or {}
    seen_corpora: set[str] = set()
    result: list[dict[str, Any]] = []

    for cname, seg_units in segments:
        ordered_units = sorted(seg_units, key=_unit_ts_key)
        if not cname:
            wf_nodes = _build_wf_nodes(ordered_units)
            result.append({
                'corpus': '',
                'is_global': True,
                'is_reentry': False,
                'total': None,
                'stages': [],
                'workflows': wf_nodes,
                'stats': _summarize_units(ordered_units),
            })
            continue

        c_info = corpora_map.get(cname)
        total = c_info.get('total') if isinstance(c_info, dict) else None

        stage_blocks: list[tuple[str, list[dict[str, Any]]]] = []
        leading_other: list[dict[str, Any]] = []
        for u in ordered_units:
            stage = _effective_stage_for_unit(u)
            if stage in STAGE_ORDER:
                if stage_blocks and stage_blocks[-1][0] == stage:
                    stage_blocks[-1][1].append(u)
                else:
                    if not stage_blocks and leading_other:
                        stage_blocks.append((stage, [*leading_other, u]))
                        leading_other = []
                    else:
                        stage_blocks.append((stage, [u]))
            else:
                if stage_blocks:
                    stage_blocks[-1][1].append(u)
                else:
                    leading_other.append(u)

        stages: list[dict[str, Any]] = []
        corpus_units: list[dict[str, Any]] = []
        for stage, s_units in stage_blocks:
            corpus_units.extend(s_units)
            stages.append({
                'stage': stage,
                'workflows': _build_wf_nodes(s_units),
                'stats': _summarize_units(s_units),
            })

        is_reentry = cname in seen_corpora
        seen_corpora.add(cname)
        other_wfs = _build_wf_nodes(leading_other) if leading_other else []
        if leading_other:
            corpus_units.extend(leading_other)
        result.append({
            'corpus': cname,
            'is_global': False,
            'is_reentry': is_reentry,
            'total': total,
            'stages': stages,
            'workflows': other_wfs,
            'stats': _summarize_units(corpus_units),
        })

    assert_tree_monotonic(result)
    return result


def workflow_evidence(db_path: Path, run_id: str, since: str) -> dict[str, Any]:
    """Read the root exit and repository-wide unit outcomes during this run."""
    conn = _open_readonly(db_path)
    if conn is None:
        raise FileNotFoundError(db_path)
    try:
        exit_row = conn.execute(
            "SELECT result_json FROM units WHERE run_id=? AND kind='wf_exit' "
            "ORDER BY id DESC LIMIT 1", (run_id,),
        ).fetchone()
        outcomes = conn.execute(
            "SELECT outcome FROM units WHERE started>=? AND finished!='' "
            "AND kind NOT IN ('wf_enter','wf_exit') ORDER BY finished DESC,id DESC LIMIT 3",
            (since,),
        ).fetchall()
        fixes = conn.execute(
            "SELECT run_id, MAX(id) AS last_id, "
            "MAX(kind='et_commit_gap' AND git_commit!='') AS has_gap "
            "FROM units WHERE started>=? AND run_id!='' GROUP BY run_id "
            "HAVING MAX(kind='fix_begin') ORDER BY last_id DESC LIMIT 3", (since,),
        ).fetchall()
        return {
            'exit': _parse_json(exit_row[0]) if exit_row else None,
            'outcomes': [row[0] for row in outcomes],
            'fixes': [dict(row) for row in fixes],
        }
    finally:
        conn.close()
