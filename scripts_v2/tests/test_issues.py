"""Unit tests for the parallel ``issues`` table, CLI, projection, and supervisor API."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPTS_V2 = Path(__file__).resolve().parents[1]
_REPO_ROOT = _SCRIPTS_V2.parent
if str(_SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_V2))

import alforce_cli  # noqa: E402
from edd import projection, store, supervisor_api, watch  # noqa: E402


def test_issues_repo_crud_dedupe_and_validation(tmp_path: Path) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with store.Store(db_path) as s:
        assert s.check() == []
        assert s.issues.counts() == {
            'total': 0, 'active': 0, 'open': 0, 'in_progress': 0,
            'reproduced': 0, 'fixed': 0, 'wontfix': 0,
        }

        created = s.issues.create(
            title='Local intrinsic allocatable leaks on return',
            category='memory',
            severity='critical',
            corpus='build_wannier90',
            metric='rss=77.4x (16831.6/217.5 MiB)',
            evidence={'fort_rss_mib': 217.5, 'cpp_rss_mib': 16831.6},
            dedupe_key='memory:local_allocatable_leak',
            ts='2026-12-26 13:00:00',
        )
        assert created['is_new'] is True
        assert created['corpus'] == 'wannier90'
        assert created['status'] == 'open'
        assert created['closed_at'] == ''
        iid = created['id']

        # Idempotent upsert on active dedupe_key merges evidence and preserves ID
        upserted = s.issues.create(
            title='Local intrinsic allocatable leaks on scope exit',
            category='memory',
            severity='critical',
            corpus='wannier90',
            metric='rss=77.4x',
            evidence={'valgrind_lost_mib': 76.7},
            dedupe_key='memory:local_allocatable_leak',
            ts='2026-12-26 13:05:00',
        )
        assert upserted['is_new'] is False
        assert upserted['id'] == iid
        assert upserted['evidence'] == {
            'fort_rss_mib': 217.5,
            'cpp_rss_mib': 16831.6,
            'valgrind_lost_mib': 76.7,
        }

        # Update status to reproduced + attach repro case
        upd = s.issues.update(
            iid,
            status='reproduced',
            repro_case='tests/e2e_single/gap_local_alloc_leak.f90',
            ts='2026-12-26 13:10:00',
        )
        assert upd is not None
        assert upd['status'] == 'reproduced'
        assert upd['repro_case'] == 'tests/e2e_single/gap_local_alloc_leak.f90'
        assert upd['closed_at'] == ''

        # Close issue as fixed
        closed = s.issues.close(
            iid,
            status='fixed',
            fix_commit='deadbeef1234',
            resolution='Emit deallocate in bound_final.emit_scope_exit_cleanup',
            evidence={'after_cpp_rss_mib': 220.0},
            ts='2026-12-26 13:20:00',
        )
        assert closed is not None
        assert closed['status'] == 'fixed'
        assert closed['fix_commit'] == 'deadbeef1234'
        assert closed['closed_at'] == '2026-12-26 13:20:00'
        assert closed['evidence']['after_cpp_rss_mib'] == 220.0

        # A closed dedupe_key allows creating a new active issue if it recurs
        reopened = s.issues.create(
            title='Regression: allocatable leak returned',
            category='memory',
            severity='high',
            dedupe_key='memory:local_allocatable_leak',
            ts='2026-12-26 13:30:00',
        )
        assert reopened['is_new'] is True
        assert reopened['id'] != iid

        assert len(s.issues.list(status='active')) == 1
        assert len(s.issues.list(status='closed')) == 1
        assert len(s.issues.list(status='all')) == 2
        assert s.issues.counts() == {
            'total': 2, 'active': 1, 'open': 1, 'in_progress': 0,
            'reproduced': 0, 'fixed': 1, 'wontfix': 0,
        }

        with pytest.raises(ValueError):
            s.issues.create(title='', category='memory')
        with pytest.raises(ValueError):
            s.issues.create(title='bad cat', category='bogus')
        with pytest.raises(ValueError):
            s.issues.create(title='bad sev', category='perf', severity='urgent')
        with pytest.raises(ValueError):
            s.issues.close(reopened['id'], status='open')


def test_issues_migrate_on_legacy_db_without_schema_bump(tmp_path: Path) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with store.Store(db_path) as s:
        s.conn.execute('DROP TABLE issues')
        assert s.check() == []

    # Projection must not fail when the issues table does not exist yet
    snap_before = projection.collect_snapshot(db_path)
    assert snap_before['issues']['total'] == 0

    # Store.issues transparently creates the table without bumping SCHEMA_VERSION
    with store.Store(db_path) as s:
        row = s.issues.create(title='Legacy DB issue', category='harness')
        assert row['id'] == 1
        assert s.meta.schema_version() == store.SCHEMA_VERSION
        assert s.check() == []

    conn = sqlite3.connect(str(db_path))
    try:
        tbl = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='issues'"
        ).fetchone()
        assert tbl is not None
    finally:
        conn.close()


def test_issues_projection_watch_health_and_isolation_from_todo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with store.Store(db_path) as s:
        s.issues.create(
            title='jsonfortran 11.49x CPU ratio',
            category='perf',
            severity='high',
            corpus='jsonfortran',
            metric='cpu=11.49x',
        )

    snap = projection.collect_snapshot(db_path)
    assert snap['todo']['open'] == 0
    assert snap['todo']['total'] == 0
    assert snap['issues']['total'] == 1
    assert snap['issues']['active'] == 1
    assert snap['issues']['open'] == 1

    txt = watch.render_status_text(snap)
    assert 'Issues: total=1 active=1' in txt
    assert 'jsonfortran 11.49x CPU ratio' in txt

    monkeypatch.setattr(
        supervisor_api.daemon,
        'inspect_daemons',
        lambda **_kw: {
            'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}],
            'run_wait': [], 'warnings': [],
        },
    )
    monkeypatch.setattr(supervisor_api, 'is_port_open', lambda _addr, timeout=0.5: True)
    health = supervisor_api.get_health(_REPO_ROOT, db_path=db_path)
    assert health['healthy'] is True
    assert health['issues']['active'] == 1


def test_issues_cli_roundtrip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with store.Store(db_path):
        pass

    rc = alforce_cli.main([
        'issues', 'add', '--db', str(db_path),
        '--title', 'nastran compiled at -O0 -g',
        '--category', 'harness',
        '--severity', 'high',
        '--corpus', 'nastran',
        '--metric', 'cpu=18.97x',
        '--dedupe-key', 'harness:nastran_o0',
        '--evidence', '{"opt": "NONE"}',
        '--json',
    ])
    assert rc == 0
    added: dict[str, Any] = json.loads(capsys.readouterr().out)
    iid = added['id']
    assert added['is_new'] is True
    assert added['evidence'] == {'opt': 'NONE'}

    rc = alforce_cli.main(['issues', 'list', '--db', str(db_path), '--json'])
    assert rc == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed['count'] == 1 and listed['issues'][0]['id'] == iid

    rc = alforce_cli.main([
        'issues', 'update', str(iid), '--db', str(db_path),
        '--status', 'in_progress', '--json',
    ])
    assert rc == 0
    updated = json.loads(capsys.readouterr().out)
    assert updated['status'] == 'in_progress'

    rc = alforce_cli.main(['issues', 'show', str(iid), '--db', str(db_path)])
    assert rc == 0
    shown = capsys.readouterr().out
    assert 'nastran compiled at -O0 -g' in shown

    rc = alforce_cli.main([
        'issues', 'close', str(iid), '--db', str(db_path),
        '--fix-commit', '1234567890',
        '--resolution', 'inject -O2 in release mode',
        '--json',
    ])
    assert rc == 0
    closed = json.loads(capsys.readouterr().out)
    assert closed['status'] == 'fixed' and closed['fix_commit'] == '1234567890'
