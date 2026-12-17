"""verify_regression must judge only NON-blacklisted configs.

A config whose compiler's blacklist group lists the test is SKIPped by the
runner unconditionally — it can never be fixed by src/, so it must not
fail the verification (otherwise a test blacklisted on one compiler could
never be accepted — the sizeRev death loop).  The remaining configs are
judged strictly: all must PASS.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import runner, todo_v2, verify  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_build_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


def _mk(statuses):
    """Build run_all results for a test across the 4 configs.

    statuses: {fc: {int8: status}} or a per-config list; default all PASS.
    """
    results = []
    for fc, i8 in (('gfortran', False), ('gfortran', True),
                   ('ifort', False), ('ifort', True)):
        st = statuses.get((fc, i8), runner.PASS)
        results.append(runner.RunResult('gap_demo', fc, i8, st))
    return results


def _entry(configs):
    return todo_v2.Entry(id='gap_demo', status='open', kind='e2e_single',
                         fail_type='DIFF', configs=configs)


def _run(monkeypatch, results, blacklist):
    monkeypatch.setattr(runner, 'run_all', lambda *a, **k: results)
    monkeypatch.setattr(runner, 'load_blacklist', lambda: blacklist)
    return verify.verify_regression(_entry([]), jobs=4)


def test_all_pass(monkeypatch):
    assert _run(monkeypatch, _mk({}), {}) is True


def test_any_nonblacklisted_fail(monkeypatch):
    results = _mk({('gfortran', False): runner.DIFF})
    assert _run(monkeypatch, results, {}) is False


def test_blacklisted_compiler_failure_ignored(monkeypatch):
    """gfortran configs are blacklisted (SKIP) → the ifort PASS is enough."""
    results = _mk({('gfortran', False): runner.SKIP,
                   ('gfortran', True): runner.SKIP})
    bl = {'gfortran': {'gap_demo'}, 'ifort': set()}
    assert _run(monkeypatch, results, bl) is True


def test_blacklisted_compiler_failure_ignored_but_other_fails(monkeypatch):
    """gfortran blacklisted (SKIP), ifort has a real DIFF → fails."""
    results = _mk({('gfortran', False): runner.SKIP,
                   ('gfortran', True): runner.SKIP,
                   ('ifort', False): runner.DIFF})
    bl = {'gfortran': {'gap_demo'}, 'ifort': set()}
    assert _run(monkeypatch, results, bl) is False


def test_common_blacklist_all_skipped(monkeypatch):
    """common blacklist SKIPs every config → no relevant config remains,
    the verdict is vacuously true (the test is unfixable and would never
    be dispatched in the first place).  The mock mirrors load_blacklist's
    real behaviour: common is folded into both compiler groups."""
    results = _mk({('gfortran', False): runner.SKIP,
                   ('gfortran', True): runner.SKIP,
                   ('ifort', False): runner.SKIP,
                   ('ifort', True): runner.SKIP})
    bl = {'gfortran': {'gap_demo'}, 'ifort': {'gap_demo'},
          'common': {'gap_demo'}}
    assert _run(monkeypatch, results, bl) is True


def test_fortran_build_fail_not_blacklisted_still_fails(monkeypatch):
    """A genuine FORTRAN_BUILD_FAIL (not blacklisted) still fails."""
    results = _mk({('gfortran', False): runner.FORTRAN_BUILD_FAIL})
    assert _run(monkeypatch, results, {}) is False


def test_i4_i8_blacklist_filtered_in_verify_regression(monkeypatch):
    """i8-only blacklisted tests are skipped on i8 configs, not i4."""
    results = _mk({('gfortran', True): runner.SKIP,
                   ('ifort', True): runner.SKIP})
    bl = {'gfortran': set(), 'ifort': set(), 'i4': set(), 'i8': {'gap_demo'}}
    assert _run(monkeypatch, results, bl) is True

    results_i4_fail = _mk({('gfortran', True): runner.SKIP,
                           ('ifort', True): runner.SKIP,
                           ('gfortran', False): runner.DIFF})
    assert _run(monkeypatch, results_i4_fail, bl) is False


def test_sync_todo_v2_only_skips_common_blacklist(tmp_path, monkeypatch):
    """Partial runs must not skip compiler-specific blacklisted entries."""
    todo_path = tmp_path / '.alforce/state.db'
    todo_v2.write(todo_path, [
        todo_v2.Entry(id='gap_ifort_only', status='open', kind='e2e_single',
                      fail_type='DIFF', configs=['i4_gfortran']),
    ])
    monkeypatch.setattr(runner, 'discover_tests', lambda: ['gap_ifort_only', 'other'])
    monkeypatch.setattr(runner, 'classify_test', lambda _: 'e2e_single')
    monkeypatch.setattr(runner, 'load_blacklist', lambda: {
        'common': set(),
        'ifort': {'gap_ifort_only'},
        'gfortran': set(),
        'i4': set(),
        'i8': set(),
    })
    verify.sync_todo_v2_incremental(
        [runner.RunResult('other', 'gfortran', False, runner.PASS)],
        todo_path=todo_path,
    )
    entries = {e.id: e for e in todo_v2.parse(todo_path)}
    assert entries['gap_ifort_only'].status == 'open'
