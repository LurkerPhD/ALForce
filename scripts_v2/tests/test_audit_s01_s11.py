"""Tests verifying scripts_v2 audit fixes S01-S05, S10, and S11."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import lock as lock_mod  # noqa: E402
from edd import runner as runner_mod  # noqa: E402
from edd import todo_v2, verify as verify_mod  # noqa: E402
from edd.store import Store  # noqa: E402
from orch import edd_activities, unit as unit_mod, worker as worker_mod  # noqa: E402
from orch.edd_types import EddEnsureOriginInput, SweepBuildInput  # noqa: E402


def _init_git(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 't@example.com'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
    f = repo / 'src' / 'a.py'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('base\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'base'], check=True)


def test_s01_worker_startup_skips_reconcile_when_listing_fails(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.units.start('orphan', kind='tdd_agent_fix')

    called = {'reconcile': 0}

    async def boom(*a, **kw):
        raise RuntimeError('temporal unreachable')

    monkeypatch.setattr(worker_mod, 'list_running_workflows', boom)
    monkeypatch.setattr(worker_mod, 'reconcile_crash', lambda *a, **kw: called.__setitem__('reconcile', 1))

    class FakeWorker:
        def __init__(self, *a, **kw):
            pass

        async def run(self):
            return None

    monkeypatch.setattr(worker_mod, 'Worker', FakeWorker)
    asyncio.run(
        worker_mod.run_worker(
            client=object(),
            reconcile_on_start=True,
            repo_root=tmp_path,
            db_path=db_path,
        )
    )
    assert called['reconcile'] == 0
    with Store(db_path) as s:
        assert s.units.get('orphan')['status'] == 'running'


def test_s02_reconcile_skips_rollback_when_active_workflow_exists(tmp_path: Path) -> None:
    _init_git(tmp_path)
    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path) as s:
        exec_id = s.units.start('orphan_u', workflow_id='wf-dead', kind='tdd_agent_fix')
    unit_mod._capture_rollback_baseline(tmp_path, 'orphan_u', 'tdd_agent_fix', exec_id=exec_id)
    (tmp_path / 'src' / 'a.py').write_text('active edit\n', encoding='utf-8')

    res = unit_mod.reconcile_crash(
        tmp_path, db_path, active_workflow_ids=['wf-other-live'],
    )
    assert res['salvage_patch']
    assert (tmp_path / 'src' / 'a.py').read_text(encoding='utf-8') == 'active edit\n'


def test_s03_build_lock_reentrant_same_thread_and_busy_other_thread(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')
    lock_mod.acquire()
    try:
        lock_mod.acquire()  # Same thread re-entry succeeds
        err_holder: list[Exception] = []

        def other_thread() -> None:
            try:
                lock_mod.acquire()
            except Exception as exc:
                err_holder.append(exc)

        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
        assert len(err_holder) == 1 and isinstance(err_holder[0], lock_mod.Busy)
        lock_mod.release()  # Inner release keeps lock held until outer release
        assert lock_mod._HELD is not None
    finally:
        lock_mod.release()
    assert lock_mod._HELD is None


def test_s04_todo_sync_tx_atomicity(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_a', status='open', kind='e2e_single', fail_type='DIFF', configs=['i4_gfortran']),
        ])

    monkeypatch.setattr(verify_mod, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_a'])
    monkeypatch.setattr(runner_mod, 'classify_test', lambda n: 'e2e_single')
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})

    with Store(db_path) as s:
        s.todo.bump_retries('gap_a')

    res = [runner_mod.RunResult(test='gap_a', fc='gfortran', int8=False, status=runner_mod.PASS, elapsed=0.1)]
    verify_mod.sync_todo_v2_incremental(res, todo_path=db_path)
    with Store(db_path) as s:
        e = s.todo.get('gap_a')
        assert e is not None
        assert e.status == 'done'
        assert e.retries == 1


def test_s05_and_s10_and_s11_edd_dry_run_and_non_destructive_rerun(tmp_path: Path, monkeypatch) -> None:
    _init_git(tmp_path)
    db_path = tmp_path / '.alforce' / 'state.db'
    corpus_src = tmp_path / 'corpus_src'
    (corpus_src / 'sub').mkdir(parents=True, exist_ok=True)
    (corpus_src / 'sub' / 'a.f').write_text('      SUBROUTINE A\n      END\n', encoding='utf-8')
    target_dir = tmp_path / 'build_demo'
    proto_path = tmp_path / 'protocol.json'
    proto_path.write_text(json.dumps({
        'protocol_version': 1,
        'compilation': [{
            'file': '${TREE}/sub/a.f',
            'output': 'sub/a.o',
            'directory': '${TREE}',
            'arguments': ['gfortran', '-c', '${TREE}/sub/a.f', '-o', 'sub/a.o'],
            'language': 'Fortran',
        }],
        'generated_inputs': [],
        'products': [{'output': '${TREE}/bin/demo', 'kind': 'exe', 'objects': []}],
    }), encoding='utf-8')
    cfg_path = tmp_path / 'configs' / 'f2c_demo.json'
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({
        'name': 'demo',
        'target_dir': str(target_dir),
        'tree_root': str(corpus_src),
        'origin_dir': str(tmp_path / 'origin_demo'),
        'protocol': str(proto_path),
    }), encoding='utf-8')

    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all('demo', {'sub/a.f': 'PASS'}, target_dir=str(target_dir))

    monkeypatch.setattr(edd_activities, '_compute_origin_fingerprint', lambda *a, **kw: 'fp1')
    origin_calls = {'n': 0}

    created_origins: list[Path] = []

    def fake_ensure_origin(ctx, **kw):
        origin_calls['n'] += 1
        ctx.origin_dir.mkdir(parents=True, exist_ok=True)
        created_origins.append(ctx.origin_dir)
        return True

    monkeypatch.setattr(edd_activities.bench, 'ensure_origin', fake_ensure_origin)

    # S05: dry_run must NOT set origin_ok or allow production run to skip real ensure_origin.
    dry_res = edd_activities.u_edd_ensure_origin(
        EddEnsureOriginInput(
            config_path=str(cfg_path),
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            dry_run=True,
        )
    )
    assert dry_res.ok is True
    assert origin_calls['n'] == 0
    with Store(db_path) as s:
        assert not (s.corpus.get('demo') or {}).get('origin_ok')

    real_res = edd_activities.u_edd_ensure_origin(
        EddEnsureOriginInput(
            config_path=str(cfg_path),
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            dry_run=False,
        )
    )
    assert real_res.ok is True and real_res.skipped is False
    assert origin_calls['n'] == 1

    # S10: wiping origin_dir triggers rebuild WITHOUT deleting historical unit rows.
    import shutil
    shutil.rmtree(created_origins[0])
    real_res2 = edd_activities.u_edd_ensure_origin(
        EddEnsureOriginInput(
            config_path=str(cfg_path),
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            dry_run=False,
        )
    )
    assert real_res2.ok is True and real_res2.skipped is False
    assert origin_calls['n'] == 2
    with Store(db_path) as s:
        rows = s.conn.execute(
            "SELECT id, status FROM units WHERE unit_key = 'edd:origin:demo:fp1' ORDER BY id ASC"
        ).fetchall()
        assert len(rows) == 2 and all(r['status'] == 'completed' for r in rows)

    # S05 sweep build dry_run must not write stage_gate milestone, S11 real stage_pass uses exec_id.
    sweep_dry = edd_activities.u_sweep_build_all_cpp(
        SweepBuildInput(
            config_path=str(cfg_path),
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            round_no=1,
            dry_run=True,
        )
    )
    assert sweep_dry.build_ok is True
    with Store(db_path) as s:
        gates = s.conn.execute("SELECT * FROM units WHERE kind='stage_gate'").fetchall()
        assert len(gates) == 0

    edd_activities._record_stage_pass(db_path, 'demo', 'build', n_pass=1, n_total=1)
    edd_activities._record_stage_pass(db_path, 'demo', 'build', n_pass=2, n_total=2)
    with Store(db_path) as s:
        gates = s.conn.execute(
            "SELECT status, result_json FROM units WHERE kind='stage_gate' ORDER BY id ASC"
        ).fetchall()
        assert len(gates) == 2 and all(g['status'] == 'completed' for g in gates)
