"""End-to-end test for the per-config incremental todo_v2 sync.

The EDD flow can run the four configs one at a time (``test.py run
--fc ... -i ...``).  Each PASS must remove that config from the entry's
remaining ``configs``; when the last config PASSes the entry moves to
``done`` (fail_type cleared, configs emptied).  This test drives the
real ``apply_incremental_results`` with the real config list the runner
uses, simulating the four single-config runs.

Run:  python3 -m pytest scripts_v2/tests/test_incremental_todo_flow.py -q
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import todo_v2, runner  # noqa: E402


def _configs_in_order():
    # Same order/format the runner emits (i4/i8 x gfortran/ifort).
    return [runner.RunResult('x', fc, int8, 'PASS').config
            for fc, int8 in runner.CONFIGS]


def test_last_config_pass_moves_to_done():
    # Simulate an entry freshly re-opened with all 4 configs failing.
    configs = _configs_in_order()
    entries = [todo_v2.Entry(id='x', kind='e2e_single', status='open',
                             fail_type='DIFF', configs=sorted(configs))]
    for cfg in configs:
        fc = cfg.split('_', 1)[1]
        r = runner.RunResult('x', fc, cfg.startswith('i8'), 'PASS')
        entries = todo_v2.apply_incremental_results(
            entries, [r], {'x': 'e2e_single'}, set())
        remaining = [c for c in entries[0].configs]
        if remaining:
            assert entries[0].status == 'open'
            assert cfg not in remaining
        else:
            assert entries[0].status == 'done'
            assert entries[0].fail_type == 'OTHER'
            assert entries[0].configs == []


def test_partial_run_does_not_clobber_other_tests():
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='open',
                             configs=['i4_ifort']),
               todo_v2.Entry(id='b', kind='e2e_single', status='open',
                             configs=['i4_gfortran', 'i8_gfortran'])]
    r = runner.RunResult('a', 'ifort', False, 'PASS')
    out = todo_v2.apply_incremental_results(
        entries, [r], {'a': 'e2e_single', 'b': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['a'].status == 'done'
    assert by_id['b'].configs == ['i4_gfortran', 'i8_gfortran']
    assert by_id['b'].status == 'open'


def test_reopened_done_entry_stays_done_until_fail():
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='done')]
    out = todo_v2.apply_incremental_results(
        entries, [runner.RunResult('a', 'gfortran', False, 'PASS')],
        {'a': 'e2e_single'}, set())
    assert out[0].status == 'done'  # passing config on done entry: no-op


def test_done_entry_failure_reopens():
    """A FAIL on a done entry re-opens it.  .alforce/state.db is the source of
    truth for current results: a regression of a previously-fixed stem
    (the test now DIFFs again) must surface in the table so the TDD loop
    re-dispatches it.  The historical 'done stays done' rule suppressed
    regressions forever (the death-loop it guarded against is handled by
    checking the fix commit's existence elsewhere, not by hiding failures)."""
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='done')]
    for status in ('DIFF', 'BUILD_FAIL', 'TIMEOUT'):
        out = todo_v2.apply_incremental_results(
            entries, [runner.RunResult('a', 'gfortran', False, status)],
            {'a': 'e2e_single'}, set())
        assert out[0].status == 'open', f'{status} did not reopen a done entry'
        assert 'i4_gfortran' in out[0].configs
        assert out[0].fail_type == status
        # reset for next status iteration
        entries = [todo_v2.Entry(id='a', kind='e2e_single', status='done')]


def test_passing_config_on_done_entry_stays_done():
    """A PASS on a done entry keeps it done (no config to remove, already
    empty) — a green config must not disturb a green entry."""
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='done')]
    out = todo_v2.apply_incremental_results(
        entries, [runner.RunResult('a', 'gfortran', False, 'PASS')],
        {'a': 'e2e_single'}, set())
    assert out[0].status == 'done'  # passing config on done entry: no-op


def test_stale_entry_removed_when_test_deleted():
    """A test removed from tests/ must not linger in the table: its entry
    is gone from known_tests and no result can ever touch it again, so a
    stale open entry would block the loop forever.  The incremental sync
    must drop it, like the full rebuild (sync_with_results) does."""
    entries = [todo_v2.Entry(id='gap_deleted', kind='e2e_single',
                             status='open', fail_type='DIFF',
                             configs=['i4_gfortran'])]
    out = todo_v2.apply_incremental_results(
        entries, [], {'gap_other': 'e2e_single'}, set())
    assert [e.id for e in out] == ['gap_other']


def test_stale_entry_removed_while_real_failures_kept():
    """A run that touches a real failing test must keep that entry and
    still purge the stale one."""
    entries = [
        todo_v2.Entry(id='gap_stale', kind='e2e_single', status='open',
                      fail_type='DIFF', configs=['i4_gfortran']),
        todo_v2.Entry(id='gap_real', kind='e2e_single', status='open',
                      fail_type='DIFF', configs=['i4_gfortran']),
    ]
    r = runner.RunResult('gap_real', 'gfortran', False, 'DIFF')
    out = todo_v2.apply_incremental_results(
        entries, [r], {'gap_real': 'e2e_single'}, set())
    ids = [e.id for e in out]
    assert 'gap_real' in ids
    assert 'gap_stale' not in ids


def test_suffixed_baseline_entry_removed_when_test_deleted():
    """A suffixed baseline entry (id=<name>_2, test=<real name>) is judged
    by its id — only real suite names may stay in the table.  When the
    underlying test is deleted, both the plain and the suffixed entry must
    go (the real-suite id alone decides existence, matching
    sync_with_results which rebuilds managed entries from known_tests)."""
    entries = [
        todo_v2.Entry(id='gap_blockdata_multiple_init', kind='e2e_multi',
                      status='open', fail_type='FORTRAN_BUILD_FAIL',
                      configs=['i4_gfortran', 'i8_gfortran']),
        todo_v2.Entry(id='gap_blockdata_multiple_init_2', kind='e2e_multi',
                      stem='baseline', test='gap_blockdata_multiple_init',
                      status='open', fail_type='BUILD_FAIL', configs=[]),
    ]
    out = todo_v2.apply_incremental_results(entries, [], {}, set())
    assert out == []


def test_roundtrip_via_write_parse(tmp_path):
    """The incremental result survives a write/parse round-trip."""
    p = tmp_path / '.alforce/state.db'
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='open',
                             fail_type='DIFF',
                             configs=['i4_gfortran', 'i8_gfortran', 'i4_ifort', 'i8_ifort'])]
    todo_v2.write(p, entries)
    # First config passes
    r = runner.RunResult('a', 'gfortran', False, 'PASS')
    out = todo_v2.apply_incremental_results(todo_v2.parse(p), [r],
                                            {'a': 'e2e_single'}, set())
    todo_v2.write(p, out)
    parsed = todo_v2.parse(p)
    assert parsed[0].status == 'open'
    assert sorted(parsed[0].configs) == ['i4_ifort', 'i8_gfortran', 'i8_ifort']
    # Last config passes → done
    for cfg in ('i4_ifort', 'i8_gfortran', 'i8_ifort'):
        fc = cfg.split('_', 1)[1]
        rr = runner.RunResult('a', fc, cfg.startswith('i8'), 'PASS')
        out = todo_v2.apply_incremental_results(todo_v2.parse(p), [rr],
                                                {'a': 'e2e_single'}, set())
        todo_v2.write(p, out)
    final = todo_v2.parse(p)
    assert final[0].status == 'done'
    assert final[0].configs == []
    assert final[0].fail_type == 'OTHER'
