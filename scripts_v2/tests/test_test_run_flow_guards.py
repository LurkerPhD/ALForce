"""Flow guard-rails for ``test.py run`` → todo_v2.yml reconciliation.

These tests drive the REAL ``apply_incremental_results`` /
``sync_with_results`` with DUMMY results (no real compile — statuses are
hand-constructed), locking in the single-source-of-truth semantics:

- a done entry that regresses (real DIFF) is reopened, never hidden;
- a pass on every config moves to done;
- a test blacklisted on one compiler but genuinely failing on another
  stays open (judged by real results, not wholesale-skipped);
- a common-blacklisted test (every config SKIPped) is skipped;
- blacklisted config SKIPs never block an otherwise-fixed entry.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner, todo_v2, verify  # noqa: E402


def _result(test, status, fc='gfortran', int8=False):
    return runner.RunResult(test, fc, int8, status)


def _mk_entries():
    """A scratch table with representative entries."""
    return [
        todo_v2.Entry(id='regressed', kind='e2e_single', status='done'),
        todo_v2.Entry(id='fixed', kind='e2e_single', status='open',
                      fail_type='DIFF', configs=['i4_gfortran']),
        todo_v2.Entry(id='bl_one_comp', kind='e2e_single', status='open',
                      fail_type='DIFF',
                      configs=['i4_gfortran', 'i8_gfortran', 'i4_ifort']),
        todo_v2.Entry(id='bl_common', kind='e2e_single', status='open',
                      fail_type='DIFF',
                      configs=['i4_gfortran', 'i8_gfortran',
                               'i4_ifort', 'i8_ifort']),
    ]


def test_run_incremental_regression_reopens(monkeypatch):
    """A done entry that now DIFFs on a config is reopened with that config
    recorded — the regression is visible to TDD."""
    entries = _mk_entries()
    results = [_result('regressed', 'DIFF', 'ifort', False)]
    out = todo_v2.apply_incremental_results(
        entries, results, {'regressed': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['regressed'].status == 'open'
    assert 'i4_ifort' in by_id['regressed'].configs
    assert by_id['regressed'].fail_type == 'DIFF'


def test_run_incremental_pass_moves_to_done(monkeypatch):
    """Every config PASS → done, failure state cleared."""
    entries = _mk_entries()
    results = [_result('fixed', 'PASS', 'gfortran', False),
               _result('fixed', 'PASS', 'gfortran', True),
               _result('fixed', 'PASS', 'ifort', False),
               _result('fixed', 'PASS', 'ifort', True)]
    out = todo_v2.apply_incremental_results(
        entries, results, {'fixed': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['fixed'].status == 'done'
    assert by_id['fixed'].configs == []
    assert by_id['fixed'].fail_type == 'OTHER'


def test_run_incremental_blacklist_skip_does_not_block(monkeypatch):
    """A blacklisted config's SKIP removes it from the failure set without
    blocking; the non-blacklisted PASS converges the entry to done."""
    entries = _mk_entries()
    # 'bl_one_comp': gfortran blacklisted (SKIP x2), ifort DIFF
    results = [_result('bl_one_comp', 'SKIP', 'gfortran', False),
               _result('bl_one_comp', 'SKIP', 'gfortran', True),
               _result('bl_one_comp', 'DIFF', 'ifort', False)]
    out = todo_v2.apply_incremental_results(
        entries, results, {'bl_one_comp': 'e2e_single'},
        {'bl_one_comp'})
    by_id = {e.id: e for e in out}
    # still open (ifort DIFF remains), gfortran dropped from configs
    assert by_id['bl_one_comp'].status == 'open'
    assert 'i4_ifort' in by_id['bl_one_comp'].configs
    assert 'i4_gfortran' not in by_id['bl_one_comp'].configs
    assert 'i8_gfortran' not in by_id['bl_one_comp'].configs


def test_run_incremental_blacklist_single_comp_kept_open(monkeypatch):
    """A test blacklisted on one compiler but failing on the other stays
    open — the real failure justifies a re-fix.  The gfortran configs were
    already in the entry's failure set and are untouched by this ifort-only
    run; the ifort DIFFs are recorded."""
    entries = _mk_entries()
    results = [_result('bl_one_comp', 'DIFF', 'ifort', False),
               _result('bl_one_comp', 'DIFF', 'ifort', True)]
    out = todo_v2.apply_incremental_results(
        entries, results, {'bl_one_comp': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['bl_one_comp'].status == 'open'
    assert set(by_id['bl_one_comp'].configs) == {
        'i4_gfortran', 'i8_gfortran', 'i4_ifort', 'i8_ifort'}


def test_run_incremental_blacklisted_untouched_becomes_skip(monkeypatch):
    """A blacklisted test with no real result this run becomes skip (only
    common — all-config blacklist — reaches here via the untouched path)."""
    entries = _mk_entries()
    out = todo_v2.apply_incremental_results(
        entries, [], {'bl_common': 'e2e_single'}, {'bl_common'})
    by_id = {e.id: e for e in out}
    assert by_id['bl_common'].status == 'skip'


def test_run_full_sync_regression_reopens(monkeypatch):
    """The full-table sync (TDD gate) also reopens a done entry that
    regressed — consistent with the incremental sync."""
    entries = _mk_entries()
    results = [_result('regressed', 'DIFF', 'gfortran', False),
               _result('regressed', 'PASS', 'gfortran', True),
               _result('regressed', 'PASS', 'ifort', False),
               _result('regressed', 'PASS', 'ifort', True)]
    out = todo_v2.sync_with_results(
        entries, results, {'regressed': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['regressed'].status == 'open'
    assert by_id['regressed'].configs == ['i4_gfortran']


def test_run_full_sync_pass_moves_to_done(monkeypatch):
    entries = _mk_entries()
    results = [_result('fixed', 'PASS', fc, i8)
               for fc in ('gfortran', 'ifort') for i8 in (False, True)]
    out = todo_v2.sync_with_results(
        entries, results, {'fixed': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['fixed'].status == 'done'
    assert by_id['fixed'].configs == []


def test_run_full_sync_single_comp_blacklist_kept_open(monkeypatch):
    """Full sync: blacklisted on gfortran but real DIFF on ifort → stays
    open with the real failing configs, NOT wholesale-skipped."""
    entries = _mk_entries()
    results = [_result('bl_one_comp', 'SKIP', 'gfortran', False),
               _result('bl_one_comp', 'SKIP', 'gfortran', True),
               _result('bl_one_comp', 'DIFF', 'ifort', False),
               _result('bl_one_comp', 'DIFF', 'ifort', True)]
    out = todo_v2.sync_with_results(
        entries, results, {'bl_one_comp': 'e2e_single'},
        {'bl_one_comp'})
    by_id = {e.id: e for e in out}
    assert by_id['bl_one_comp'].status == 'open'
    assert sorted(by_id['bl_one_comp'].configs) == ['i4_ifort', 'i8_ifort']


def test_run_full_sync_common_blacklist_skip(monkeypatch):
    """Full sync: common blacklist (every config SKIPped, no real outcome)
    → the test is skipped."""
    entries = _mk_entries()
    results = [_result('bl_common', 'SKIP', fc, i8)
               for fc in ('gfortran', 'ifort') for i8 in (False, True)]
    out = todo_v2.sync_with_results(
        entries, results, {'bl_common': 'e2e_single'}, {'bl_common'})
    by_id = {e.id: e for e in out}
    assert by_id['bl_common'].status == 'skip'


def test_tdd_dispatchable_after_regression_reopen():
    """End-to-end: after the incremental sync reopens a regressed done
    entry (with its failing configs), the TDD dispatch selector picks it up.
    This is the exact flow the historical 'done never reopens' bug broke."""
    entries = _mk_entries()
    results = [_result('regressed', 'DIFF', 'ifort', True)]  # i8_ifort DIFF
    out = todo_v2.apply_incremental_results(
        entries, results, {'regressed': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    # regressed now open with a failing config; discover it as a real test
    from edd.modules import tdd_mods
    tdd_mods.runner.discover_tests = lambda: ['regressed']
    tdd_mods.runner.load_blacklist = lambda: {}
    assert tdd_mods._dispatchable_open(list(out)) is not None
