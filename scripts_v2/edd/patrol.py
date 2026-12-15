"""Read-only, run-scoped Temporal checks with repository-wide progress evidence."""
from __future__ import annotations

import fcntl
import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from uuid import UUID

from . import projection, store

PERIOD = 300
RUNNING = 'WORKFLOW_EXECUTION_STATUS_RUNNING'
COMPLETED = 'WORKFLOW_EXECUTION_STATUS_COMPLETED'


TERMINAL = {COMPLETED} | {
    'WORKFLOW_EXECUTION_STATUS_' + name for name in
    ('FAILED', 'CANCELED', 'TERMINATED', 'TIMED_OUT', 'CONTINUED_AS_NEW')
}


def _command(root: Path, *args: str) -> str:
    return subprocess.run(args, cwd=root, check=True, text=True,
                          capture_output=True, timeout=20).stdout.strip()


def inspect_run(root: Path, workflow_id: str, run_id: str) -> dict:
    raw = _command(root, 'temporal', 'workflow', 'describe', '--workflow-id',
                   workflow_id, '--run-id', run_id, '-o', 'json')
    info = json.loads(raw)['workflowExecutionInfo']
    status = info['status']
    if (info['execution']['runId'] != run_id or
            info['execution']['workflowId'] != workflow_id or
            status not in TERMINAL | {RUNNING}):
        raise ValueError('Unexpected Temporal execution or status')
    started = datetime.fromisoformat(info['startTime']).timestamp()
    snap = projection.collect_snapshot(store.db_path_for_repo(root))
    if not snap['db_exists']:
        raise FileNotFoundError(snap['db_path'])
    alerts = []
    if status not in (RUNNING, COMPLETED):
        alerts.append(status)
    active = [{k: u[k] for k in ('id', 'workflow_id', 'unit_key', 'kind', 'elapsed_s')}
              for u in snap['active_units']]
    heartbeat = snap['latest_heartbeat']
    if heartbeat and any(u['unit_key'] == heartbeat['unit_key'] for u in active):
        if time.time() - datetime.fromisoformat(heartbeat['ts']).timestamp() > PERIOD:
            alerts.append('Check heartbeat age')
    log = _command(root, 'git', 'log', '-1', '--format=%ct %h %s',
                   '--extended-regexp', '--grep=^(gap|fix):')
    last = max(started, int(log.split()[0]) if log else 0)
    if status == RUNNING and time.time() - last >= 2700:
        alerts.append('No gap/fix commit for 45 min: check build and regression progress')
    recent = snap['recent_units']
    evidence = projection.patrol_evidence(
        store.db_path_for_repo(root), run_id,
        datetime.fromtimestamp(started).strftime('%Y-%m-%d %H:%M:%S'),
    )
    if status == COMPLETED:
        outcome = evidence['exit']
        if not outcome or outcome.get('exit_code') != 0 or outcome.get('status') != 'completed':
            alerts.append('Check missing or unsuccessful workflow exit')
    fixes = evidence['fixes']
    if any(not a['has_gap'] and not b['has_gap'] for a, b in zip(fixes, fixes[1:])):
        alerts.append('Check consecutive Fix runs without a recorded gap commit')
    if evidence['outcomes'] == ['not_passed'] * 3:
        alerts.append('Three consecutive not_passed outcomes')
    todo = {k: snap['todo'][k] for k in ('total', 'open', 'pending', 'done', 'skip')}
    if status == COMPLETED and todo['open']:
        alerts.append('Open todo entries at completion')
    if status == COMPLETED and todo['pending']:
        alerts.append('Unverified tests at completion')
    return dict(status=status, head=_command(root, 'git', 'rev-parse', 'HEAD'),
                evidence=evidence, last_fix_or_gap=log, active=active, heartbeat=heartbeat, todo=todo,
                recent=[(u['id'], u['kind'], u['status'], u['outcome']) for u in recent],
                alerts=alerts)


def schedule(root: Path, workflow_id: str, run_id: str, once: bool = False) -> int:
    run_id = str(UUID(run_id))
    folder = root / '.alforce' / 'patrol'
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f'{run_id}.jsonl').open('a', encoding='utf-8') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Patrol already active for this run', file=sys.stderr)
            return 2
        while True:
            start = time.monotonic()
            try:
                result = inspect_run(root, workflow_id, run_id)
            except (OSError, subprocess.SubprocessError, sqlite3.Error, ValueError, KeyError) as exc:
                result = dict(status='unknown', alerts=[str(exc)])
            line = json.dumps(dict(at=datetime.now().astimezone().isoformat(),
                                   workflow_id=workflow_id, run_id=run_id, **result),
                              ensure_ascii=False)
            print(line, file=stream, flush=True)
            print(line, flush=True)
            if once or result['status'] not in (RUNNING, 'unknown'):
                return int(bool(result['alerts']))
            time.sleep(max(0, PERIOD - (time.monotonic() - start)))
