"""Unit tests for the read-only ``wait-event`` receipt watcher."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import alforce_cli  # noqa: E402
from edd import store, wait_event  # noqa: E402


def _make_db(tmp_path: Path) -> Path:
    db_path = tmp_path / 'state.db'
    with store.Store(db_path):
        pass
    return db_path


def _insert_unit(
    db_path: Path,
    *,
    unit_key: str,
    workflow_id: str,
    parent_workflow_id: str = '',
    corpus: str = 'dftbplus',
    stage: str = 'runtime',
    kind: str = 'u_bisect_batch_bench_classify',
    status: str = 'completed',
    outcome: str = 'ok',
) -> int:
    with store.Store(db_path) as s:
        cur = s.conn.execute(
            'INSERT INTO units ('
            'unit_key, workflow_id, run_id, parent_workflow_id, corpus, '
            'stage, kind, status, outcome, attempt, started, finished'
            ") VALUES (?, ?, 'r1', ?, ?, ?, ?, ?, ?, 1, 't0', 't1')",
            (unit_key, workflow_id, parent_workflow_id, corpus, stage, kind, status, outcome),
        )
        s.conn.commit()
        return int(cur.lastrowid)


def _insert_alert(
    db_path: Path,
    *,
    dedupe_key: str,
    severity: str = 'critical',
    kind: str = 'workflow_abnormal_exit',
    corpus: str = 'dftbplus',
    workflow_id: str = 'wf-1',
    status: str = 'open',
    summary: str = 'boom',
) -> int:
    with store.Store(db_path) as s:
        cur = s.conn.execute(
            'INSERT INTO alerts ('
            'dedupe_key, severity, kind, corpus, workflow_id, run_id, '
            'unit_key, status, summary, evidence_json, occurrences, created_at, updated_at'
            ") VALUES (?, ?, ?, ?, ?, 'r1', '', ?, ?, '{}', 1, 't0', 't0')",
            (dedupe_key, severity, kind, corpus, workflow_id, status, summary),
        )
        s.conn.commit()
        return int(cur.lastrowid)


def test_wf_exit_wakes_immediately(tmp_path: Path):
    db_path = _make_db(tmp_path)
    wm_u, wm_a = wait_event.current_watermarks(db_path)
    _insert_unit(
        db_path,
        unit_key='wf:exit:wf-1:r1',
        workflow_id='wf-1',
        kind='wf_exit',
        status='failed',
        outcome='failed',
    )
    ev = wait_event.poll_once(
        db_path,
        workflow_id='wf-1',
        corpus='dftbplus',
        since_unit_id=wm_u,
        since_alert_id=wm_a,
    )
    assert ev is not None
    assert ev['event'] == 'unit'
    assert ev['kind'] == 'wf_exit'
    assert ev['workflow_id'] == 'wf-1'


def test_abnormal_child_unit_wakes_parent_watcher(tmp_path: Path):
    db_path = _make_db(tmp_path)
    wm_u, wm_a = wait_event.current_watermarks(db_path)
    for st_name in ('aborted', 'failed', 'crashed'):
        uid = _insert_unit(
            db_path,
            unit_key=f'bisect:batch_bench:{st_name}',
            workflow_id='child-wf',
            parent_workflow_id='parent-wf',
            status=st_name,
            outcome=st_name,
        )
        ev = wait_event.poll_once(
            db_path,
            workflow_id='parent-wf',
            corpus='dftbplus',
            since_unit_id=uid - 1,
            since_alert_id=wm_a,
        )
        assert ev is not None
        assert ev['event'] == 'unit'
        assert ev['status'] == st_name
        assert ev['parent_workflow_id'] == 'parent-wf'
    assert wm_u == 0


def test_stage_gate_wakes_immediately(tmp_path: Path):
    db_path = _make_db(tmp_path)
    wm_u, wm_a = wait_event.current_watermarks(db_path)
    _insert_unit(
        db_path,
        unit_key='edd:stage_pass:dftbplus:build',
        workflow_id='wf-1',
        kind='stage_gate',
        status='completed',
        outcome='ok',
    )
    ev = wait_event.poll_once(
        db_path,
        workflow_id='wf-1',
        corpus='dftbplus',
        since_unit_id=wm_u,
        since_alert_id=wm_a,
    )
    assert ev is not None
    assert ev['event'] == 'unit'
    assert ev['kind'] == 'stage_gate'


def test_open_alert_wakes_and_ignores_old_or_resolved_alerts(tmp_path: Path):
    db_path = _make_db(tmp_path)
    _insert_alert(db_path, dedupe_key='old', corpus='dftbplus', workflow_id='wf-1', status='open')
    wm_u, wm_a = wait_event.current_watermarks(db_path)

    # Resolved alert after watermark must not wake.
    _insert_alert(
        db_path, dedupe_key='res', corpus='dftbplus', workflow_id='wf-1', status='resolved'
    )
    # Open alert for an unrelated workflow/corpus must not wake.
    _insert_alert(
        db_path, dedupe_key='other', corpus='mystran', workflow_id='wf-other', status='open'
    )
    assert (
        wait_event.poll_once(
            db_path,
            workflow_id='wf-1',
            corpus='dftbplus',
            since_unit_id=wm_u,
            since_alert_id=wm_a,
        )
        is None
    )

    # Global empty-corpus/empty-workflow alert (e.g. daemon_unhealthy) wakes immediately.
    _insert_alert(
        db_path,
        dedupe_key='daemon',
        kind='daemon_unhealthy',
        corpus='',
        workflow_id='',
        status='open',
        summary='worker down',
    )
    ev = wait_event.poll_once(
        db_path,
        workflow_id='wf-1',
        corpus='dftbplus',
        since_unit_id=wm_u,
        since_alert_id=wm_a,
    )
    assert ev is not None
    assert ev['event'] == 'alert'
    assert ev['kind'] == 'daemon_unhealthy'

    # Matching corpus/workflow open alert wakes immediately.
    wm_u2, wm_a2 = wait_event.current_watermarks(db_path)
    _insert_alert(
        db_path,
        dedupe_key='match',
        kind='no_effective_output',
        corpus='dftbplus',
        workflow_id='wf-1',
        status='open',
        summary='idle',
    )
    ev2 = wait_event.poll_once(
        db_path,
        workflow_id='wf-1',
        corpus='dftbplus',
        since_unit_id=wm_u2,
        since_alert_id=wm_a2,
    )
    assert ev2 is not None
    assert ev2['event'] == 'alert'
    assert ev2['kind'] == 'no_effective_output'


def test_cli_wait_event_timeout_and_receipt_exit_codes(tmp_path: Path, capsys):
    db_path = _make_db(tmp_path)
    rc_timeout = alforce_cli.main([
        'wait-event',
        '--db', str(db_path),
        '--workflow-id', 'wf-1',
        '--corpus', 'dftbplus',
        '--poll-interval', '0.05',
        '--max-wait', '0.12',
    ])
    assert rc_timeout == 124
    out_timeout = json.loads(capsys.readouterr().out)
    assert out_timeout['event'] == 'timeout'

    wm_u, wm_a = wait_event.current_watermarks(db_path)
    _insert_unit(
        db_path,
        unit_key='wf:exit:wf-1:r1',
        workflow_id='wf-1',
        kind='wf_exit',
        status='completed',
        outcome='ok',
    )
    rc_ok = alforce_cli.main([
        'wait-event',
        '--db', str(db_path),
        '--workflow-id', 'wf-1',
        '--corpus', 'dftbplus',
        '--since-unit-id', str(wm_u),
        '--since-alert-id', str(wm_a),
        '--poll-interval', '0.05',
        '--max-wait', '1.0',
    ])
    assert rc_ok == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok['event'] == 'unit'
    assert out_ok['kind'] == 'wf_exit'
