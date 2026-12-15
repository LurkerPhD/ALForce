"""Local supervisor scheduling and evidence checks."""
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edd import patrol, projection, store  # noqa: E402


def test_loop_recovers_locks_and_stops(tmp_path, monkeypatch):
    run = str(uuid4())
    states = iter([OSError('offline'), patrol.RUNNING, patrol.COMPLETED])
    delays = []

    def inspect(root, wf, rid):
        assert patrol.schedule(root, wf, rid, True) == 2
        value = next(states)
        if isinstance(value, Exception):
            raise value
        return dict(status=value, alerts=[])

    monkeypatch.setattr(patrol, 'inspect_run', inspect)
    monkeypatch.setattr(patrol.time, 'sleep', delays.append)
    assert patrol.schedule(tmp_path, 'wf', run) == 0
    assert len(delays) == 2 and all(299 < d <= 300 for d in delays)
    path = tmp_path / '.alforce' / 'patrol' / f'{run}.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r['status'] for r in rows] == ['unknown', patrol.RUNNING, patrol.COMPLETED]
    assert rows[0]['alerts'] == ['offline']


def test_missing_db_and_invalid_run(tmp_path):
    with pytest.raises(ValueError):
        patrol.schedule(tmp_path, 'wf', '../invalid')
    db = store.db_path_for_repo(tmp_path)
    with pytest.raises(FileNotFoundError):
        projection.patrol_evidence(db, 'run', '')
    assert not db.exists()


def test_patrol_run_evidence(tmp_path, monkeypatch):
    db = store.db_path_for_repo(tmp_path)
    db.parent.mkdir(parents=True, exist_ok=True)
    run = str(uuid4())
    ts = '2026-01-01 00:00:00'
    with store.Store(db) as s:
        for i, kind in enumerate(['fix_begin', 'fix_begin', 'et_verify_fails', 'wf_exit']):
            key = f'key-{i}'
            eid = s.units.start(key, workflow_id='wf', run_id=run if i == 3 else str(i),
                                kind=kind, started=ts)
            s.units.finish(key, exec_id=eid, status='completed', finished=ts,
                           result={'exit_code': 1} if i == 3 else {'passed': False})

    info = dict(execution=dict(workflowId='wf', runId=run),
                status=patrol.COMPLETED, startTime='2025-12-30T00:00:00Z')

    def command(root, tool, *args):
        return json.dumps(dict(workflowExecutionInfo=info)) if tool == 'temporal' else ''

    monkeypatch.setattr(patrol, '_command', command)
    result = patrol.inspect_run(tmp_path, 'wf', run)
    assert result['evidence']['exit']['exit_code'] == 1
    assert len(result['alerts']) == 3
    assert projection.patrol_evidence(db, 'other', '2026-01-02')['outcomes'] == []
    assert projection.patrol_evidence(db, 'other', ts)['exit'] is None
    with pytest.raises(ValueError):
        patrol.inspect_run(tmp_path, 'other', run)


def test_pending_visible_separately_and_blocks_completion(tmp_path, monkeypatch):
    from edd import todo_v2
    db = store.db_path_for_repo(tmp_path)
    db.parent.mkdir(parents=True, exist_ok=True)
    with store.Store(db) as s:
        s.todo.replace_all([todo_v2.Entry(id='new', status='pending', kind='unit')],
                           updated='2026-01-01 00:00:00')
        assert s.todo.get('new').status == 'pending'
    run = str(uuid4())
    info = dict(execution=dict(workflowId='wf', runId=run),
                status=patrol.COMPLETED, startTime='2025-12-30T00:00:00Z')
    monkeypatch.setattr(patrol, '_command', lambda root, tool, *args:
                        json.dumps({'workflowExecutionInfo': info}) if tool == 'temporal' else '')
    result = patrol.inspect_run(tmp_path, 'wf', run)
    assert result['todo'] == dict(total=1, open=0, pending=1, done=0, skip=0)
    assert 'Unverified tests at completion' in result['alerts']
