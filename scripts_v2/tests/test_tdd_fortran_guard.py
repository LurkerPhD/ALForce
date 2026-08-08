"""TDD guard tests: FORTRAN_BUILD_FAIL / stale-test entries are never
dispatched.

A gap test whose Fortran reference cannot build is an invalid case — there
is no baseline to compare against, so "deepf2c fails" is a false positive
(edd/verify.py rejects it at extraction since 38c5bad7).  A stale entry
whose test no longer exists in tests/ is the same class: the suite answers
NOT_FOUND forever, so no src/ change can ever turn it green.  The TDD loop
must therefore never hand such an entry to the agent — dispatching it would
retry forever.  These tests pin the skip behaviour of the entry-selection
modules (has_open_entry / todo_next_entry).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd.mod import EXIT, NEXT, FlowCtx  # noqa: E402
from edd.modules import tdd_mods  # noqa: E402


def _entry(entry_id, fail_type):
    return todo_v2.Entry(
        id=entry_id, status='open', kind='e2e_single', stem='', test='',
        fail_type=fail_type, configs=['i4_gfortran'], log_path='',
        created='2026-08-08 00:00:00', retries=0, body='')


def _ctx(tmp_path, fake_args, entries):
    tp = tmp_path / 'todo_v2.md'
    todo_v2.write(tp, entries)
    return FlowCtx(args=fake_args, root=tmp_path, todo_path=tp)


@pytest.fixture
def known_tests(monkeypatch):
    """Pin runner.discover_tests() so entry selection is testable: the
    dispatch check skips entries whose test is not a discovered test."""
    def _set(tests):
        monkeypatch.setattr(runner, 'discover_tests', lambda: tests)
    return _set


def test_has_open_entry_false_when_only_fortran_fail(tmp_path, fake_args,
                                                     known_tests):
    """Only FORTRAN_BUILD_FAIL open entries ⇒ no dispatchable entry, the
    TDD loop must not start."""
    known_tests([])
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_bad', 'FORTRAN_BUILD_FAIL')])
    assert tdd_mods.has_open_entry(ctx) is False


def test_todo_next_entry_skips_fortran_fail(tmp_path, fake_args,
                                            known_tests):
    """FORTRAN_BUILD_FAIL is skipped; the next valid open entry wins."""
    known_tests(['gap_ok'])
    ctx = _ctx(tmp_path, fake_args, [
        _entry('gap_bad', 'FORTRAN_BUILD_FAIL'),
        _entry('gap_ok', 'BUILD_FAIL'),
    ])
    assert tdd_mods.todo_next_entry(ctx) == NEXT
    assert ctx.entry.id == 'gap_ok'


def test_todo_next_entry_exits_when_only_fortran_fail(tmp_path, fake_args,
                                                      known_tests):
    """All open entries invalid ⇒ normal exit, not a dispatch."""
    known_tests([])
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_bad', 'FORTRAN_BUILD_FAIL')])
    assert tdd_mods.todo_next_entry(ctx) == EXIT


def test_valid_entries_still_dispatched(tmp_path, fake_args, known_tests):
    """Regression: ordinary open entries are still picked."""
    known_tests(['gap_ok'])
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_ok', 'DIFF')])
    assert tdd_mods.todo_next_entry(ctx) == NEXT
    assert ctx.entry.id == 'gap_ok'


def test_has_open_entry_false_when_only_stale_test(tmp_path, fake_args,
                                                   known_tests):
    """Only open entries whose test no longer exists ⇒ no dispatchable
    entry (NOT_FOUND forever, no src/ change can fix it)."""
    known_tests([])
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_stale', 'BUILD_FAIL')])
    assert tdd_mods.has_open_entry(ctx) is False


def test_todo_next_entry_skips_stale_test(tmp_path, fake_args, known_tests):
    """A stale entry (test deleted from tests/) is skipped like
    FORTRAN_BUILD_FAIL; the next valid open entry wins."""
    known_tests(['gap_real'])
    ctx = _ctx(tmp_path, fake_args, [
        _entry('gap_stale', 'BUILD_FAIL'),
        _entry('gap_real', 'DIFF'),
    ])
    assert tdd_mods.todo_next_entry(ctx) == NEXT
    assert ctx.entry.id == 'gap_real'


def test_todo_next_entry_exits_when_only_stale_test(tmp_path, fake_args,
                                                    known_tests):
    """All open entries stale ⇒ normal exit, not a dispatch."""
    known_tests([])
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_stale', 'BUILD_FAIL')])
    assert tdd_mods.todo_next_entry(ctx) == EXIT


def test_stale_test_uses_test_field_not_id(tmp_path, fake_args, known_tests):
    """A suffixed entry (id=<name>_2, test=<real name>) is judged by its
    `test` field — the real suite name — exactly like the regression
    verifier reads it (entry.test or entry.id).  Only the id exists in
    the suite ⇒ still stale ⇒ skipped."""
    known_tests(['gap_blockdata_multiple_init_2'])
    stale = todo_v2.Entry(
        id='gap_blockdata_multiple_init_2', status='open',
        kind='e2e_multi', stem='baseline',
        test='gap_blockdata_multiple_init',
        fail_type='BUILD_FAIL', configs=[], log_path='',
        created='2026-08-08 00:00:00', retries=0, body='')
    ctx = _ctx(tmp_path, fake_args, [stale])
    assert tdd_mods.todo_next_entry(ctx) == EXIT


def test_stale_test_dispatch_respects_kind(tmp_path, fake_args, known_tests):
    """Human-managed kinds (requirement) are never checked against the
    discovered suite — they are not discoverable test names.  They stay
    dispatchable (the flow's own requirement branch reports them as
    needing manual confirmation)."""
    known_tests([])
    req = todo_v2.Entry(
        id='req_demo', status='open', kind='requirement', stem='', test='',
        fail_type='OTHER', configs=[], log_path='',
        created='2026-08-08 00:00:00', retries=0, body='')
    assert tdd_mods._dispatchable_open([req]) is req
