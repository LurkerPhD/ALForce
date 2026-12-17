"""Unit tests for the scripts_v2 todo_v2 module (format/round-trip/mutations).

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import todo_v2  # noqa: E402


@pytest.fixture
def todo_path(tmp_path):
    return tmp_path / '.alforce/state.db'


def _sample_entries():
    return todo_v2.generate(
        failures={
            'gap_aaa': {'configs': ['i8_gfortran'], 'fail_type': 'BUILD_FAIL'},
            'gap_bbb': {'configs': ['i4_gfortran', 'i4_ifort'], 'fail_type': 'DIFF'},
        },
        unit_failures=['test_gap_ccc'])


def test_generate_and_roundtrip(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    parsed = todo_v2.parse(todo_path)
    assert [e.id for e in parsed] == ['gap_aaa', 'gap_bbb', 'test_gap_ccc']
    assert parsed[0].fail_type == 'BUILD_FAIL'
    assert parsed[0].configs == ['i8_gfortran']
    assert parsed[1].configs == ['i4_gfortran', 'i4_ifort']
    assert todo_v2.next_open(parsed).id == 'gap_aaa'


def test_mark_done_moves_entry(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    todo_v2.mark_done(todo_path, 'gap_aaa')
    by_id = {e.id: e for e in todo_v2.parse(todo_path)}
    assert by_id['gap_aaa'].status == 'done'
    assert todo_v2.next_open(todo_path and todo_v2.parse(todo_path)).id == 'gap_bbb'


def test_bump_retries_and_skip(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    todo_v2.bump_retries(todo_path, 'gap_bbb')
    assert {e.id: e.retries for e in todo_v2.parse(todo_path)}['gap_bbb'] == 1
    todo_v2.mark_done(todo_path, 'gap_aaa')
    todo_v2.mark_skip(todo_path, 'gap_bbb')
    assert todo_v2.next_open(todo_v2.parse(todo_path)).id == 'test_gap_ccc'


def test_prose_body_roundtrip(todo_path):
    entries = [todo_v2.Entry(id='gap_x', status='open', kind='e2e_single',
                             test='gap_x',
                             body='- [ ] 这是人工写的描述\n- 多行正文')]
    todo_v2.write(todo_path, entries)
    assert todo_v2.parse(todo_path)[0].body \
        == '- [ ] 这是人工写的描述\n- 多行正文'


def test_mark_reopen(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    todo_v2.mark_skip(todo_path, 'gap_bbb')
    todo_v2.mark_reopen(todo_path, 'gap_bbb')
    by_id = {e.id: e for e in todo_v2.parse(todo_path)}
    assert by_id['gap_bbb'].status == 'open'
    assert todo_v2.next_open(todo_v2.parse(todo_path)).id == 'gap_aaa'


def test_requirement_entries_preserved():
    existing = [todo_v2.Entry(id='req1', kind='requirement', status='open',
                              body='manual item')]
    entries = todo_v2.generate({}, [], existing)
    assert [e.id for e in entries] == ['req1']


def test_done_entries_stay_done():
    existing = [todo_v2.Entry(id='gap_aaa', status='done', kind='e2e_single')]
    entries = todo_v2.generate({'gap_aaa': {'configs': ['i8_gfortran'],
                                            'fail_type': 'DIFF'}}, [], existing)
    assert entries[0].status == 'done'
    # done entries carry no failure state — fail_type/configs are not
    # generated for them (a done entry keeps no stale DIFF history).
    assert entries[0].fail_type == 'OTHER'
    assert entries[0].configs == []


# ── sync_with_results (full status table) ─────────────────────
def _mk(test, status, config='i4_gfortran'):
    fc = config.split('_', 1)[1]
    from edd import runner
    return runner.RunResult(test, fc, config.startswith('i8'), status)


def test_sync_moves_open_done_by_result():
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='open'),
               todo_v2.Entry(id='b', kind='e2e_single', status='done')]
    results = [_mk('a', 'PASS'), _mk('b', 'DIFF', 'i8_ifort')]
    out = todo_v2.sync_with_results(entries, results, {'a': 'e2e_single',
                                                       'b': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['a'].status == 'done'      # fixed
    assert by_id['b'].status == 'open'      # regression re-opens
    assert by_id['b'].fail_type == 'DIFF'
    assert by_id['b'].configs == ['i8_ifort']


def test_sync_appends_new_tests_and_drops_removed():
    entries = [todo_v2.Entry(id='gone', kind='e2e_single', status='done')]
    results = [_mk('fresh', 'PASS')]
    out = todo_v2.sync_with_results(
        entries, results,
        {'fresh': 'e2e_single', 'skipped_new': 'custom'}, set())
    ids = {e.id: e for e in out}
    assert 'gone' not in ids                    # test removed from repo
    assert ids['fresh'].status == 'done'        # newly discovered, passed
    assert ids['skipped_new'].status == 'pending'  # discovered, never ran


def test_sync_blacklist_skip_and_requirement_untouched():
    entries = [todo_v2.Entry(id='bl', kind='e2e_single', status='open'),
               todo_v2.Entry(id='req1', kind='requirement', status='open',
                             body='human task')]
    out = todo_v2.sync_with_results(
        entries, [], {'bl': 'e2e_single'}, {'bl'})
    by_id = {e.id: e for e in out}
    assert by_id['bl'].status == 'skip'
    assert by_id['req1'].status == 'open'       # human-managed untouched
    assert by_id['req1'].body == 'human task'


def test_sync_skip_respects_real_result():
    # blacklisted test that still has a real PASS (e.g. ifort run) → done
    out = todo_v2.sync_with_results(
        [todo_v2.Entry(id='m', kind='custom', status='skip')],
        [_mk('m', 'PASS', 'i4_ifort')],
        {'m': 'custom'}, {'m'})
    assert out[0].status == 'done'


# ── apply_incremental_results (per-config progress) ───────────
def test_incremental_pass_shrinks_configs_and_done_on_empty():
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='open',
                             fail_type='DIFF',
                             configs=['i4_gfortran', 'i4_ifort'])]
    # First config passes → one remaining, still open.
    out = todo_v2.apply_incremental_results(
        entries, [_mk('a', 'PASS', 'i4_gfortran')],
        {'a': 'e2e_single'}, set())
    assert out[0].status == 'open'
    assert out[0].configs == ['i4_ifort']
    # Last config passes → done, fail_type cleared.
    out = todo_v2.apply_incremental_results(
        out, [_mk('a', 'PASS', 'i4_ifort')],
        {'a': 'e2e_single'}, set())
    assert out[0].status == 'done'
    assert out[0].configs == []
    assert out[0].fail_type == 'OTHER'


def test_incremental_fail_keeps_config_and_reopens():
    # An OPEN entry failing keeps its failing config recorded and reopens.
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='open')]
    out = todo_v2.apply_incremental_results(
        entries, [_mk('a', 'DIFF', 'i8_ifort')],
        {'a': 'e2e_single'}, set())
    assert out[0].status == 'open'
    assert out[0].fail_type == 'DIFF'
    assert out[0].configs == ['i8_ifort']
    # A DONE entry failing DOES reopen: .alforce/state.db is the source of truth
    # for current results, so a regression of a previously-fixed stem must
    # surface in the table and be re-dispatched (the historical 'done stays
    # done' rule suppressed regressions forever; the death loop it guarded
    # against is handled by checking the fix commit's existence elsewhere).
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='done')]
    out = todo_v2.apply_incremental_results(
        entries, [_mk('a', 'DIFF', 'i8_ifort')],
        {'a': 'e2e_single'}, set())
    assert out[0].status == 'open'
    assert out[0].fail_type == 'DIFF'
    assert out[0].configs == ['i8_ifort']


def test_incremental_untouched_entries_preserved():
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='open',
                             configs=['i4_ifort']),
               todo_v2.Entry(id='b', kind='e2e_single', status='open',
                             configs=['i4_gfortran', 'i8_gfortran'])]
    out = todo_v2.apply_incremental_results(
        entries, [_mk('a', 'PASS', 'i4_ifort')],
        {'a': 'e2e_single', 'b': 'e2e_single'}, set())
    by_id = {e.id: e for e in out}
    assert by_id['a'].status == 'done'      # only a touched
    assert by_id['b'].configs == ['i4_gfortran', 'i8_gfortran']  # untouched
    assert by_id['b'].status == 'open'


def test_incremental_blacklist_and_new_tests():
    entries = [todo_v2.Entry(id='bl', kind='e2e_single', status='open')]
    out = todo_v2.apply_incremental_results(
        entries, [], {'bl': 'e2e_single', 'fresh': 'custom'},
        {'bl'})
    by_id = {e.id: e for e in out}
    assert by_id['bl'].status == 'skip'     # blacklisted, no result
    assert by_id['fresh'].status == 'pending'  # discovered, never ran


def test_incremental_blacklist_real_result_wins():
    # blacklisted but a real PASS arrives → done (not skip).
    out = todo_v2.apply_incremental_results(
        [todo_v2.Entry(id='m', kind='custom', status='skip')],
        [_mk('m', 'PASS', 'i4_ifort')],
        {'m': 'custom'}, {'m'})
    assert out[0].status == 'done'


def test_incremental_blacklisted_skip_drop_does_not_block():
    """A blacklisted config is SKIPped by the runner unconditionally, so
    it can never be fixed by src/ — its SKIP result must drop the config
    from the remaining-failure set.  Otherwise a historical open entry
    (configs recorded before the blacklist entry was added) survives every
    incremental sync and the TDD loop retries the blacklisted test forever
    (the sizeRev incident: 2 SKIP + 2 PASS left it open, 2 FAIL + 2 SKIP
    on the loop's own gate)."""
    from edd import runner
    entries = [todo_v2.Entry(id='bl', kind='e2e_single', status='open',
                             fail_type='CPP_BUILD_FAIL',
                             configs=['i4_gfortran', 'i8_gfortran'])]
    results = [
        runner.RunResult('bl', 'gfortran', False, 'SKIP',
                         detail='blacklisted'),
        runner.RunResult('bl', 'gfortran', True, 'SKIP',
                         detail='blacklisted'),
        runner.RunResult('bl', 'ifort', False, 'PASS'),
        runner.RunResult('bl', 'ifort', True, 'PASS'),
    ]
    out = todo_v2.apply_incremental_results(
        entries, results, {'bl': 'e2e_single'}, {'bl'})
    assert out[0].status == 'done'
    assert out[0].configs == []
    assert out[0].fail_type == 'OTHER'




def test_discovery_does_not_dispatch_or_erase_failure_evidence(monkeypatch):
    from edd.modules import tdd_mods
    known = {'a': 'unit', 'b': 'unit'}
    monkeypatch.setattr(tdd_mods.runner, 'discover_tests', lambda: list(known))
    monkeypatch.setattr(tdd_mods.runner, 'load_blacklist', lambda: {})
    for sync in (todo_v2.apply_incremental_results, todo_v2.sync_with_results):
        entries = sync([], [], known, set())
        assert tdd_mods._dispatchable_open(entries) is None
        entries = sync([], [_mk('b', 'DIFF', 'i8_ifort')], known, set())
        entry = tdd_mods._dispatchable_open(entries)
        assert (entry.id, entry.fail_type, entry.configs) == ('b', 'DIFF', ['i8_ifort'])
        updated = todo_v2.apply_incremental_results(entries, [_mk('a', 'PASS')], known, set())
        assert {e.id: e.status for e in updated} == {'a': 'done', 'b': 'open'}
