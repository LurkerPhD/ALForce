"""TDD guard tests: FORTRAN_BUILD_FAIL entries are never dispatched.

A gap test whose Fortran reference cannot build is an invalid case — there
is no baseline to compare against, so "deepf2c fails" is a false positive
(edd/verify.py rejects it at extraction since 38c5bad7).  The TDD loop must
therefore never hand such an entry to the agent: no src/ change can fix a
Fortran reference that fails to compile, so dispatching it would retry
forever.  These tests pin the skip behaviour of the entry-selection
modules (has_open_entry / todo_next_entry).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


def test_has_open_entry_false_when_only_fortran_fail(tmp_path, fake_args):
    """Only FORTRAN_BUILD_FAIL open entries ⇒ no dispatchable entry, the
    TDD loop must not start."""
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_bad', 'FORTRAN_BUILD_FAIL')])
    assert tdd_mods.has_open_entry(ctx) is False


def test_todo_next_entry_skips_fortran_fail(tmp_path, fake_args):
    """FORTRAN_BUILD_FAIL is skipped; the next valid open entry wins."""
    ctx = _ctx(tmp_path, fake_args, [
        _entry('gap_bad', 'FORTRAN_BUILD_FAIL'),
        _entry('gap_ok', 'BUILD_FAIL'),
    ])
    assert tdd_mods.todo_next_entry(ctx) == NEXT
    assert ctx.entry.id == 'gap_ok'


def test_todo_next_entry_exits_when_only_fortran_fail(tmp_path, fake_args):
    """All open entries invalid ⇒ normal exit, not a dispatch."""
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_bad', 'FORTRAN_BUILD_FAIL')])
    assert tdd_mods.todo_next_entry(ctx) == EXIT


def test_valid_entries_still_dispatched(tmp_path, fake_args):
    """Regression: ordinary open entries are still picked."""
    ctx = _ctx(tmp_path, fake_args,
               [_entry('gap_ok', 'DIFF')])
    assert tdd_mods.todo_next_entry(ctx) == NEXT
    assert ctx.entry.id == 'gap_ok'
