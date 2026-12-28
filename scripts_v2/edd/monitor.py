"""Deterministic ALForce monitor daemon writing deduplicated alerts to ``state.db``."""

from __future__ import annotations

import json
import re
import signal
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from orch import daemon
from orch.signals import DEFAULT_ADDRESS

from . import projection, store, supervisor_api

DEFAULT_INTERVAL_S = 30.0
DEFAULT_PRODUCTIVITY_INTERVAL_S = 300.0
STALL_NO_COMMIT_S = 2700.0
HEARTBEAT_STALE_MODEL_S = 300.0
HEARTBEAT_STALE_TOOL_S = 900.0
AGENT_LONG_NO_ARTIFACT_ELAPSED_S = 1200.0
AGENT_LONG_NO_ARTIFACT_TOOL_CALLS = 80

RUNNING = 'WORKFLOW_EXECUTION_STATUS_RUNNING'
COMPLETED = 'WORKFLOW_EXECUTION_STATUS_COMPLETED'
TERMINAL = {COMPLETED} | {
    'WORKFLOW_EXECUTION_STATUS_' + name
    for name in ('FAILED', 'CANCELED', 'TERMINATED', 'TIMED_OUT', 'CONTINUED_AS_NEW')
}

AUTO_RESOLVE_KINDS = frozenset({
    'daemon_unhealthy',
    'heartbeat_stale',
    'no_effective_output',
    'agent_long_no_artifact',
    'tree_monotonic_violation',
})

# Alerts keyed to an immutable terminal workflow run: once resolved, a later
# sweep over historical runs must not reopen the same incident row.
TERMINAL_ONCE_KINDS = frozenset({
    'workflow_abnormal_exit',
    'tree_monotonic_violation',
})


def _slug(text: str) -> str:
    cleaned = re.sub(r'[^a-zA-Z0-9._-]+', '_', str(text or '')).strip('_')
    return cleaned[:80] or 'item'


def _parse_ts(ts_str: str | None) -> float | None:
    if not ts_str:
        return None
    raw = str(ts_str).strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        return dt.timestamp()
    except ValueError:
        return None


def _has_uncommitted_changes(root: Path, subdir: str) -> bool | None:
    """Return True/False for dirty files under *subdir*, or None if not a git repo."""
    try:
        proc = subprocess.run(
            ['git', 'status', '--porcelain', '--', subdir],
            cwd=root,
            text=True,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return bool(proc.stdout.strip())


def _list_running_workflows(
    root: Path, address: str,
) -> tuple[list[dict[str, Any]], str | None]:
    return supervisor_api._list_temporal_workflows(root, address, status_filter='Running')


def _describe_workflow(
    root: Path, address: str, workflow_id: str, run_id: str | None = None,
) -> dict[str, Any]:
    return supervisor_api._describe_temporal_workflow(root, address, workflow_id, run_id)


def _last_fix_or_gap_commit(root: Path) -> tuple[int, str]:
    try:
        raw = subprocess.run(
            [
                'git', 'log', '-1', '--format=%ct %h %s',
                '--extended-regexp', '--grep=^(gap|fix):',
            ],
            cwd=root,
            text=True,
            check=True,
            capture_output=True,
            timeout=20,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 0, ''
    if not raw:
        return 0, ''
    try:
        return int(raw.split(None, 1)[0]), raw
    except (ValueError, IndexError):
        return 0, raw


def _collect_top_running(
    running_rows: list[dict[str, Any]],
) -> list[dict[str, str]]:
    top: list[dict[str, str]] = []
    for row in running_rows:
        if row.get('parentExecution'):
            continue
        ex = row.get('execution') if isinstance(row.get('execution'), dict) else None
        if not ex:
            continue
        wf_id = str(ex.get('workflowId') or '')
        run_id = str(ex.get('runId') or '')
        start_time = str(row.get('startTime') or ex.get('startTime') or '')
        if wf_id and run_id:
            top.append({
                'workflow_id': wf_id,
                'run_id': run_id,
                'start_time': start_time,
            })
    return top


def inspect_once(
    root: Path,
    *,
    db_path: Path | str | None = None,
    address: str = DEFAULT_ADDRESS,
    check_productivity: bool = True,
    mcp_host: str = supervisor_api.DEFAULT_MCP_HOST,
    mcp_port: int = supervisor_api.DEFAULT_MCP_PORT,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Run one deterministic inspection sweep and update ``state.db`` alerts."""
    eff_root = root.resolve()
    resolved_db = supervisor_api._resolve_db(eff_root, db_path)
    now = float(now_ts if now_ts is not None else time.time())
    now_str = datetime.fromtimestamp(now).strftime('%Y-%m-%d %H:%M:%S')
    errors: list[str] = []
    candidates: list[dict[str, Any]] = []

    with store.Store(resolved_db) as s:
        snap = projection.collect_snapshot(resolved_db)

        running_rows, wf_err = _list_running_workflows(eff_root, address)
        if wf_err:
            errors.append(f'temporal workflow list: {wf_err}')
        top_running = _collect_top_running(running_rows)
        running_run_ids = {w['run_id'] for w in top_running}

        # 1. Daemon health
        daemon_eval_ok = False
        try:
            daemons = daemon.inspect_daemons(repo_root=eff_root)
            daemon_eval_ok = True
            for warn in daemons.get('warnings') or []:
                is_critical = (
                    'no temporal server' in warn
                    or 'no worker' in warn
                    or 'multiple workers' in warn
                )
                candidates.append({
                    'dedupe_key': f'daemon:{_slug(warn)}',
                    'severity': 'critical' if is_critical else 'warning',
                    'kind': 'daemon_unhealthy',
                    'summary': warn,
                    'evidence': {'warning': warn, 'daemons': daemons},
                })
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            errors.append(f'inspect_daemons: {exc}')

        # 2. Heartbeat staleness for active units
        for u in snap.get('active_units') or []:
            ukey = str(u.get('unit_key') or '')
            if not ukey:
                continue
            wid = str(u.get('workflow_id') or '')
            rid = str(u.get('run_id') or '')
            started = str(u.get('started') or '')
            corpus = str(u.get('corpus') or '')
            kind = str(u.get('kind') or '')

            ev_clauses = ['unit_key = ?']
            ev_params: list[Any] = [ukey]
            if rid:
                ev_clauses.append('run_id = ?')
                ev_params.append(rid)
            elif wid:
                ev_clauses.append('workflow_id = ?')
                ev_params.append(wid)
            if started:
                ev_clauses.append('ts >= ?')
                ev_params.append(started)
            ev_where = ' AND '.join(ev_clauses)

            hb_row = s.conn.execute(
                "SELECT ts, data_json FROM events WHERE kind = 'unit.heartbeat' "
                f'AND {ev_where} ORDER BY id DESC LIMIT 1',
                ev_params,
            ).fetchone()
            hdata: dict[str, Any] = {}
            if hb_row is not None:
                try:
                    hdata = json.loads(hb_row['data_json']) if hb_row['data_json'] else {}
                except json.JSONDecodeError:
                    hdata = {}
                state = str(hdata.get('state') or '')
                threshold = (
                    HEARTBEAT_STALE_TOOL_S
                    if state == 'running_tool'
                    else HEARTBEAT_STALE_MODEL_S
                )
                hb_ts = _parse_ts(hb_row['ts'])
                if hb_ts is not None and (now - hb_ts) > threshold:
                    age_s = round(now - hb_ts, 1)
                    candidates.append({
                        'dedupe_key': f'heartbeat_stale:{ukey}',
                        'severity': 'critical',
                        'kind': 'heartbeat_stale',
                        'corpus': corpus,
                        'workflow_id': wid,
                        'run_id': rid,
                        'unit_key': ukey,
                        'summary': (
                            f'Unit {ukey} heartbeat stale ({age_s}s > {int(threshold)}s, '
                            f'state={state or "unknown"})'
                        ),
                        'evidence': {
                            'age_s': age_s,
                            'threshold_s': threshold,
                            'heartbeat_ts': hb_row['ts'],
                            'heartbeat': hdata,
                        },
                    })
            elif kind in ('et_agent', 'tdd_agent_fix'):
                started_ts = _parse_ts(started)
                elapsed = (now - started_ts) if started_ts is not None else float(u.get('elapsed_s') or 0.0)
                if elapsed > HEARTBEAT_STALE_MODEL_S:
                    candidates.append({
                        'dedupe_key': f'heartbeat_stale:{ukey}',
                        'severity': 'critical',
                        'kind': 'heartbeat_stale',
                        'corpus': corpus,
                        'workflow_id': wid,
                        'run_id': rid,
                        'unit_key': ukey,
                        'summary': (
                            f'Active agent unit {ukey} emitted no heartbeat '
                            f'for {round(elapsed, 1)}s'
                        ),
                        'evidence': {
                            'elapsed_s': round(elapsed, 1),
                            'threshold_s': HEARTBEAT_STALE_MODEL_S,
                            'kind': kind,
                        },
                    })

            if kind in ('et_agent', 'tdd_agent_fix'):
                started_ts = _parse_ts(started)
                wall_elapsed = (now - started_ts) if started_ts is not None else 0.0
                hb_elapsed = hdata.get('elapsed_s')
                elapsed_s = float(
                    hb_elapsed if hb_elapsed is not None else (wall_elapsed or u.get('elapsed_s') or 0.0)
                )
                hb_calls = hdata.get('tool_calls')
                if hb_calls is not None:
                    tool_calls = int(hb_calls)
                else:
                    tc_row = s.conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM events WHERE kind = 'agent.tool_call' AND {ev_where}",
                        ev_params,
                    ).fetchone()
                    tool_calls = int(tc_row['cnt']) if tc_row is not None else 0

                if (
                    elapsed_s >= AGENT_LONG_NO_ARTIFACT_ELAPSED_S
                    or tool_calls >= AGENT_LONG_NO_ARTIFACT_TOOL_CALLS
                ):
                    target_dir = 'tests' if kind == 'et_agent' else 'src'
                    if _has_uncommitted_changes(eff_root, target_dir) is False:
                        candidates.append({
                            'dedupe_key': f'agent_no_artifact:{ukey}',
                            'severity': 'warning',
                            'kind': 'agent_long_no_artifact',
                            'corpus': corpus,
                            'workflow_id': wid,
                            'run_id': rid,
                            'unit_key': ukey,
                            'summary': (
                                f'Active {kind} {ukey} running {int(elapsed_s // 60)}m '
                                f'({tool_calls} tool calls) with no changes in {target_dir}/ '
                                'yet — supervisor review advised'
                            ),
                            'evidence': {
                                'kind': kind,
                                'target_dir': target_dir,
                                'elapsed_s': round(elapsed_s, 1),
                                'tool_calls': tool_calls,
                                'elapsed_threshold_s': AGENT_LONG_NO_ARTIFACT_ELAPSED_S,
                                'tool_calls_threshold': AGENT_LONG_NO_ARTIFACT_TOOL_CALLS,
                                'advisory_only': True,
                                'recommended_action': 'inspect_trace_and_decide',
                            },
                        })

        # 3. Recently finished top-level workflows (exit status / todo gate)
        cutoff = (datetime.fromtimestamp(now) - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
        entered_rows = s.conn.execute(
            'SELECT workflow_id, run_id, corpus, MAX(started) AS started, MAX(id) AS enter_id '
            "FROM units WHERE kind = 'wf_enter' AND parent_workflow_id = '' AND run_id != '' "
            'AND started >= ? GROUP BY run_id ORDER BY enter_id DESC LIMIT 10',
            (cutoff,),
        ).fetchall()
        for idx, er in enumerate(entered_rows):
            wid = str(er['workflow_id'])
            rid = str(er['run_id'])
            corpus = str(er['corpus'] or '')
            if rid in running_run_ids:
                continue
            try:
                desc = _describe_workflow(eff_root, address, wid, rid)
                info = desc.get('workflowExecutionInfo') or {}
                status = str(info.get('status') or '')
                if status == RUNNING:
                    top_running.append({
                        'workflow_id': wid,
                        'run_id': rid,
                        'start_time': str(info.get('startTime') or er['started'] or ''),
                    })
                    running_run_ids.add(rid)
                    continue
                if status not in (RUNNING, COMPLETED):
                    candidates.append({
                        'dedupe_key': f'wf_exit:{rid}:{_slug(status or "unknown")}',
                        'severity': 'critical',
                        'kind': 'workflow_abnormal_exit',
                        'corpus': corpus,
                        'workflow_id': wid,
                        'run_id': rid,
                        'summary': f'Workflow {wid} ended with status {status}',
                        'evidence': {'status': status, 'workflowExecutionInfo': info},
                    })
                    continue

                started_ts = _parse_ts(info.get('startTime')) or _parse_ts(er['started']) or 0.0
                since_local = (
                    datetime.fromtimestamp(started_ts).strftime('%Y-%m-%d %H:%M:%S')
                    if started_ts > 0
                    else str(er['started'] or '')
                )
                evidence = projection.workflow_evidence(resolved_db, rid, since_local)
                outcome = evidence.get('exit')
                is_paused = bool(
                    outcome
                    and outcome.get('status') == 'paused'
                    and outcome.get('exit_code') == 76
                )
                is_clean_complete = bool(
                    outcome
                    and outcome.get('status') == 'completed'
                    and outcome.get('exit_code') == 0
                )
                if not (is_clean_complete or is_paused):
                    candidates.append({
                        'dedupe_key': f'wf_exit:{rid}:bad_exit',
                        'severity': 'critical',
                        'kind': 'workflow_abnormal_exit',
                        'corpus': corpus,
                        'workflow_id': wid,
                        'run_id': rid,
                        'summary': f'Workflow {wid} completed without successful wf_exit',
                        'evidence': {'status': status, 'exit': outcome},
                    })
                if idx == 0 and is_clean_complete and not top_running:
                    todo = snap.get('todo') or {}
                    if int(todo.get('open') or 0) > 0:
                        candidates.append({
                            'dedupe_key': f'wf_exit:{rid}:open_todo',
                            'severity': 'critical',
                            'kind': 'workflow_abnormal_exit',
                            'corpus': corpus,
                            'workflow_id': wid,
                            'run_id': rid,
                            'summary': f'Open todo entries ({todo["open"]}) remain at workflow completion',
                            'evidence': {'todo': todo},
                        })
                    if int(todo.get('pending') or 0) > 0:
                        candidates.append({
                            'dedupe_key': f'wf_exit:{rid}:pending_todo',
                            'severity': 'critical',
                            'kind': 'workflow_abnormal_exit',
                            'corpus': corpus,
                            'workflow_id': wid,
                            'run_id': rid,
                            'summary': f'Unverified pending todo entries ({todo["pending"]}) at completion',
                            'evidence': {'todo': todo},
                        })
            except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
                errors.append(f'describe {wid}/{rid}: {exc}')

        # 4. Periodic productivity & loop checks on running top-level workflows
        prod_eval_ok = False
        if check_productivity and not wf_err:
            prod_eval_ok = True
            last_commit_ts, last_commit_line = _last_fix_or_gap_commit(eff_root)
            for wf in top_running:
                wid = wf['workflow_id']
                rid = wf['run_id']
                start_str = wf.get('start_time') or ''
                started_ts = _parse_ts(start_str)
                if started_ts is None:
                    try:
                        desc = _describe_workflow(eff_root, address, wid, rid)
                        info = desc.get('workflowExecutionInfo') or {}
                        started_ts = _parse_ts(info.get('startTime'))
                    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
                        errors.append(f'describe start {wid}/{rid}: {exc}')
                        started_ts = None

                corpus_row = s.conn.execute(
                    "SELECT corpus FROM units WHERE run_id = ? AND corpus != '' ORDER BY id DESC LIMIT 1",
                    (rid,),
                ).fetchone()
                corpus = str(corpus_row['corpus']) if corpus_row is not None else ''

                if started_ts is not None:
                    last_activity = max(started_ts, float(last_commit_ts))
                    idle_commit_s = now - last_activity
                    if idle_commit_s >= STALL_NO_COMMIT_S:
                        candidates.append({
                            'dedupe_key': f'no_commit_45m:{rid}',
                            'severity': 'warning',
                            'kind': 'no_effective_output',
                            'corpus': corpus,
                            'workflow_id': wid,
                            'run_id': rid,
                            'summary': (
                                f'No gap/fix commit for {int(idle_commit_s // 60)}m '
                                f'during {wid}'
                            ),
                            'evidence': {
                                'idle_s': round(idle_commit_s, 1),
                                'last_fix_or_gap': last_commit_line,
                            },
                        })
                    since_local = datetime.fromtimestamp(started_ts).strftime('%Y-%m-%d %H:%M:%S')
                else:
                    since_local = ''

                evidence = projection.workflow_evidence(resolved_db, rid, since_local)
                fixes = evidence.get('fixes') or []
                for a, b in zip(fixes, fixes[1:]):
                    if not a['has_gap'] and not b['has_gap']:
                        pair_id = max(int(a['last_id']), int(b['last_id']))
                        candidates.append({
                            'dedupe_key': f'consecutive_empty_fixes:{rid}:{pair_id}',
                            'severity': 'warning',
                            'kind': 'consecutive_empty_fixes',
                            'corpus': corpus,
                            'workflow_id': wid,
                            'run_id': rid,
                            'summary': 'Consecutive Fix runs without a recorded gap commit',
                            'evidence': {'fixes': fixes},
                        })
                        break
                if evidence.get('outcomes') == ['not_passed'] * 3:
                    candidates.append({
                        'dedupe_key': f'consecutive_not_passed:{rid}',
                        'severity': 'warning',
                        'kind': 'consecutive_not_passed',
                        'corpus': corpus,
                        'workflow_id': wid,
                        'run_id': rid,
                        'summary': 'Three consecutive not_passed unit outcomes',
                        'evidence': {'outcomes': evidence['outcomes']},
                    })

        # 4b. Workflow tree chronological monotonicity guardrail (when productivity due)
        mono_eval_ok = False
        if check_productivity and resolved_db.is_file():
            try:
                from util import check_tree_monotonic

                mono_viols = check_tree_monotonic.check_db(resolved_db)
                mono_eval_ok = True
                if mono_viols:
                    unresolved = [
                        v for v in mono_viols
                        if not s.alerts.has_resolved(
                            f"tree_monotonic:{_slug(v.get('prev_unit_key', ''))}"
                        )
                    ]
                    if unresolved:
                        v0 = unresolved[0]
                        candidates.append({
                            'dedupe_key': f"tree_monotonic:{_slug(v0.get('prev_unit_key', ''))}",
                            'severity': 'critical',
                            'kind': 'tree_monotonic_violation',
                            'corpus': '',
                            'workflow_id': '',
                            'run_id': '',
                            'summary': (
                                f"Workflow tree monotonic check failed ({len(unresolved)} inversions): "
                                f"{v0['prev_ts']} -> {v0['curr_ts']}"
                            ),
                            'evidence': {
                                'count': len(unresolved),
                                'violations': unresolved[:10],
                            },
                        })
            except (OSError, sqlite3.Error, ValueError) as exc:
                errors.append(f'tree_monotonic: {exc}')

        # 5. Upsert all triggered alerts & auto-resolve cleared transient ones
        upserted: list[dict[str, Any]] = []
        active_auto_keys: set[str] = set()
        for item in candidates:
            if item['kind'] in TERMINAL_ONCE_KINDS and s.alerts.has_resolved(item['dedupe_key']):
                continue
            res = s.alerts.upsert_open(ts=now_str, **item)
            upserted.append({
                'id': res['id'],
                'kind': res['kind'],
                'severity': res['severity'],
                'status': res['status'],
                'is_new': res['is_new'],
                'occurrences': res['occurrences'],
                'summary': res['summary'],
            })
            if item['kind'] in AUTO_RESOLVE_KINDS:
                active_auto_keys.add(item['dedupe_key'])

        eval_auto_kinds: set[str] = {'heartbeat_stale', 'agent_long_no_artifact'}
        if daemon_eval_ok:
            eval_auto_kinds.add('daemon_unhealthy')
        if prod_eval_ok:
            eval_auto_kinds.add('no_effective_output')
        if mono_eval_ok:
            eval_auto_kinds.add('tree_monotonic_violation')

        auto_resolved = s.alerts.resolve_absent_kinds(
            active_auto_keys,
            auto_resolve_kinds=eval_auto_kinds,
            ts=now_str,
        )
        active_alerts = s.alerts.list(status='active', limit=50)

    return {
        'at': datetime.fromtimestamp(now).astimezone().isoformat(),
        'mcp_url': f'http://{mcp_host}:{int(mcp_port)}{supervisor_api.DEFAULT_MCP_PATH}',
        'running_workflows': [w['workflow_id'] for w in top_running],
        'active_alerts_count': len(active_alerts),
        'upserted': upserted,
        'auto_resolved': auto_resolved,
        'errors': errors,
    }


def run_monitor(
    root: Path,
    *,
    db_path: Path | str | None = None,
    address: str = DEFAULT_ADDRESS,
    interval_s: float = DEFAULT_INTERVAL_S,
    productivity_interval_s: float = DEFAULT_PRODUCTIVITY_INTERVAL_S,
    once: bool = False,
    mcp_host: str = supervisor_api.DEFAULT_MCP_HOST,
    mcp_port: int = supervisor_api.DEFAULT_MCP_PORT,
) -> int:
    """Run deterministic monitor sweeps until stopped (or once when *once=True*)."""
    stop_requested = False

    def _on_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    old_term = signal.signal(signal.SIGTERM, _on_signal)
    old_int = signal.signal(signal.SIGINT, _on_signal)
    last_prod = -float('inf')
    eff_interval = max(1.0, float(interval_s))
    eff_prod_interval = max(eff_interval, float(productivity_interval_s))

    try:
        while not stop_requested:
            now_mono = time.monotonic()
            prod_due = once or ((now_mono - last_prod) >= eff_prod_interval)
            try:
                summary = inspect_once(
                    root,
                    db_path=db_path,
                    address=address,
                    check_productivity=prod_due,
                    mcp_host=mcp_host,
                    mcp_port=mcp_port,
                )
            except (OSError, subprocess.SubprocessError, sqlite3.Error, ValueError) as exc:
                summary = {
                    'at': datetime.now().astimezone().isoformat(),
                    'errors': [str(exc)],
                    'active_alerts_count': 0,
                    'upserted': [],
                    'auto_resolved': 0,
                }
            if prod_due:
                last_prod = now_mono
            print(json.dumps(summary, ensure_ascii=False), flush=True)
            if once or stop_requested:
                break
            sleep_until = time.monotonic() + eff_interval
            while not stop_requested:
                rem = sleep_until - time.monotonic()
                if rem <= 0:
                    break
                time.sleep(min(0.5, rem))
        return 0
    finally:
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGINT, old_int)
