"""Read-only receipt-event waiter for ``.alforce/state.db``.

Blocks until a matching ``units`` receipt (``wf_exit``, ``stage_gate``, or
abnormal terminal status ``aborted``/``failed``/``crashed``) or a newly opened
``alerts`` row appears after the caller's watermarks. Never writes to the DB.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

_ABNORMAL_UNIT_STATUSES = ('aborted', 'failed', 'crashed')


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(
        f'file:{Path(db_path).resolve()}?mode=ro',
        uri=True,
        timeout=5.0,
    )
    conn.row_factory = sqlite3.Row
    return conn


def current_watermarks(db_path: Path) -> tuple[int, int]:
    """Return ``(max_unit_id, max_alert_id)`` from *db_path* (0 when empty)."""
    conn = _connect_ro(db_path)
    try:
        u_row = conn.execute('SELECT COALESCE(MAX(id), 0) AS m FROM units').fetchone()
        a_row = conn.execute('SELECT COALESCE(MAX(id), 0) AS m FROM alerts').fetchone()
        return int(u_row['m'] if u_row else 0), int(a_row['m'] if a_row else 0)
    finally:
        conn.close()


def poll_once(
    db_path: Path,
    *,
    workflow_id: str | None = None,
    corpus: str | None = None,
    since_unit_id: int = 0,
    since_alert_id: int = 0,
) -> dict[str, Any] | None:
    """Check once for a new receipt event strictly after the given watermarks."""
    conn = _connect_ro(db_path)
    try:
        unit_clauses = [
            'id > ?',
            (
                "(kind = 'wf_exit' OR kind = 'stage_gate' "
                f"OR status IN ({', '.join('?' for _ in _ABNORMAL_UNIT_STATUSES)}))"
            ),
        ]
        unit_params: list[Any] = [int(since_unit_id), *_ABNORMAL_UNIT_STATUSES]
        if workflow_id:
            unit_clauses.append('(workflow_id = ? OR parent_workflow_id = ?)')
            unit_params.extend([workflow_id, workflow_id])
        elif corpus:
            unit_clauses.append('corpus = ?')
            unit_params.append(corpus)

        u_sql = (
            'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
            'corpus, stage, kind, status, outcome, attempt, finished '
            f"FROM units WHERE {' AND '.join(unit_clauses)} "
            'ORDER BY id ASC LIMIT 1'
        )
        u_row = conn.execute(u_sql, unit_params).fetchone()
        if u_row is not None:
            return {
                'event': 'unit',
                'id': int(u_row['id']),
                'unit_key': str(u_row['unit_key']),
                'workflow_id': str(u_row['workflow_id']),
                'run_id': str(u_row['run_id']),
                'parent_workflow_id': str(u_row['parent_workflow_id']),
                'corpus': str(u_row['corpus']),
                'stage': str(u_row['stage']),
                'kind': str(u_row['kind']),
                'status': str(u_row['status']),
                'outcome': str(u_row['outcome']),
                'attempt': int(u_row['attempt']),
                'finished': str(u_row['finished']),
            }

        alert_clauses = ['id > ?', "status = 'open'"]
        alert_params: list[Any] = [int(since_alert_id)]
        if workflow_id:
            alert_clauses.append("(workflow_id = ? OR workflow_id = '')")
            alert_params.append(workflow_id)
        if corpus:
            alert_clauses.append("(corpus = ? OR corpus = '')")
            alert_params.append(corpus)

        a_sql = (
            'SELECT id, severity, kind, corpus, workflow_id, run_id, '
            'unit_key, status, summary, created_at '
            f"FROM alerts WHERE {' AND '.join(alert_clauses)} "
            'ORDER BY id ASC LIMIT 1'
        )
        a_row = conn.execute(a_sql, alert_params).fetchone()
        if a_row is not None:
            return {
                'event': 'alert',
                'id': int(a_row['id']),
                'severity': str(a_row['severity']),
                'kind': str(a_row['kind']),
                'corpus': str(a_row['corpus']),
                'workflow_id': str(a_row['workflow_id']),
                'run_id': str(a_row['run_id']),
                'unit_key': str(a_row['unit_key']),
                'status': str(a_row['status']),
                'summary': str(a_row['summary']),
                'created_at': str(a_row['created_at']),
            }
        return None
    finally:
        conn.close()


def wait_for_event(
    db_path: Path,
    *,
    workflow_id: str | None = None,
    corpus: str | None = None,
    since_unit_id: int | None = None,
    since_alert_id: int | None = None,
    poll_interval: float = 2.0,
    max_wait: float = 0.0,
) -> dict[str, Any] | None:
    """Wait until a matching receipt event arrives or *max_wait* seconds elapse."""
    interval = max(0.05, float(poll_interval))
    if since_unit_id is None or since_alert_id is None:
        wm_unit, wm_alert = current_watermarks(db_path)
        u_wm = wm_unit if since_unit_id is None else int(since_unit_id)
        a_wm = wm_alert if since_alert_id is None else int(since_alert_id)
    else:
        u_wm = int(since_unit_id)
        a_wm = int(since_alert_id)

    deadline = (time.monotonic() + float(max_wait)) if float(max_wait) > 0 else None
    while True:
        try:
            ev = poll_once(
                db_path,
                workflow_id=workflow_id,
                corpus=corpus,
                since_unit_id=u_wm,
                since_alert_id=a_wm,
            )
        except sqlite3.OperationalError as exc:
            if 'locked' not in str(exc).lower() and 'busy' not in str(exc).lower():
                raise
            ev = None
        if ev is not None:
            return ev
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(interval, remaining))
        else:
            time.sleep(interval)
