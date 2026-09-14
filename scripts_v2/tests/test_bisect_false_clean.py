"""Tests for bisect batch build-artifact verification (false-clean guard).

A batch is only clean if its stems actually compiled as C++.  If the
overlay apply silently failed (stem stays .f90, or no .cpp destination),
the stem falls back to native Fortran, the build may still pass, and the
batch would be promoted to clean without ever testing the C++ — a false
clean (the all-cpp bisect bug family).  ``_batch_stems_verified`` checks
the overlay state and the produced .cpp.o, and ``bisect_batch_classify``
aborts instead of recording an unverified clean.
"""
import sys
import json
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import NEXT, ABORT  # noqa: E402


def _make_ctx(tmp_path, verified=None, with_builder=True):
    """A context whose builder answers ``_stem_compiled_as_cpp``.

    ``verified`` is the set of stems the fake builder reports as compiled.
    The builder is a stand-in for a CORPUS's build script: the guard must go
    through it rather than assume any layout, which is what these tests check.
    """
    class Args:
        batches = 3
        fix = False

    class Builder:
        def _stem_compiled_as_cpp(self, build_dir, stem, cpp_candidates=None):
            return stem in (verified or set())

    class Ctx:
        target_dir = tmp_path
        build_curr = tmp_path / 'curr'
        args = Args()

    ctx = Ctx()
    ctx.build_curr.mkdir(parents=True, exist_ok=True)
    if with_builder:
        ctx.builder = Builder()
    return ctx


def test_verified_when_the_builder_says_so(tmp_path):
    """The corpus's builder is the authority on 'compiled as C++'."""
    ctx = _make_ctx(tmp_path, verified={'SUB/A.f90'})
    assert bm._batch_stems_verified(ctx, ['SUB/A.f90'])


def test_unverified_when_the_builder_says_not(tmp_path):
    """A stem the builder reports as NOT compiled keeps the batch unclean."""
    ctx = _make_ctx(tmp_path, verified=set())
    assert not bm._batch_stems_verified(ctx, ['SUB/A.f90'])


def test_one_bad_stem_makes_the_whole_batch_unverified(tmp_path):
    """Verification is conjunctive over the batch."""
    ctx = _make_ctx(tmp_path, verified={'SUB/A.f90'})
    assert not bm._batch_stems_verified(ctx, ['SUB/A.f90', 'SUB/B.f90'])


def test_a_builder_without_the_capability_is_not_verified(tmp_path, monkeypatch):
    """No silent pass: a builder missing the hook must NOT report verified.

    This is the defect the hook replaced — the old code checked MYSTRAN's
    literal overlay paths and returned True ("not applicable") whenever they
    were absent, which is the case for NASTRAN-95 and LAPACK.  A guard that
    cannot tell must say so, not assume the best.
    """
    monkeypatch.setattr(bm.log, 'action', staticmethod(lambda *a, **k: None))
    ctx = _make_ctx(tmp_path, with_builder=False)
    assert not bm._batch_stems_verified(ctx, ['SUB/A.f90'])


def test_classify_aborts_on_false_clean(tmp_path, monkeypatch):
    """A green batch whose stems were not compiled as C++ aborts instead of
    promoting the batch to clean."""
    # A is reported compiled by the builder; B is not -> the batch aborts.
    ctx = _make_ctx(tmp_path, verified={'SUB/A.f90'})

    class Counts:
        crash = 0
        timeout = 0
        diff = 0
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: Counts()))
    ctx.batch = ['SUB/A.f90', 'SUB/B.f90']
    ctx.build_ok = True
    ctx.output = ''
    ctx.fail_details = None
    ctx.batch_level = 1
    ctx.cur_parent = None
    ctx.cur_seq = 1
    ctx.clean = set()
    ctx.suspect = ['SUB/A.f90', 'SUB/B.f90']
    ctx.stem_status = {'SUB/A.f90': 'PASS', 'SUB/B.f90': 'PASS'}
    ctx.cur_layer = 0
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)
    assert bm.bisect_batch_classify(ctx) == ABORT
    assert ctx.clean == set()


def test_classify_promotes_when_verified(tmp_path, monkeypatch):
    """A green batch whose stems all compiled as C++ promotes to clean."""
    ctx = _make_ctx(tmp_path, verified={'SUB/A.f90'})

    class Counts:
        crash = 0
        timeout = 0
        diff = 0
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: Counts()))
    ctx.batch = ['SUB/A.f90']
    ctx.build_ok = True
    ctx.output = ''
    ctx.fail_details = None
    ctx.batch_level = 1
    ctx.cur_parent = None
    ctx.cur_seq = 1
    ctx.clean = set()
    ctx.suspect = ['SUB/A.f90']
    ctx.stem_status = {'SUB/A.f90': 'PASS'}
    ctx.cur_layer = 0
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)
    assert bm.bisect_batch_classify(ctx) == NEXT
    assert ctx.clean == {'SUB/A.f90'}
