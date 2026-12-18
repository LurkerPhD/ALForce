"""Tests verifying scripts_v2 audit fixes S06-S09 and S12."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import report as report_mod  # noqa: E402
from edd import runner as runner_mod  # noqa: E402
from edd import todo_v2, verify as verify_mod  # noqa: E402
from edd.store import Store  # noqa: E402
from flow import run as flow_run  # noqa: E402
from orch import tdd_activities  # noqa: E402
from orch.tdd_types import TddCommitInput, TddFullRegInput  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


def test_s06_verify_regression_rejects_missing_expected_config(monkeypatch) -> None:
    entry = todo_v2.Entry(id='gap_demo', status='open', kind='e2e_single',
                          fail_type='DIFF', configs=['i4_ifort'])
    monkeypatch.setattr(verify_mod, 'expected_build_configs',
                        lambda: {'i4_gfortran', 'i8_gfortran', 'i4_ifort', 'i8_ifort'})
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(runner_mod, 'run_all', lambda *a, **k: [
        runner_mod.RunResult('gap_demo', 'gfortran', False, runner_mod.PASS),
        runner_mod.RunResult('gap_demo', 'gfortran', True, runner_mod.PASS),
    ])
    assert verify_mod.verify_regression(entry) is False


def test_s06_test_py_nonzero_when_explicit_selection_has_zero_results(tmp_path: Path, monkeypatch) -> None:
    import test as test_cli

    monkeypatch.setattr(test_cli, 'TODO_PATH', tmp_path / 'state.db')
    monkeypatch.setattr(runner_mod, 'RESULTS_YAML', tmp_path / '0_fingerprints.yaml')
    monkeypatch.setattr(test_cli, '_apply_test_dir', lambda _a: 0)
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['t1'])
    monkeypatch.setattr(runner_mod, 'classify_test', lambda _t: 'e2e_single')
    monkeypatch.setattr(runner_mod, 'run_all', lambda *a, **k: [])

    class Args:
        dir = None
        affected = False
        suite = None
        names = None
        filter = 'no_such_match'
        kind = None
        fc = None
        i = None
        cc = 'g++'
        mode = 'release'
        verbose = False

    assert test_cli._cmd_run_locked(Args()) == 1


def test_s07_verify_unit_test_fails_rejects_collection_error(tmp_path: Path) -> None:
    bad_syntax = tmp_path / 'test_broken_syntax.py'
    bad_syntax.write_text('def broken(:\n    pass\n', encoding='utf-8')
    assert verify_mod.verify_unit_test_fails(bad_syntax) is False

    real_fail = tmp_path / 'test_real_fail.py'
    real_fail.write_text('def test_gap():\n    assert 1 == 2\n', encoding='utf-8')
    assert verify_mod.verify_unit_test_fails(real_fail) is True


def test_s07_verify_test_fails_rejects_infra_failure_and_filters_fortran_config(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setattr(verify_mod, '_run_all', lambda *a, **k: [
        runner_mod.RunResult('__infra__:i4_gfortran', 'gfortran', False, runner_mod.BUILD_FAIL),
    ])
    assert verify_mod.verify_test_fails('gap_x') is False

    monkeypatch.setattr(verify_mod, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner_mod, 'CACHE_DIR', tmp_path / 'cache')
    (tmp_path / 'cache').mkdir()
    bd_g = tmp_path / 'build_test_v2_i4_gfortran' / 'gen' / 'gap_x'
    bd_g.mkdir(parents=True)
    (bd_g / 'f2c_gap_x_gfortran').write_text('exe', encoding='utf-8')
    assert verify_mod.verify_test_passes_fortran('gap_x', fc='gfortran', int8=False) is True
    assert verify_mod.verify_test_passes_fortran('gap_x', fc='ifort', int8=False) is False


def test_s08_commit_src_rejects_worktree_hash_drift(tmp_path: Path) -> None:
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.email', 't@example.com'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.name', 'Test'], check=True)
    f = tmp_path / 'src' / 'passes' / 'a.py'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('v0\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(tmp_path), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'commit', '-qm', 'base'], check=True)

    f.write_text('v1\n', encoding='utf-8')
    rp = report_mod.report_path(tmp_path, 'gap_x')
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({
        'schema_version': 1, 'id': 'gap_x', 'conclusion': 'fixed',
        'root_cause': 'rc', 'files_changed': ['src/passes/a.py'],
        'verification': [{'command': 'c', 'result': 'pass'}],
    }), encoding='utf-8')
    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_x', status='open', kind='e2e_single', fail_type='DIFF'),
        ])

    res = tdd_activities.u_tdd_commit_src(TddCommitInput(
        repo_root=str(tmp_path),
        entry_id='gap_x',
        attempt=1,
        report={'files_changed': ['src/passes/a.py']},
        db_path=str(db_path),
        src_worktree_hash='stale_hash_0000',
    ))
    assert res.committed is False
    assert res.marked_done is False
    assert 'changed after verification' in res.reason
    with Store(db_path) as s:
        assert s.todo.get('gap_x').status == 'open'


def test_s09_full_regression_keeps_target_entry_open_until_commit(
    tmp_path: Path, monkeypatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='e2e_single', fail_type='DIFF', configs=['i4_gfortran']),
            todo_v2.Entry(id='gap_sibling', status='open', kind='e2e_single', fail_type='DIFF', configs=['i4_gfortran']),
        ])

    monkeypatch.setattr(verify_mod, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_target', 'gap_sibling'])
    monkeypatch.setattr(runner_mod, 'classify_test', lambda _t: 'e2e_single')
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(verify_mod, 'expected_build_configs', lambda: {'i4_gfortran'})
    monkeypatch.setattr(verify_mod, '_run_all', lambda tests, **kw: [
        runner_mod.RunResult('gap_target', 'gfortran', False, runner_mod.PASS),
        runner_mod.RunResult('gap_sibling', 'gfortran', False, runner_mod.DIFF),
    ])

    res = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        repo_root=str(tmp_path),
        entry_id='gap_target',
        entry_kind='default',
        src_worktree_hash='sh',
        tests_worktree_hash='th',
        db_path=str(db_path),
        ignored_open_ids=['gap_sibling'],
    ))
    assert res.passed is True
    with Store(db_path) as s:
        # Entry remained open throughout sync; commit_src owns done transition.
        assert s.todo.get('gap_target').status == 'open'


def test_s12_debug_mode_propagates_cmake_build_type_and_build_dir(tmp_path: Path, monkeypatch) -> None:
    seen_args: list[list[str]] = []
    seen_dirs: list[Path] = []
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['t1'])
    monkeypatch.setattr(runner_mod, 'classify_test', lambda _t: 'e2e_single')
    monkeypatch.setattr(runner_mod, 'intel_env', lambda: {'PATH': '/usr/bin'})
    monkeypatch.setattr(runner_mod, '_build_dir', lambda fc, int8, _r=None: tmp_path / f'build_{fc}')
    monkeypatch.setattr(flow_run, '_blacklist', lambda: {})

    def fake_run(cmd, env=None):
        if cmd[:2] == ['cmake', '-GNinja']:
            seen_args.append(list(cmd))
            b_idx = cmd.index('-B')
            seen_dirs.append(Path(cmd[b_idx + 1]))
        return subprocess.CompletedProcess(cmd, 1, stdout='', stderr='')

    monkeypatch.setattr(flow_run, '_run', fake_run)
    res = flow_run.run_all(['t1'], fc='gfortran', int8=4, mode='debug', tests_root=tmp_path)
    assert len(res) == 1 and res[0].test.startswith('__infra__:')
    assert seen_args and '-DCMAKE_BUILD_TYPE=Debug' in seen_args[0]
    assert seen_dirs and seen_dirs[0].name.endswith('_debug')
