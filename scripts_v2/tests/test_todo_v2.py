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
    return tmp_path / 'todo_v2.md'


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


def test_format_error_no_yaml_block(todo_path):
    todo_path.write_text('### x\n\nno yaml here\n', encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


def test_format_error_unclosed_yaml(todo_path):
    todo_path.write_text("### x\n\n```yaml\nid: x\n", encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


def test_format_error_missing_field(todo_path):
    todo_path.write_text("### x\n\n```yaml\nid: x\n```\n", encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


def test_format_error_id_mismatch(todo_path):
    todo_path.write_text("### x\n\n```yaml\nid: y\nstatus: open\nkind: test_case\n```\n",
                         encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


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
    assert ids['skipped_new'].status == 'open'  # discovered, never ran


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


def test_write_sections_collapsible_and_stats_header(tmp_path):
    """The table is written as top-level LIST sections (- open: [...])
    so editors show fold arrows on each section; the header line shows
    counts at a glance."""
    entries = [todo_v2.Entry(id='a', status='open', kind='e2e_single'),
               todo_v2.Entry(id='b', status='done', kind='e2e_single'),
               todo_v2.Entry(id='c', status='skip', kind='custom')]
    p = tmp_path / 't.yml'
    todo_v2.write(p, entries)
    text = p.read_text()
    # header line carries the three counts (values are the semantics,
    # not the double-space column layout)
    first = text.splitlines()[0]
    assert 'open: 1' in first and 'done: 1' in first and 'skip: 1' in first
    data = __import__('yaml').safe_load(text)
    assert isinstance(data, list)          # list items → fold arrows
    assert list(data[0].keys()) == ['open']
    assert [e['id'] for e in data[0]['open']] == ['a']
    assert [e['id'] for e in data[1]['done']] == ['b']
    assert [e['id'] for e in data[2]['skip']] == ['c']
    # round-trip
    assert [e.id for e in todo_v2.parse(p)] == ['a', 'b', 'c']


def test_parse_sections_with_missing_section(tmp_path):
    # dict layout, no per-entry status — the section is the status
    p = tmp_path / 't.yml'
    p.write_text("open:\n  - id: a\n    kind: e2e_single\n")
    assert [e.id for e in todo_v2.parse(p)] == ['a']


def test_parse_rejects_redundant_status_field(tmp_path):
    """The section is the status; a per-entry ``status`` field is a
    format error (old files must be regenerated, not migrated)."""
    p = tmp_path / 't.yml'
    p.write_text("open:\n  - id: a\n    status: open\n    kind: e2e_single\n")
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(p)


def test_parse_rejects_legacy_entries_layout(tmp_path):
    """The old single ``entries:`` list is no longer accepted — the file
    is always written in sectioned form, so no migration is needed."""
    p = tmp_path / 't.yml'
    p.write_text("entries:\n  - id: a\n    status: open\n    kind: e2e_single\n")
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(p)


def test_status_from_section_authority(tmp_path):
    """The section is the status authority: entries carry no per-entry
    ``status`` field, and parse infers it from the section (open/done/skip)."""
    p = tmp_path / 't.yml'
    todo_v2.write(p, [
        todo_v2.Entry(id='a', kind='e2e_single', status='open'),
        todo_v2.Entry(id='b', kind='e2e_single', status='done'),
        todo_v2.Entry(id='c', kind='e2e_single', status='skip'),
    ])
    # serialized file has no per-entry status lines
    assert 'status:' not in p.read_text()
    parsed = {e.id: e for e in todo_v2.parse(p)}
    assert (parsed['a'].status, parsed['b'].status, parsed['c'].status) \
        == ('open', 'done', 'skip')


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
    # A DONE entry failing must NOT reopen: incremental runs often happen
    # under the fixer's experimental, uncommitted src/ state; a done
    # entry's authority is the full regression sync.  Reopening
    # re-dispatches a fixed stem with nothing left to change and loops
    # forever (observed: gap_integer_prefix_var_assign was reopened by a
    # probe run and every retry failed with "no src/ changes found").
    entries = [todo_v2.Entry(id='a', kind='e2e_single', status='done')]
    out = todo_v2.apply_incremental_results(
        entries, [_mk('a', 'DIFF', 'i8_ifort')],
        {'a': 'e2e_single'}, set())
    assert out[0].status == 'done'
    assert out[0].fail_type == 'OTHER'
    assert out[0].configs == []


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
    assert by_id['fresh'].status == 'open'  # discovered, never ran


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


