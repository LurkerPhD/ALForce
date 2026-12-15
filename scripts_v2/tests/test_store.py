"""Tests for the SQLite domain store (edd/store.py), CLI (alforce_cli.py),
fix_attempts persistence (edd/context.py), and edd_loop target lock (edd/lock.py).
"""

import multiprocessing as mp
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import alforce_cli  # noqa: E402
from edd import lock, state as st, store, todo_v2  # noqa: E402
from edd.context import _PersistentFixAttempts  # noqa: E402


# ── Multi-process stress worker (module-level for spawn/fork pickling) ──
def _stress_worker(db_path_str: str, worker_id: int, count: int) -> None:
    s = store.Store(Path(db_path_str))
    try:
        for i in range(count):
            s.events.emit(
                'stress.tick',
                {'worker': worker_id, 'seq': i},
                run_id='stress-run',
                workflow_id='wf-stress',
                unit_key=f'u-{worker_id}-{i}',
                ts='2026-12-12 00:00:00',
            )
    finally:
        s.close()


# ── Schema, pragmas, transactions ─────────────────────────────
def test_store_pragmas_and_schema_version(tmp_path):
    db_path = tmp_path / 'state.db'
    with store.Store(db_path) as s:
        jm = s.conn.execute('PRAGMA journal_mode').fetchone()[0]
        fk = s.conn.execute('PRAGMA foreign_keys').fetchone()[0]
        bt = s.conn.execute('PRAGMA busy_timeout').fetchone()[0]
        assert jm.lower() == 'wal'
        assert fk == 1
        assert bt == 30000
        assert s.meta.schema_version() == store.SCHEMA_VERSION
        assert s.check() == []


def test_env_var_overrides_default_db_path(tmp_path, monkeypatch):
    custom = tmp_path / 'custom' / 'my_state.db'
    monkeypatch.setenv(store.DB_ENV_VAR, str(custom))
    assert store.default_db_path() == custom.resolve()
    assert store.db_path_for_artifact(tmp_path / '.alforce/state.db') == custom.resolve()


def test_tx_rollback_and_nested_savepoint(tmp_path):
    with store.Store(tmp_path / 'state.db') as s:
        s.corpus.ensure('c1', updated='2026-12-12 10:00:00')
        with pytest.raises(RuntimeError):
            with s.tx():
                s.stems.set_status('c1', 'a.f90', 'PASS')
                raise RuntimeError('abort outer')
        assert s.stems.get_all('c1') == {}

        # Nested savepoint rolls back inner work while keeping outer work.
        with s.tx():
            s.stems.set_status('c1', 'outer.f90', 'PASS')
            with pytest.raises(RuntimeError):
                with s.tx():
                    s.stems.set_status('c1', 'inner.f90', 'DIFF')
                    raise RuntimeError('abort inner')
        assert s.stems.get_all('c1') == {'outer.f90': 'PASS'}


# ── Domain repositories: corpus, stems, todo, units, events ───
def test_corpus_and_stems_crud_and_cascade(tmp_path):
    with store.Store(tmp_path / 'state.db') as s:
        s.corpus.set_origin('arpack', 'fp-123', True, updated='2026-12-12 10:00:00')
        c = s.corpus.get('arpack')
        assert c is not None
        assert c['origin_fingerprint'] == 'fp-123'
        assert c['origin_ok'] is True

        # Order preservation across replace_all and fix_attempts preservation.
        ordered = {'z/last.f': 'PASS', 'a/first.f': 'DIFF', 'm/mid.f': 'TODO'}
        s.stems.replace_all('arpack', ordered, updated='2026-12-12 10:01:00')
        assert list(s.stems.get_all('arpack').items()) == list(ordered.items())

        assert s.stems.bump_fix_attempt('arpack', 'a/first.f') == 1
        assert s.stems.bump_fix_attempt('arpack', 'a/first.f') == 2
        assert s.stems.get_fix_attempt('arpack', 'a/first.f') == 2

        # Replacing stem statuses preserves fix_attempts.
        s.stems.replace_all('arpack', {'z/last.f': 'PASS', 'a/first.f': 'WIP'})
        assert s.stems.get_fix_attempt('arpack', 'a/first.f') == 2

        # Virtual baseline key never leaks into get_all().
        s.stems.set_fix_attempt('arpack', st.BASELINE_KEY, 3)
        assert st.BASELINE_KEY not in s.stems.get_all('arpack')
        assert s.stems.get_fix_attempt('arpack', st.BASELINE_KEY) == 3

        # Deleting corpus cascades to stems.
        s.corpus.delete('arpack')
        assert s.corpus.get('arpack') is None
        assert s.stems.get_all('arpack') == {}


def test_todo_repo_operations(tmp_path):
    with store.Store(tmp_path / 'state.db') as s:
        e1 = todo_v2.Entry(
            id='gap_b', status='open', kind='e2e_single', stem='src/b.f90',
            test='gap_b_test', fail_type='DIFF', configs=['i4_gfortran'],
            log_path='f2c_log/b.log', created='2026-12-12 09:00:00',
            retries=0, body='line1\nline2',
        )
        e2 = todo_v2.Entry(
            id='gap_a', status='open', kind='e2e_single',
            created='2026-12-12 09:00:00',
        )
        assert s.todo.add(e1) is True
        assert s.todo.add(e1) is False  # duplicate id ignored
        assert s.todo.add(e2) is True
        assert s.todo.next_open().id == 'gap_a'

        assert s.todo.bump_retries('gap_b') == 1
        s.todo.mark_skip('gap_a')
        assert s.todo.next_open().id == 'gap_b'
        s.todo.mark_reopen('gap_a')
        assert s.todo.next_open().id == 'gap_a'
        s.todo.mark_done('gap_a')
        assert s.todo.get('gap_a').status == 'done'

        with pytest.raises(todo_v2.TodoFormatError):
            s.todo.mark_done('nonexistent_id')

        assert s.todo.delete('gap_a') is True
        assert s.todo.delete('gap_a') is False


def test_units_and_events_repos(tmp_path):
    with store.Store(tmp_path / 'state.db') as s:
        s.units.start(
            'edd:arpack:src/a.f:1',
            workflow_id='wf-1',
            run_id='run-1',
            kind='u_et_extract',
            attempt=1,
            agent_pgid=4242,
            agent_started='2026-12-12 10:00:00',
        )
        u = s.units.get('edd:arpack:src/a.f:1')
        assert u is not None
        assert u['status'] == 'running'
        assert u['agent_pgid'] == 4242
        assert len(s.units.running_with_pgid()) == 1

        s.units.finish(
            'edd:arpack:src/a.f:1',
            status='completed',
            result={'entry_id': 'gap_a'},
            git_commit='deadbeef',
        )
        u2 = s.units.get('edd:arpack:src/a.f:1')
        assert u2['status'] == 'completed'
        assert u2['result'] == {'entry_id': 'gap_a'}
        assert u2['git_commit'] == 'deadbeef'
        assert u2['agent_pgid'] is None
        assert s.units.running_with_pgid() == []
        assert len(s.units.list_by_workflow('wf-1', 'run-1')) == 1

        id1 = s.events.emit('tool_call', {'tool': 'Read'}, run_id='run-1',
                            workflow_id='wf-1', unit_key='u1', span='agent')
        id2 = s.events.emit('tool_result', {'ok': True}, run_id='run-1',
                            workflow_id='wf-1', unit_key='u1', span='agent')
        assert id2 > id1
        evts = s.events.query(run_id='run-1', since_id=id1)
        assert len(evts) == 1
        assert evts[0]['kind'] == 'tool_result'
        assert evts[0]['data'] == {'ok': True}


# ── CLI: alforce_cli.py db check & todo corpus/stage ─────────
def test_cli_db_check_and_todo_corpus_stage(tmp_path, capsys):
    db_path = tmp_path / 'state.db'
    with store.Store(db_path) as s:
        s.todo.upsert(todo_v2.Entry(
            id='t1', status='open', kind='e2e_single',
            created='2026-12-12 01:02:03',
            corpus='build_demo', stage='build',
        ))
        loaded = s.todo.get('t1')
        assert loaded is not None
        assert loaded.corpus == 'demo'
        assert loaded.stage == 'build'

    rc = alforce_cli.main(['db', 'check', '--db', str(db_path)])
    assert rc == 0
    assert 'OK' in capsys.readouterr().out


# ── fix_attempts persistence across restarts ──────────────────
def test_fix_attempts_survives_restart_and_save_state(tmp_path):
    target_dir = tmp_path / 'build_persist'
    target_dir.mkdir()
    state_path = target_dir / st.STATE_FILE

    st.save_state(state_path, {'src/a.f90': st.STATE_DIFF})
    fa1 = _PersistentFixAttempts(state_path)
    assert fa1.get('src/a.f90', 0) == 0
    fa1['src/a.f90'] = 1
    fa1['src/a.f90'] = 2
    fa1[st.BASELINE_KEY] = 1

    # Saving stem state must NOT wipe persisted fix_attempts or leak baseline.
    st.save_state(state_path, {'src/a.f90': st.STATE_DIFF, 'src/b.f90': st.STATE_TODO})
    assert not state_path.exists()
    assert st.BASELINE_KEY not in st.load_state(state_path)

    # Simulate process restart by closing all cached connections.
    store.close_cached_stores()

    fa2 = _PersistentFixAttempts(state_path)
    assert fa2['src/a.f90'] == 2
    assert fa2[st.BASELINE_KEY] == 1

    # Clearing resets persisted counts.
    fa2.clear()
    store.close_cached_stores()
    fa3 = _PersistentFixAttempts(state_path)
    assert fa3 == {}


# ── Multi-process concurrency stress test (10,000 writes) ─────
def test_multiprocess_10000_concurrent_writes(tmp_path):
    db_path = tmp_path / 'stress.db'
    # Pre-initialize DB cleanly, then spawn 8 concurrent writer processes.
    with store.Store(db_path):
        pass

    n_workers = 8
    per_worker = 1250  # 8 * 1250 = 10,000 writes
    ctx = mp.get_context('spawn')
    procs = [
        ctx.Process(target=_stress_worker, args=(str(db_path), w, per_worker))
        for w in range(n_workers)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=120)
        assert p.exitcode == 0, f'worker exited with {p.exitcode}'

    with store.Store(db_path) as s:
        total = s.conn.execute(
            'SELECT COUNT(*) FROM events WHERE kind = "stress.tick"',
        ).fetchone()[0]
        assert total == n_workers * per_worker == 10000
        assert s.check() == []


# ── edd_loop.py single-instance target lock ───────────────────
def test_target_lock_blocks_second_process_and_releases_on_sigkill(tmp_path):
    target_a = tmp_path / 'build_a'
    target_b = tmp_path / 'build_b'
    target_a.mkdir()
    target_b.mkdir()
    ready = tmp_path / 'ready'

    scripts_dir = str(Path(__file__).resolve().parents[1])
    holder = subprocess.Popen([
        sys.executable, '-c',
        f'import sys, time; sys.path.insert(0, {scripts_dir!r}); '
        f'from pathlib import Path; from edd import lock; '
        f'tl = lock.TargetLock(Path({str(target_a)!r})); '
        f'tl.acquire(); '
        f'Path({str(ready)!r}).write_text("ok"); '
        f'time.sleep(60)',
    ])
    try:
        deadline = time.monotonic() + 10.0
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), 'holder process never acquired target lock'

        # Same target is refused immediately.
        with pytest.raises(lock.Busy):
            lock.TargetLock(target_a).acquire()

        # Different target is NOT blocked.
        with lock.target_lock(target_b):
            pass

        # Even if target_a is wiped (--fresh), the lock still holds!
        target_a.rmdir()
        with pytest.raises(lock.Busy):
            lock.TargetLock(target_a).acquire()
    finally:
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(timeout=10)

    # After SIGKILL, kernel released the flock — re-acquire succeeds.
    with lock.target_lock(target_a):
        pass


def test_edd_loop_main_refuses_second_instance_but_allows_stop(tmp_path, monkeypatch):
    import edd_loop

    target_dir = tmp_path / 'build_demo'
    target_dir.mkdir()
    ready = tmp_path / 'ready'
    scripts_dir = str(Path(__file__).resolve().parents[1])

    holder = subprocess.Popen([
        sys.executable, '-c',
        f'import sys, time; sys.path.insert(0, {scripts_dir!r}); '
        f'from pathlib import Path; from edd import lock; '
        f'tl = lock.TargetLock(Path({str(target_dir)!r})); '
        f'tl.acquire(); '
        f'Path({str(ready)!r}).write_text("ok"); '
        f'time.sleep(60)',
    ])
    try:
        deadline = time.monotonic() + 10.0
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists()

        monkeypatch.setattr(edd_loop.config, 'resolve_corpus_config_path', Path)
        monkeypatch.setattr(edd_loop.config, 'load_config',
                            lambda p, **kw: {'target_dir': target_dir})
        monkeypatch.setattr(edd_loop, 'list_agent_names', lambda: ['claude'])

        # `edd_loop.py resume` must exit 1 because the target lock is held.
        monkeypatch.setattr(sys, 'argv', ['edd_loop.py', 'resume'])
        with pytest.raises(SystemExit) as exc:
            edd_loop.main()
        assert exc.value.code == 1

        # `edd_loop.py stop` must still succeed while the target lock is held.
        monkeypatch.setattr(edd_loop, 'run_edd_workflow', lambda a: 0)
        monkeypatch.setattr(sys, 'argv', ['edd_loop.py', 'stop'])
        with pytest.raises(SystemExit) as stop_exc:
            edd_loop.main()
        assert stop_exc.value.code == 0
    finally:
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(timeout=10)

    # Once released, a normal resume run proceeds and releases the lock on exit.
    monkeypatch.setattr(edd_loop, 'run_edd_workflow', lambda a: 0)
    monkeypatch.setattr(sys, 'argv', ['edd_loop.py', 'resume'])
    with pytest.raises(SystemExit) as exc:
        edd_loop.main()
    assert exc.value.code == 0
    # Lock was released in finally.
    with lock.target_lock(target_dir):
        pass


def test_get_store_is_thread_safe_across_worker_threads(tmp_path):
    """Multi-threaded Temporal workers must get thread-local Store connections."""
    from concurrent.futures import ThreadPoolExecutor

    db = tmp_path / 'threaded.db'

    def _work(idx: int) -> int:
        s = store.get_store(db)
        s.events.emit(kind='thread.ping', data={'idx': idx})
        return idx

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_work, range(12)))
    assert sorted(results) == list(range(12))
    store.close_cached_stores()


def test_units_repo_normalizes_build_prefix_in_corpus(tmp_path):
    with store.Store(tmp_path / 'units.db') as s:
        s.units.start('u:start', workflow_id='wf', kind='k', corpus='build_demo', stage='build')
        assert s.units.get('u:start')['corpus'] == 'demo'
        s.units.finish('u:finish', status='completed', corpus='build_demo', stage='build')
        assert s.units.get('u:finish')['corpus'] == 'demo'


def test_units_outcome_persisted_on_finish(tmp_path):
    with store.Store(tmp_path / 'outcome.db') as s:
        s.units.start('u:ok', workflow_id='wf', kind='k')
        assert s.units.get('u:ok')['outcome'] == ''
        s.units.finish('u:ok', status='completed', result={'ok': True})
        assert s.units.get('u:ok')['outcome'] == 'ok'

        s.units.start('u:np1', workflow_id='wf', kind='k')
        s.units.finish('u:np1', status='completed', result={'build_ok': False})
        assert s.units.get('u:np1')['outcome'] == 'not_passed'

        s.units.start('u:np2', workflow_id='wf', kind='k')
        s.units.finish('u:np2', status='completed', result={'stem_result': 'DIFF'})
        assert s.units.get('u:np2')['outcome'] == 'not_passed'

        s.units.start('u:fail', workflow_id='wf', kind='k')
        s.units.finish('u:fail', status='failed', result={'error': 'boom'})
        assert s.units.get('u:fail')['outcome'] == 'failed'

        s.units.start('u:abort', workflow_id='wf', kind='k')
        s.units.finish('u:abort', status='aborted')
        assert s.units.get('u:abort')['outcome'] == 'aborted'


def test_canonical_corpus_and_v1_to_v3_migration(tmp_path):
    import sqlite3
    db_path = tmp_path / 'migrate.db'
    schema_sql = Path(store._SCHEMA_PATH).read_text(encoding='utf-8')
    # Create a v1-like DB with build_demo + an empty demo ghost row.
    v1_sql = schema_sql.replace('    outcome            TEXT NOT NULL DEFAULT \'\',\n', '')
    conn = sqlite3.connect(str(db_path))
    conn.executescript(v1_sql)
    conn.execute('INSERT INTO meta(key, value) VALUES ("schema_version", "1")')
    conn.execute(
        'INSERT INTO corpus(name, target_dir, origin_fingerprint, origin_ok, updated) '
        'VALUES ("build_demo", "/tmp/build_demo", "fp1", 1, "2026-12-14 00:00:00")'
    )
    conn.execute(
        'INSERT INTO corpus(name, target_dir, origin_fingerprint, origin_ok, updated) '
        'VALUES ("demo", "", "", 0, "")'
    )
    conn.execute(
        'INSERT INTO stems(corpus, stem, status, fix_attempts, sort_order, updated) '
        'VALUES ("build_demo", "a.f90", "PASS", 2, 0, "2026-12-14 00:00:00")'
    )
    conn.execute(
        'INSERT INTO bench_runs(ts, corpus, stage, side, ok) '
        'VALUES ("2026-12-14 00:00:00", "build_demo", "allcpp", "cpp", 1)'
    )
    conn.execute(
        'INSERT INTO bisect_state(corpus, updated) VALUES ("build_demo", "2026-12-14 00:00:00")'
    )
    conn.execute(
        'INSERT INTO units(unit_key, workflow_id, corpus, stage, status, started) '
        'VALUES ("u:old", "wf", "build_demo", "convert", "completed", "2026-12-14 00:00:00")'
    )
    conn.execute(
        'INSERT INTO todo(id, status, kind, corpus, stage) '
        'VALUES ("gap_old", "done", "unit", "build_demo", "convert")'
    )
    conn.commit()
    conn.close()

    with store.Store(db_path) as s:
        assert s.meta.schema_version() == 4
        corpora = [r['name'] for r in s.corpus.list_all()]
        assert corpora == ['demo']
        c = s.corpus.get('build_demo')
        assert c is not None
        assert c['name'] == 'demo'
        assert c['target_dir'] == '/tmp/build_demo'
        assert c['origin_ok'] is True
        assert s.stems.get_all('build_demo') == {'a.f90': 'PASS'}
        assert s.stems.get_fix_attempt('demo', 'a.f90') == 2
        assert s.bench_runs.latest('demo')['corpus'] == 'demo'
        assert s.bisect.load('demo') is not None
        assert s.units.get('u:old')['corpus'] == 'demo'
        assert s.todo.get('gap_old').corpus == 'demo'


def test_v1_missing_corpus_columns_migrates_before_queries(tmp_path):
    import sqlite3

    path = tmp_path / 'v1.db'
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO meta VALUES ('schema_version','1');
            CREATE TABLE units (
                unit_key TEXT PRIMARY KEY, workflow_id TEXT, run_id TEXT,
                kind TEXT, status TEXT, attempt INTEGER, result_json TEXT,
                git_commit TEXT, agent_pgid INTEGER, agent_started TEXT,
                started TEXT, finished TEXT
            );
            CREATE TABLE todo (
                id TEXT PRIMARY KEY, status TEXT, kind TEXT, stem TEXT, test TEXT,
                fail_type TEXT, configs_json TEXT, log_path TEXT, created TEXT,
                retries INTEGER, body TEXT, updated TEXT
            );
            INSERT INTO units(unit_key, status) VALUES ('old', 'completed');
            INSERT INTO todo(id, status, kind) VALUES ('old', 'done', 'unit');
        """)
    conn.close()
    with store.Store(path) as db:
        assert db.check() == []
        assert tuple(db.conn.execute(
            'SELECT status, corpus, stage, outcome FROM units'
        ).fetchone()) == ('completed', '', '', '')
        assert tuple(db.conn.execute('SELECT status, corpus FROM todo').fetchone()) == ('done', '')


def test_corpus_prefix_is_literal(tmp_path):
    path = tmp_path / 'state.db'
    with store.Store(path) as db:
        db.units.start('example', corpus='builder')
    with store.Store(path) as db:
        assert db.units.get('example')['corpus'] == 'builder'


def test_units_append_only_preserves_history_and_tracks_completed(tmp_path):
    path = tmp_path / 'append.db'
    with store.Store(path) as db:
        id1 = db.units.start('fix:et_agent:demo:a.F:1:1', workflow_id='wf-1', kind='et_agent', started='2026-12-15 10:00:00')
        db.units.finish('fix:et_agent:demo:a.F:1:1', exec_id=id1, status='failed', result={'ok': False}, finished='2026-12-15 10:01:00')

        id2 = db.units.start('fix:et_agent:demo:a.F:1:1', workflow_id='wf-2', kind='et_agent', started='2026-12-15 11:00:00')
        db.units.finish('fix:et_agent:demo:a.F:1:1', exec_id=id2, status='completed', result={'ok': True}, finished='2026-12-15 11:02:00')

        rows = db.conn.execute('SELECT id, workflow_id, status FROM units ORDER BY id ASC').fetchall()
        assert [(r['id'], r['workflow_id'], r['status']) for r in rows] == [
            (id1, 'wf-1', 'failed'),
            (id2, 'wf-2', 'completed'),
        ]
        assert db.units.get_completed('fix:et_agent:demo:a.F:1:1')['id'] == id2
