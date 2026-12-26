"""Shared Supervisor query and control API used by monitor and MCP server."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from orch import daemon
from orch.client import (
    connect_client,
    is_port_open,
    list_running_workflows,
    signal_abort,
    signal_stop,
)
from orch.signals import DEFAULT_ADDRESS, DEFAULT_NAMESPACE, DEFAULT_TASK_QUEUE

from . import projection, store

DEFAULT_MCP_HOST = '127.0.0.1'
DEFAULT_MCP_PORT = 7234
DEFAULT_MCP_PATH = '/mcp'

_TS_FMT = '%Y-%m-%d %H:%M:%S'


def _resolve_db(root: Path, db_path: Path | str | None = None) -> Path:
    if db_path is not None:
        return Path(db_path).expanduser().resolve()
    return store.db_path_for_repo(root)


def _run_cmd(root: Path, *args: str, timeout: float = 20.0) -> str:
    return subprocess.run(
        args,
        cwd=root,
        text=True,
        check=True,
        capture_output=True,
        timeout=timeout,
    ).stdout.strip()


def _parse_json_obj(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {'value': parsed}
    except json.JSONDecodeError:
        return {}


def _list_temporal_workflows(
    root: Path,
    address: str = DEFAULT_ADDRESS,
    *,
    namespace: str = DEFAULT_NAMESPACE,
    status_filter: str = 'Running',
) -> tuple[list[dict[str, Any]], str | None]:
    try:
        raw = _run_cmd(
            root,
            'temporal', 'workflow', 'list',
            '--address', address,
            '--namespace', namespace,
            '--query', f'ExecutionStatus="{status_filter}"',
            '-o', 'json',
        )
        rows = json.loads(raw) if raw else []
        if not isinstance(rows, list):
            return [], 'unexpected Temporal workflow list output'
        return rows, None
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return [], str(exc)


def _describe_temporal_workflow(
    root: Path,
    address: str,
    workflow_id: str,
    run_id: str | None = None,
    *,
    namespace: str = DEFAULT_NAMESPACE,
) -> dict[str, Any]:
    cmd = [
        'temporal', 'workflow', 'describe',
        '--address', address,
        '--namespace', namespace,
        '--workflow-id', workflow_id,
    ]
    if run_id:
        cmd.extend(['--run-id', run_id])
    cmd.extend(['-o', 'json'])
    raw = _run_cmd(root, *cmd)
    return json.loads(raw)


def _open_ro(db_path: Path) -> sqlite3.Connection | None:
    if not db_path.is_file():
        return None
    uri = f'file:{db_path.resolve()}?mode=ro'
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout = 5000')
    conn.execute('PRAGMA query_only = ON')
    return conn


def get_health(
    root: Path,
    *,
    db_path: Path | str | None = None,
    address: str = DEFAULT_ADDRESS,
    mcp_host: str = DEFAULT_MCP_HOST,
    mcp_port: int = DEFAULT_MCP_PORT,
) -> dict[str, Any]:
    """Return system, daemon, Temporal, MCP, and alert health summary."""
    eff_root = root.resolve()
    resolved_db = _resolve_db(eff_root, db_path)
    snap = projection.collect_snapshot(resolved_db)

    try:
        daemons = daemon.inspect_daemons(repo_root=eff_root)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        daemons = {'warnings': [f'inspect_daemons failed: {exc}']}

    temporal_reachable = is_port_open(address, timeout=0.5)
    mcp_reachable = is_port_open(f'{mcp_host}:{int(mcp_port)}', timeout=0.5)

    alert_summary = dict(snap.get('alerts') or {'open': 0, 'acked': 0, 'resolved': 0, 'recent': []})
    critical_open = 0
    if resolved_db.is_file():
        with store.Store(resolved_db) as s:
            critical_open = len(s.alerts.list(status='open', severity='critical', limit=100))

    warnings = list(daemons.get('warnings') or []) if isinstance(daemons, dict) else []
    healthy = (
        bool(snap.get('db_exists'))
        and temporal_reachable
        and mcp_reachable
        and not warnings
        and critical_open == 0
    )

    issues_summary = dict(snap.get('issues') or {
        'total': 0, 'active': 0, 'open': 0, 'in_progress': 0,
        'reproduced': 0, 'fixed': 0, 'wontfix': 0,
    })

    return {
        'at': datetime.now().astimezone().isoformat(),
        'repo': str(eff_root),
        'db_path': str(resolved_db),
        'db_exists': bool(snap.get('db_exists')),
        'temporal_reachable': temporal_reachable,
        'mcp_reachable': mcp_reachable,
        'mcp_url': f'http://{mcp_host}:{int(mcp_port)}{DEFAULT_MCP_PATH}',
        'daemons': daemons,
        'active_units_count': len(snap.get('active_units') or []),
        'latest_heartbeat': snap.get('latest_heartbeat'),
        'alerts': {
            'open': int(alert_summary.get('open', 0)),
            'acked': int(alert_summary.get('acked', 0)),
            'resolved': int(alert_summary.get('resolved', 0)),
            'critical_open': critical_open,
        },
        'issues': {
            'total': int(issues_summary.get('total', 0)),
            'active': int(issues_summary.get('active', 0)),
            'open': int(issues_summary.get('open', 0)),
            'in_progress': int(issues_summary.get('in_progress', 0)),
            'reproduced': int(issues_summary.get('reproduced', 0)),
            'fixed': int(issues_summary.get('fixed', 0)),
            'wontfix': int(issues_summary.get('wontfix', 0)),
        },
        'healthy': healthy,
    }


def get_alerts(
    root: Path,
    *,
    db_path: Path | str | None = None,
    status: str = 'active',
    severity: str | None = None,
    corpus: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Return persistent alerts from ``state.db`` filtered by status/severity/corpus."""
    eff_root = root.resolve()
    resolved_db = _resolve_db(eff_root, db_path)
    if not resolved_db.is_file():
        return {'db_path': str(resolved_db), 'count': 0, 'alerts': []}
    with store.Store(resolved_db) as s:
        rows = s.alerts.list(status=status, severity=severity, corpus=corpus, limit=limit)
    return {
        'db_path': str(resolved_db),
        'count': len(rows),
        'alerts': rows,
    }


def get_workflow_status(
    root: Path,
    *,
    db_path: Path | str | None = None,
    workflow_id: str | None = None,
    corpus: str | None = None,
    address: str = DEFAULT_ADDRESS,
) -> dict[str, Any]:
    """Return running Temporal workflows plus ``state.db`` unit/corpus/todo snapshot."""
    eff_root = root.resolve()
    resolved_db = _resolve_db(eff_root, db_path)
    snap = projection.collect_snapshot(resolved_db, corpus=corpus)
    running, wf_err = _list_temporal_workflows(eff_root, address)
    described: dict[str, Any] | None = None
    desc_err: str | None = None
    if workflow_id:
        try:
            described = _describe_temporal_workflow(eff_root, address, workflow_id)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            desc_err = str(exc)

    out: dict[str, Any] = {
        'at': datetime.now().astimezone().isoformat(),
        'db_path': str(resolved_db),
        'db_exists': bool(snap.get('db_exists')),
        'running_workflows': running,
        'described_workflow': described,
        'active_units': snap.get('active_units') or [],
        'recent_units': snap.get('recent_units') or [],
        'stop_requested': snap.get('stop_requested'),
        'corpora': snap.get('corpora') or {},
        'todo': snap.get('todo') or {},
        'alerts': snap.get('alerts') or {},
        'issues': snap.get('issues') or {},
    }
    errors: dict[str, str] = {}
    if wf_err:
        errors['temporal_list'] = wf_err
    if desc_err:
        errors['temporal_describe'] = desc_err
    if errors:
        out['errors'] = errors
    return out


def get_agent_trace(
    root: Path,
    *,
    db_path: Path | str | None = None,
    unit_key: str | None = None,
    workflow_id: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """Return recent ``agent.tool_call`` events and heartbeat for a unit."""
    eff_root = root.resolve()
    resolved_db = _resolve_db(eff_root, db_path)
    snap = projection.collect_snapshot(resolved_db)

    target_unit = unit_key
    target_wf = str(workflow_id or '').strip() or None
    if not target_unit:
        active = snap.get('active_units') or []
        if active:
            target_unit = str(active[-1].get('unit_key') or '') or None
            if not target_wf:
                target_wf = str(active[-1].get('workflow_id') or '') or None

    conn = _open_ro(resolved_db)
    if conn is None:
        return {
            'db_path': str(resolved_db),
            'unit_key': target_unit,
            'workflow_id': target_wf,
            'agent_meta': None,
            'heartbeat': None,
            'tool_calls': [],
        }

    try:
        if target_unit and not target_wf:
            wf_row = conn.execute(
                'SELECT workflow_id FROM units WHERE unit_key = ? ORDER BY id DESC LIMIT 1',
                (target_unit,),
            ).fetchone()
            if wf_row is not None and wf_row['workflow_id']:
                target_wf = str(wf_row['workflow_id'])

        hb_sql = (
            'SELECT id, ts, workflow_id, run_id, unit_key, data_json '
            'FROM events WHERE kind = "unit.heartbeat"'
        )
        hb_params: list[Any] = []
        if target_unit:
            hb_sql += ' AND unit_key = ?'
            hb_params.append(target_unit)
        if target_wf:
            hb_sql += ' AND (workflow_id = ? OR workflow_id = "")'
            hb_params.append(target_wf)
        hb_sql += ' ORDER BY id DESC LIMIT 1'
        hb_row = conn.execute(hb_sql, hb_params).fetchone()
        hb_dict: dict[str, Any] | None = None
        if hb_row is not None:
            hdata = _parse_json_obj(hb_row['data_json'])
            hb_dict = {
                'id': int(hb_row['id']),
                'ts': hb_row['ts'],
                'workflow_id': hb_row['workflow_id'],
                'run_id': hb_row['run_id'],
                'unit_key': hb_row['unit_key'],
                **hdata,
            }

        agent_meta: dict[str, Any] | None = None
        if target_unit:
            meta_sql = 'SELECT data_json FROM events WHERE kind = "agent.meta" AND unit_key = ?'
            meta_params: list[Any] = [target_unit]
            if target_wf:
                meta_sql += ' AND (workflow_id = ? OR workflow_id = "")'
                meta_params.append(target_wf)
            meta_sql += ' ORDER BY id DESC LIMIT 1'
            meta_row = conn.execute(meta_sql, meta_params).fetchone()
            if meta_row is not None:
                mdata = _parse_json_obj(meta_row['data_json'])
                if mdata:
                    agent_meta = mdata

        tc_sql = (
            'SELECT id, ts, workflow_id, run_id, unit_key, data_json '
            'FROM events WHERE kind = "agent.tool_call"'
        )
        tc_params: list[Any] = []
        if target_unit:
            tc_sql += ' AND unit_key = ?'
            tc_params.append(target_unit)
        if target_wf:
            tc_sql += ' AND (workflow_id = ? OR workflow_id = "")'
            tc_params.append(target_wf)
        tc_sql += ' ORDER BY id DESC LIMIT ?'
        tc_params.append(max(1, int(limit)))
        rows = conn.execute(tc_sql, tc_params).fetchall()
        calls: list[dict[str, Any]] = []
        for r in reversed(rows):
            tdata = _parse_json_obj(r['data_json'])
            call_item: dict[str, Any] = {
                'id': int(r['id']),
                'ts': r['ts'],
                'workflow_id': r['workflow_id'],
                'run_id': r['run_id'],
                'unit_key': r['unit_key'],
                'backend': str(tdata.get('backend', '')),
                'tool_name': str(tdata.get('tool_name', '')),
                'tool_call_id': str(tdata.get('tool_call_id', '')),
                'tool_input': tdata.get('tool_input'),
            }
            for mk in ('profile', 'client', 'model', 'effort'):
                mv = str(tdata.get(mk) or (agent_meta.get(mk) if agent_meta else '') or '').strip()
                if mv:
                    call_item[mk] = mv
            calls.append(call_item)
        return {
            'db_path': str(resolved_db),
            'unit_key': target_unit,
            'workflow_id': target_wf,
            'agent_meta': agent_meta,
            'heartbeat': hb_dict,
            'count': len(calls),
            'tool_calls': calls,
        }
    finally:
        conn.close()


def get_agent_usage(
    root: Path,
    *,
    db_path: Path | str | None = None,
    corpus: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Return latest and per-unit ``agent.usage`` events without summing overlaps."""
    eff_root = root.resolve()
    resolved_db = _resolve_db(eff_root, db_path)
    snap = projection.collect_snapshot(resolved_db, corpus=corpus)
    conn = _open_ro(resolved_db)
    if conn is None:
        return {
            'db_path': str(resolved_db),
            'latest': snap.get('latest_agent_usage'),
            'records': [],
        }
    try:
        sql = (
            'SELECT e.id, e.ts, e.workflow_id, e.run_id, e.unit_key, e.data_json '
            'FROM events e WHERE e.kind = "agent.usage"'
        )
        params: list[Any] = []
        if corpus:
            sql += (
                ' AND EXISTS (SELECT 1 FROM units u WHERE u.workflow_id = e.workflow_id '
                'AND u.run_id = e.run_id AND u.unit_key = e.unit_key AND u.corpus = ?)'
            )
            params.append(store.canonical_corpus_name(corpus))
        sql += ' ORDER BY e.id DESC LIMIT ?'
        params.append(max(1, int(limit)))
        rows = conn.execute(sql, params).fetchall()
        records: list[dict[str, Any]] = []
        missing_meta_units: list[str] = []
        for r in rows:
            data = _parse_json_obj(r['data_json'])
            usage = data.get('usage')
            rec: dict[str, Any] = {
                'id': int(r['id']),
                'ts': r['ts'],
                'workflow_id': r['workflow_id'],
                'run_id': r['run_id'],
                'unit_key': r['unit_key'],
                'backend': data.get('backend') or None,
                'usage': usage if isinstance(usage, dict) else {},
            }
            for mk in ('profile', 'client', 'model', 'effort'):
                mv = str(data.get(mk) or '').strip()
                if mv:
                    rec[mk] = mv
            if rec['unit_key'] and not rec.get('client'):
                missing_meta_units.append(str(rec['unit_key']))
            records.append(rec)
        if missing_meta_units:
            uniq_units = list(dict.fromkeys(missing_meta_units))
            uph = ','.join('?' for _ in uniq_units)
            mrows = conn.execute(
                f'SELECT unit_key, data_json FROM events WHERE kind = "agent.meta" '
                f'AND unit_key IN ({uph}) ORDER BY id ASC',
                uniq_units,
            ).fetchall()
            mby_unit = {str(mr['unit_key']): _parse_json_obj(mr['data_json']) for mr in mrows}
            for rec in records:
                mdata = mby_unit.get(str(rec.get('unit_key') or ''))
                if mdata:
                    for mk in ('profile', 'client', 'model', 'effort'):
                        mv = str(mdata.get(mk) or '').strip()
                        if mv and not rec.get(mk):
                            rec[mk] = mv
        return {
            'db_path': str(resolved_db),
            'latest': snap.get('latest_agent_usage'),
            'count': len(records),
            'records': records,
        }
    finally:
        conn.close()


def get_productivity(
    root: Path,
    *,
    db_path: Path | str | None = None,
    corpus: str | None = None,
    hours: float = 24.0,
) -> dict[str, Any]:
    """Return gap/fix commits, unit outcomes, corpus progress, and todo counts."""
    eff_root = root.resolve()
    resolved_db = _resolve_db(eff_root, db_path)
    snap = projection.collect_snapshot(resolved_db, corpus=corpus)

    now_local = datetime.now()
    since_dt = now_local - timedelta(hours=max(0.1, float(hours)))
    since_db = since_dt.strftime(_TS_FMT)
    since_git = since_dt.astimezone().isoformat()

    git_commits: list[str] = []
    last_fix_or_gap = ''
    try:
        raw_last = _run_cmd(
            eff_root,
            'git', 'log', '-1', '--format=%ct %h %s',
            '--extended-regexp', '--grep=^(gap|fix):',
        )
        last_fix_or_gap = raw_last
        raw_window = _run_cmd(
            eff_root,
            'git', 'log',
            f'--since={since_git}',
            '--format=%H %ct %s',
            '--extended-regexp', '--grep=^(gap|fix):',
        )
        git_commits = [ln for ln in raw_window.splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        pass

    unit_counts = {'fix_begin': 0, 'et_commit_gap': 0, 'tdd_commit_src': 0}
    outcomes: dict[str, int] = {}
    conn = _open_ro(resolved_db)
    if conn is not None:
        try:
            canon = store.canonical_corpus_name(corpus) if corpus else None
            c_clause = ' AND corpus = ?' if canon else ''
            c_params: tuple[Any, ...] = (since_db, canon) if canon else (since_db,)
            for kind in ('fix_begin', 'et_commit_gap', 'tdd_commit_src'):
                row = conn.execute(
                    f'SELECT COUNT(*) AS n FROM units WHERE started >= ? AND kind = ?{c_clause}',
                    (since_db, kind, *((canon,) if canon else ())),
                ).fetchone()
                unit_counts[kind] = int(row['n']) if row else 0
            out_rows = conn.execute(
                'SELECT outcome, COUNT(*) AS n FROM units '
                f"WHERE started >= ? AND finished != '' AND kind NOT IN ('wf_enter', 'wf_exit'){c_clause} "
                'GROUP BY outcome',
                c_params,
            ).fetchall()
            outcomes = {str(r['outcome'] or ''): int(r['n']) for r in out_rows}
        finally:
            conn.close()

    return {
        'at': datetime.now().astimezone().isoformat(),
        'window_hours': float(hours),
        'since': since_db,
        'last_fix_or_gap': last_fix_or_gap,
        'window_commits': git_commits,
        'unit_counts': unit_counts,
        'outcomes': outcomes,
        'corpora': snap.get('corpora') or {},
        'todo': snap.get('todo') or {},
    }


def get_incident_evidence(
    root: Path,
    *,
    db_path: Path | str | None = None,
    alert_id: int | None = None,
    workflow_id: str | None = None,
    unit_key: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Gather alert details, matching units, events, git state, and daemon audit."""
    eff_root = root.resolve()
    resolved_db = _resolve_db(eff_root, db_path)

    alert: dict[str, Any] | None = None
    eff_wf = workflow_id
    eff_uk = unit_key
    if alert_id is not None and resolved_db.is_file():
        with store.Store(resolved_db) as s:
            alert = s.alerts.get(int(alert_id))
        if alert is not None:
            if not eff_wf and alert.get('workflow_id'):
                eff_wf = str(alert['workflow_id'])
            if not eff_uk and alert.get('unit_key'):
                eff_uk = str(alert['unit_key'])

    units: list[dict[str, Any]] = []
    events_list: list[dict[str, Any]] = []
    conn = _open_ro(resolved_db)
    if conn is not None:
        try:
            u_clauses: list[str] = []
            u_params: list[Any] = []
            if eff_wf:
                u_clauses.append('(workflow_id = ? OR parent_workflow_id = ?)')
                u_params.extend([eff_wf, eff_wf])
            if eff_uk:
                u_clauses.append('unit_key = ?')
                u_params.append(eff_uk)
            u_where = f"WHERE {' AND '.join(u_clauses)}" if u_clauses else ''
            u_params.append(max(1, int(limit)))
            u_rows = conn.execute(
                f'SELECT rowid AS id, unit_key, workflow_id, run_id, parent_workflow_id, '
                'corpus, stage, kind, status, outcome, attempt, git_commit, started, finished, result_json '
                f'FROM units {u_where} ORDER BY id DESC LIMIT ?',
                u_params,
            ).fetchall()
            for r in u_rows:
                d = dict(r)
                d['result'] = _parse_json_obj(d.pop('result_json', '{}'))
                units.append(d)

            e_clauses = ["kind IN ('unit.heartbeat', 'unit.finish', 'stop.requested', 'agent.tool_call')"]
            e_params: list[Any] = []
            if eff_wf:
                e_clauses.append('workflow_id = ?')
                e_params.append(eff_wf)
            if eff_uk:
                e_clauses.append('unit_key = ?')
                e_params.append(eff_uk)
            e_params.append(max(1, int(limit)))
            e_rows = conn.execute(
                'SELECT id, ts, workflow_id, run_id, unit_key, kind, data_json '
                f"FROM events WHERE {' AND '.join(e_clauses)} ORDER BY id DESC LIMIT ?",
                e_params,
            ).fetchall()
            for r in reversed(e_rows):
                events_list.append({
                    'id': int(r['id']),
                    'ts': r['ts'],
                    'workflow_id': r['workflow_id'],
                    'run_id': r['run_id'],
                    'unit_key': r['unit_key'],
                    'kind': r['kind'],
                    'data': _parse_json_obj(r['data_json']),
                })
        finally:
            conn.close()

    git_info: dict[str, Any] = {}
    try:
        git_info = {
            'head': _run_cmd(eff_root, 'git', 'log', '-1', '--format=%H %s'),
            'recent_commits': _run_cmd(eff_root, 'git', 'log', '-n', '5', '--oneline').splitlines(),
            'status': _run_cmd(
                eff_root, 'git', '--no-optional-locks', 'status', '--short', '--', ':!.pi',
            ).splitlines(),
        }
    except (OSError, subprocess.SubprocessError) as exc:
        git_info = {'error': str(exc)}

    try:
        daemons = daemon.inspect_daemons(repo_root=eff_root)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        daemons = {'error': str(exc)}

    return {
        'db_path': str(resolved_db),
        'alert': alert,
        'workflow_id': eff_wf,
        'unit_key': eff_uk,
        'units': units,
        'events': events_list,
        'git': git_info,
        'daemons': daemons,
    }


def ack_alert(
    root: Path,
    *,
    db_path: Path | str | None = None,
    alert_id: int,
    note: str = '',
) -> dict[str, Any]:
    """Mark an open alert as ``acked`` in ``state.db``."""
    resolved_db = _resolve_db(root.resolve(), db_path)
    if not resolved_db.is_file():
        return {'ok': False, 'error': f'db not found: {resolved_db}'}
    with store.Store(resolved_db) as s:
        row = s.alerts.ack(int(alert_id), note=note)
    if row is None:
        return {'ok': False, 'error': f'alert {alert_id} not found'}
    return {'ok': True, 'alert': row}


def resolve_alert(
    root: Path,
    *,
    db_path: Path | str | None = None,
    alert_id: int,
    resolution: str = '',
) -> dict[str, Any]:
    """Mark an alert as ``resolved`` in ``state.db``."""
    resolved_db = _resolve_db(root.resolve(), db_path)
    if not resolved_db.is_file():
        return {'ok': False, 'error': f'db not found: {resolved_db}'}
    with store.Store(resolved_db) as s:
        row = s.alerts.resolve(int(alert_id), resolution=resolution)
    if row is None:
        return {'ok': False, 'error': f'alert {alert_id} not found'}
    return {'ok': True, 'alert': row}


def get_issues(
    root: Path,
    *,
    db_path: Path | str | None = None,
    status: str = 'active',
    category: str | None = None,
    severity: str | None = None,
    corpus: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """List issues from ``state.db`` filtered by status/category/severity/corpus."""
    resolved_db = _resolve_db(root.resolve(), db_path)
    if not resolved_db.is_file():
        return {
            'db_path': str(resolved_db),
            'count': 0,
            'counts': {
                'total': 0, 'active': 0, 'open': 0, 'in_progress': 0,
                'reproduced': 0, 'fixed': 0, 'wontfix': 0,
            },
            'issues': [],
        }
    with store.Store(resolved_db) as s:
        try:
            rows = s.issues.list(
                status=status,
                category=category,
                severity=severity,
                corpus=corpus,
                limit=limit,
            )
            counts = s.issues.counts()
        except ValueError as exc:
            return {'ok': False, 'error': str(exc), 'db_path': str(resolved_db)}
    return {
        'db_path': str(resolved_db),
        'count': len(rows),
        'counts': counts,
        'issues': rows,
    }


def create_issue(
    root: Path,
    *,
    db_path: Path | str | None = None,
    title: str,
    category: str,
    severity: str = 'medium',
    status: str = 'open',
    corpus: str = '',
    metric: str = '',
    evidence: dict[str, Any] | None = None,
    repro_case: str = '',
    dedupe_key: str = '',
) -> dict[str, Any]:
    """Create (or upsert by active ``dedupe_key``) an issue in ``state.db``."""
    resolved_db = _resolve_db(root.resolve(), db_path)
    if not resolved_db.is_file():
        return {'ok': False, 'error': f'db not found: {resolved_db}'}
    with store.Store(resolved_db) as s:
        try:
            row = s.issues.create(
                title=title,
                category=category,
                severity=severity,
                status=status,
                corpus=corpus,
                metric=metric,
                evidence=evidence,
                repro_case=repro_case,
                dedupe_key=dedupe_key,
            )
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
    return {'ok': True, 'issue': row}


def update_issue(
    root: Path,
    *,
    db_path: Path | str | None = None,
    issue_id: int,
    title: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    corpus: str | None = None,
    metric: str | None = None,
    evidence: dict[str, Any] | None = None,
    repro_case: str | None = None,
    fix_commit: str | None = None,
    resolution: str | None = None,
) -> dict[str, Any]:
    """Update fields on an existing issue in ``state.db``."""
    resolved_db = _resolve_db(root.resolve(), db_path)
    if not resolved_db.is_file():
        return {'ok': False, 'error': f'db not found: {resolved_db}'}
    with store.Store(resolved_db) as s:
        try:
            row = s.issues.update(
                int(issue_id),
                title=title,
                category=category,
                severity=severity,
                status=status,
                corpus=corpus,
                metric=metric,
                evidence=evidence,
                repro_case=repro_case,
                fix_commit=fix_commit,
                resolution=resolution,
            )
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
    if row is None:
        return {'ok': False, 'error': f'issue {issue_id} not found'}
    return {'ok': True, 'issue': row}


def close_issue(
    root: Path,
    *,
    db_path: Path | str | None = None,
    issue_id: int,
    status: str = 'fixed',
    fix_commit: str = '',
    resolution: str = '',
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Close an issue in ``state.db`` as ``fixed`` or ``wontfix``."""
    resolved_db = _resolve_db(root.resolve(), db_path)
    if not resolved_db.is_file():
        return {'ok': False, 'error': f'db not found: {resolved_db}'}
    with store.Store(resolved_db) as s:
        try:
            row = s.issues.close(
                int(issue_id),
                status=status,
                fix_commit=fix_commit,
                resolution=resolution,
                evidence=evidence,
            )
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
    if row is None:
        return {'ok': False, 'error': f'issue {issue_id} not found'}
    return {'ok': True, 'issue': row}


async def _signal_workflows_async(
    root: Path,
    *,
    abort: bool,
    db_path: Path | str | None = None,
    workflow_id: str | None = None,
    all_running: bool = False,
    reason: str = '',
    address: str = DEFAULT_ADDRESS,
    namespace: str = DEFAULT_NAMESPACE,
    task_queue: str = DEFAULT_TASK_QUEUE,
) -> dict[str, Any]:
    from orch.cli import _record_control_signal

    if not workflow_id and not all_running:
        return {
            'ok': False,
            'error': 'specify workflow_id or set all_running=True',
        }
    resolved_db = _resolve_db(root.resolve(), db_path)
    client = await connect_client(address, namespace=namespace)
    targets: list[str] = []
    if workflow_id:
        targets.append(workflow_id)
    else:
        targets.extend(await list_running_workflows(client, task_queue=task_queue))

    if not targets:
        return {'ok': False, 'error': 'no running workflows found', 'targets': []}

    action = 'abort' if abort else 'stop'
    for wf_id in targets:
        if abort:
            await signal_abort(client, wf_id, reason=reason)
        else:
            await signal_stop(client, wf_id, reason=reason)
        _record_control_signal(resolved_db, wf_id, action=action, reason=reason)

    return {'ok': True, 'action': action, 'targets': targets, 'reason': reason}


async def stop_workflow(
    root: Path,
    *,
    db_path: Path | str | None = None,
    workflow_id: str | None = None,
    all_running: bool = False,
    reason: str = '',
    address: str = DEFAULT_ADDRESS,
    namespace: str = DEFAULT_NAMESPACE,
    task_queue: str = DEFAULT_TASK_QUEUE,
) -> dict[str, Any]:
    """Cooperatively request stop on workflow(s) and record ``stop.requested``."""
    return await _signal_workflows_async(
        root,
        abort=False,
        db_path=db_path,
        workflow_id=workflow_id,
        all_running=all_running,
        reason=reason,
        address=address,
        namespace=namespace,
        task_queue=task_queue,
    )


async def abort_workflow(
    root: Path,
    *,
    db_path: Path | str | None = None,
    workflow_id: str | None = None,
    all_running: bool = False,
    reason: str = '',
    address: str = DEFAULT_ADDRESS,
    namespace: str = DEFAULT_NAMESPACE,
    task_queue: str = DEFAULT_TASK_QUEUE,
) -> dict[str, Any]:
    """Abort workflow(s) and record ``stop.requested`` control unit."""
    return await _signal_workflows_async(
        root,
        abort=True,
        db_path=db_path,
        workflow_id=workflow_id,
        all_running=all_running,
        reason=reason,
        address=address,
        namespace=namespace,
        task_queue=task_queue,
    )
